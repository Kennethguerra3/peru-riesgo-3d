"""Alertas del sistema: `python -m etl.alertas --salida alertas.json`.

Solo lee D1 (no escribe) y deja un JSON con dos listas:
- `alertas`: cada una con `clave` (estable entre corridas), `titulo` y `cuerpo` (Markdown).
  - Fuente fallando: sus últimas 3 corridas en `etl_runs` tienen un estado distinto de `ok`. Clave `fuente-<fuente>`.
  - Sismo rojo: un sismo de `fact_sismos` en la zona del tablero (`zona_peru = 1`), con nivel `rojo` y de las
    últimas 6 horas. Clave `sismo-<sismo_id>`.
- `fuentes_ok`: fuentes cuya última corrida terminó en `ok`; `etl.publicar_alertas` cierra sus issues abiertos.

Los textos usan solo datos públicos y horas de Lima. El error de cada corrida ya llega sin secretos a
`etl_runs`; aquí se vuelve a filtrar y se tapa toda palabra con `token`, `bearer` o `cfat_`.

Lecturas acotadas: `source_health` (una fila por fuente), 3 filas de `etl_runs` por cada fuente que no está en
`ok` (por el índice `fuente, inicio_utc`) y los sismos de las últimas 6 horas (por el índice de `fecha_utc`).
Sale con 0 si escribió el archivo, 1 si D1 no se pudo leer y 2 si faltan variables de entorno.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from etl.common.config import secreto
from etl.common.logs import limpiar_texto
from etl.fase0_puente import crear_cliente
from etl.load.d1 import BaseD1, D1Rest
from etl.registro import texto_utc

SECRETOS_CLOUDFLARE = ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN")
ZONA_LIMA = ZoneInfo("America/Lima")
CORRIDAS_SEGUIDAS = 3
HORAS_SISMO = 6
AVISO_SISMO = "Información referencial. Consulta al IGP y a INDECI."
README_ETL = "etl/README.md"
MAX_ERROR = 300

_RE_BEARER = re.compile(r"(?i)\bbearer\s+\S+")
_RE_SENSIBLE = re.compile(r"(?i)\S*(?:token|bearer|cfat_)\S*")


@dataclass
class Alerta:
    clave: str
    titulo: str
    cuerpo: str


def _sin_secretos(texto: str | None) -> str:
    """Filtra secretos conocidos y tapa cualquier palabra que parezca una credencial."""
    limpio = _RE_BEARER.sub("***", limpiar_texto(texto or ""))
    return _RE_SENSIBLE.sub("***", limpio)


def _celda(texto: str | None) -> str:
    """Texto de error para una celda de tabla Markdown: en código (sin menciones), sin saltos ni barras."""
    if not texto:
        return "—"
    limpio = _sin_secretos(texto).replace("\r", " ").replace("\n", " ").replace("`", "'").replace("|", "\\|")
    if len(limpio) > MAX_ERROR:
        limpio = limpio[:MAX_ERROR] + "…"
    return f"`{limpio}`"


def hora_lima(texto: str) -> str:
    """'2026-12-11T12:00:00Z' -> '2026-12-11 07:00' (hora de Lima)."""
    fecha = datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return fecha.astimezone(ZONA_LIMA).strftime("%Y-%m-%d %H:%M")


def _estados_de_salud(d1: BaseD1) -> list[dict]:
    return d1.consultar("SELECT fuente, estado FROM source_health ORDER BY fuente").filas


def fuentes_ok(d1: BaseD1) -> list[str]:
    """Fuentes cuya última corrida terminó en `ok` (según `source_health`)."""
    return [f["fuente"] for f in _estados_de_salud(d1) if f["estado"] == "ok"]


def _alerta_fuente(fuente: str, corridas: list[dict], enlace_readme: str) -> Alerta:
    """`corridas`: las 3 últimas, de la más reciente a la más antigua."""
    desde = hora_lima(corridas[-1]["inicio_utc"])
    filas = "\n".join(f"| {hora_lima(c['inicio_utc'])} | {c['grupo'] or '—'} | {c['estado']} | {_celda(c['error'])} |"
                      for c in corridas)
    cuerpo = (
        f"Las últimas {CORRIDAS_SEGUIDAS} corridas de la fuente **{fuente}** no terminaron en `ok`.\n\n"
        "| Inicio (hora de Lima) | Grupo | Estado | Error |\n"
        "| --- | --- | --- | --- |\n"
        f"{filas}\n\n"
        f"Qué significa cada estado y cómo revisar la fuente: [{README_ETL}]({enlace_readme}).\n"
        "Este issue se cierra solo cuando la fuente vuelve a terminar en `ok`.\n"
    )
    return Alerta(f"fuente-{fuente}", f"Fuente {fuente} falla desde {desde}", cuerpo)


def alertas_de_fuentes(d1: BaseD1, enlace_readme: str = README_ETL) -> list[Alerta]:
    resultado = []
    for salud in _estados_de_salud(d1):
        if salud["estado"] == "ok":   # su última corrida salió bien: no puede llevar 3 fallos seguidos
            continue
        corridas = d1.consultar(
            "SELECT grupo, inicio_utc, estado, error FROM etl_runs WHERE fuente = ? "
            f"ORDER BY inicio_utc DESC LIMIT {CORRIDAS_SEGUIDAS}", [salud["fuente"]]).filas
        if len(corridas) == CORRIDAS_SEGUIDAS and all(c["estado"] != "ok" for c in corridas):
            resultado.append(_alerta_fuente(salud["fuente"], corridas, enlace_readme))
    return resultado


def _donde(sismo: dict) -> tuple[str, str]:
    """(frase para el título, lugar para el cuerpo)."""
    partes = ", ".join(p for p in (sismo["distrito"], sismo["provincia"], sismo["departamento"]) if p)
    if sismo["en_mar"]:
        lugar = f"en el mar, frente a {partes}" if partes else "en el mar, frente al Perú"
        return lugar, lugar
    lugar = partes or "Perú"
    return f"en {lugar}", lugar


def _alerta_sismo(sismo: dict) -> Alerta:
    magnitud = f"{sismo['mag']:.1f}" if sismo["mag"] is not None else "sin dato"
    profundidad = f"{sismo['prof_km']:.0f} km" if sismo["prof_km"] is not None else "sin dato"
    frase, lugar = _donde(sismo)
    hora = hora_lima(sismo["fecha_utc"])
    enlace = sismo["url_fuente"] or "sin enlace"
    cuerpo = (
        f"- **Magnitud:** {magnitud}\n"
        f"- **Profundidad:** {profundidad}\n"
        f"- **Lugar:** {lugar}\n"
        f"- **Hora:** {hora} (hora de Lima)\n"
        f"- **Enlace oficial:** {enlace}\n\n"
        f"{AVISO_SISMO}\n"
    )
    return Alerta(f"sismo-{sismo['sismo_id']}", f"Sismo de magnitud {magnitud} {frase} ({hora})", cuerpo)


def alertas_de_sismos(d1: BaseD1, ahora: datetime) -> list[Alerta]:
    desde = texto_utc(ahora - timedelta(hours=HORAS_SISMO))
    filas = d1.consultar(
        "SELECT f.sismo_id, f.fecha_utc, f.prof_km, f.mag, f.en_mar, f.url_fuente, "
        "u.distrito, u.provincia, u.departamento "
        "FROM fact_sismos f LEFT JOIN dim_ubigeo u ON u.ubigeo = f.ubigeo "
        "WHERE f.fecha_utc >= ? AND f.zona_peru = 1 AND f.nivel_alerta = 'rojo' "
        "ORDER BY f.fecha_utc, f.sismo_id", [desde]).filas
    return [_alerta_sismo(f) for f in filas]


def revisar(d1: BaseD1, ahora: datetime, enlace_readme: str = README_ETL) -> list[Alerta]:
    """Alertas vigentes: primero las de fuentes (por nombre) y después las de sismos (por hora)."""
    return [*alertas_de_fuentes(d1, enlace_readme), *alertas_de_sismos(d1, ahora)]


def _enlace_readme() -> str:
    """Enlace absoluto al README del ETL cuando corre en GitHub Actions; si no, la ruta relativa."""
    servidor, repo = os.environ.get("GITHUB_SERVER_URL"), os.environ.get("GITHUB_REPOSITORY")
    return f"{servidor}/{repo}/blob/HEAD/{README_ETL}" if servidor and repo else README_ETL


def _construir(d1: BaseD1, ahora: datetime) -> dict:
    return {"alertas": [asdict(a) for a in revisar(d1, ahora, _enlace_readme())], "fuentes_ok": fuentes_ok(d1)}


def main(argv: list[str] | None = None, d1: BaseD1 | None = None, ahora_utc: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.alertas", description="Escribe las alertas vigentes en JSON.")
    parser.add_argument("--salida", required=True, help="Ruta del JSON de salida, p. ej. alertas.json")
    destino = Path(parser.parse_args(argv).salida)
    ahora = ahora_utc or datetime.now(timezone.utc)
    try:
        if d1 is not None:
            datos = _construir(d1, ahora)
        else:
            valores = {nombre: secreto(nombre) for nombre in SECRETOS_CLOUDFLARE}
            faltan = [nombre for nombre, valor in valores.items() if not valor]
            if faltan:
                print(f"Falta la variable de entorno: {', '.join(faltan)}", file=sys.stderr)
                return 2
            with crear_cliente() as cliente:
                datos = _construir(D1Rest(valores["CLOUDFLARE_ACCOUNT_ID"], valores["D1_DATABASE_ID"],
                                          valores["CLOUDFLARE_API_TOKEN"], cliente), ahora)
    except Exception as exc:  # ErrorD1 o red: no se escribe nada
        print(limpiar_texto(f"No se pudieron leer las alertas en D1: {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Alertas vigentes: {len(datos['alertas'])}; fuentes en ok: {len(datos['fuentes_ok'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
