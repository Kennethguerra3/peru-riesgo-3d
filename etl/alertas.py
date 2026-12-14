"""Alertas del sistema: `python -m etl.alertas --salida alertas.json`.

Solo lee D1 (no escribe) y deja un JSON con dos listas:
- `alertas`: cada una con `clave` (estable entre corridas), `titulo` y `cuerpo` (Markdown).
  - Fuente fallando: sus últimas 3 corridas en `etl_runs` tienen un estado distinto de `ok`. Clave `fuente-<fuente>`.
  - Sismo rojo: un sismo de `fact_sismos` en la zona del tablero (`zona_peru = 1`), con nivel `rojo` y de las
    últimas 6 horas. Clave `sismo-<sismo_id>`.
  - Registro de pronósticos (si existen las tablas `pron_*`): mes de Lima en curso sin emisión mensual (clave
    `pronostico-sin-emision-AAAA-MM`) y emisiones sin evaluación preliminar a los 10 días del cierre o sin
    definitiva a los 40 (clave `pronostico-sin-evaluar-<emision_id>-<tipo>`).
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
from etl.common.errores import ErrorD1
from etl.common.logs import limpiar_texto
from etl.fase0_puente import crear_cliente
from etl.load.d1 import BaseD1
from etl.load.fabrica import abrir_base, leer_variables, mensaje_faltantes
from etl.registro import texto_utc

ZONA_LIMA = ZoneInfo("America/Lima")
CORRIDAS_SEGUIDAS = 3
HORAS_SISMO = 6
AVISO_SISMO = "Información referencial. Consulta al IGP y a INDECI."
README_ETL = "etl/README.md"
LIMA = timedelta(hours=5)
PRIMERA_VENTANA = "2027-01-01T05:00:00Z"   # enero de 2027 en Lima: la primera ventana del registro (se emite el 25-12-2026)
DIAS_SIN_PRELIMINAR = 10
# 40 y no 38: la definitiva la escribe el cron del segundo día 8 tras el cierre (15:17 UTC), que cae entre
# fin + 35,4 y fin + 38,4 días; con 38 la alerta saltaba horas antes de que corriera.
DIAS_SIN_DEFINITIVA = 40
WORKFLOW_PRONOSTICO = "Pronóstico de sismos (emisión y evaluación)"
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
MAX_ERROR = 300

_RE_BEARER = re.compile(r"(?i)\bbearer\s+\S+")
_RE_SENSIBLE = re.compile(r"(?i)\S*(?:token|bearer|cfat_)\S*")
# Mensajes de SQLite/D1 ("no such table: pron_x") y de PostgreSQL ("relation "pron_x" does not exist").
_RE_SIN_TABLA = re.compile(r"(?i)no such table|relation .* does not exist|UndefinedTable")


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


def _mes_lima(texto_utc_inicio: str) -> str:
    """'2027-01-01T05:00:00Z' -> 'enero de 2027' (mes de Lima de ese instante)."""
    local = datetime.strptime(texto_utc_inicio, "%Y-%m-%dT%H:%M:%SZ") - LIMA
    return f"{MESES[local.month - 1]} de {local.year}"


def _consultar_pron(d1: BaseD1, sql: str, params: list) -> list[dict] | None:
    """Filas de una consulta sobre las tablas `pron_*`, o None si esas tablas no existen (base sin migrar).

    Solo se captura el error de tabla inexistente; cualquier otro error de la base se propaga.
    """
    try:
        return d1.consultar(sql, params).filas
    except ErrorD1 as exc:
        if _RE_SIN_TABLA.search(str(exc)) and "pron_" in str(exc):
            return None
        raise


def _alerta_sin_emision(inicio: str) -> Alerta:
    mes = _mes_lima(inicio)
    cuerpo = (
        f"No hay una emisión mensual del pronóstico de sismos para {mes}: la ventana ya empezó y la tabla `pron_emisiones` "
        f"no tiene ninguna fila con plazo `mes` que empiece el {inicio}.\n\n"
        f"La emisión corre el día 25 de cada mes con el workflow «{WORKFLOW_PRONOSTICO}». "
        "Una ventana ya empezada no se puede emitir hacia atrás: el registro exige que el pronóstico se fije antes de que "
        "empiece. La siguiente ventana se emitirá el día 25.\n\n"
        "Conviene revisar por qué no corrió o falló la emisión de este mes para que no se repita. Deja este issue "
        "abierto hasta que termine el mes: si se cierra antes, la siguiente revisión lo vuelve a abrir.\n"
    )
    return Alerta(f"pronostico-sin-emision-{inicio[:7]}", f"Pronóstico de sismos sin emitir para {mes}", cuerpo)


def _alerta_sin_evaluar(fila: dict, tipo: str) -> Alerta:
    mes = _mes_lima(fila["ventana_inicio_utc"])
    emision = _sin_secretos(fila["emision_id"])
    if tipo == "preliminar":
        dias, detalle = DIAS_SIN_PRELIMINAR, "ninguna evaluación"
    else:
        dias, detalle = DIAS_SIN_DEFINITIVA, "evaluación definitiva"
    cuerpo = (
        f"La emisión `{emision}` (ventana de {mes}, cerrada el {fila['ventana_fin_utc']}) lleva más de {dias} días "
        f"desde el cierre y no tiene {detalle} en `pron_evaluaciones`.\n\n"
        f"La evaluación corre el día 8 de cada mes con el workflow «{WORKFLOW_PRONOSTICO}»: la preliminar a los 7 días del "
        "cierre y la definitiva a los 35. Revisa la última corrida de ese workflow. Este issue no se cierra solo: "
        "ciérralo a mano cuando la evaluación quede registrada.\n"
    )
    return Alerta(f"pronostico-sin-evaluar-{fila['emision_id']}-{tipo}", f"Evaluación {tipo} del pronóstico de {mes} atrasada", cuerpo)


def alertas_de_pronosticos(d1: BaseD1, ahora: datetime) -> list[Alerta]:
    """Alertas del registro de pronósticos: mes en curso sin emitir y evaluaciones atrasadas. [] si no hay tablas `pron_*`."""
    resultado: list[Alerta] = []
    local = ahora.astimezone(timezone.utc) - LIMA
    inicio_dt = datetime(local.year, local.month, 1, tzinfo=timezone.utc) + LIMA
    if inicio_dt <= ahora:
        inicio = texto_utc(inicio_dt)
        # La emisión se exige desde la primera ventana del registro (los meses anteriores nunca pudieron emitirse).
        # No depende de `pron_modelos`: el modelo se registra junto con su primera emisión, así que si esa emisión
        # falla no habría modelo y la falta pasaría inadvertida. Solo deja de exigirse si todos los modelos
        # registrados están retirados.
        roles = _consultar_pron(d1, "SELECT rol FROM pron_modelos", [])
        if roles is None:
            return []
        todos_retirados = bool(roles) and all(f["rol"] == "retirado" for f in roles)
        emitidas = _consultar_pron(
            d1, "SELECT emision_id FROM pron_emisiones WHERE plazo = 'mes' AND ventana_inicio_utc = ? LIMIT 1", [inicio])
        if emitidas is None:
            return []
        if inicio >= PRIMERA_VENTANA and not todos_retirados and not emitidas:
            resultado.append(_alerta_sin_emision(inicio))
    cerradas = _consultar_pron(
        d1,
        "SELECT m.emision_id, m.ventana_inicio_utc, m.ventana_fin_utc, COUNT(e.emision_id) AS evaluaciones, "
        "COALESCE(SUM(CASE WHEN e.tipo = 'definitiva' THEN 1 ELSE 0 END), 0) AS definitivas "
        "FROM pron_emisiones m LEFT JOIN pron_evaluaciones e ON e.emision_id = m.emision_id "
        "WHERE m.ventana_fin_utc <= ? GROUP BY m.emision_id, m.ventana_inicio_utc, m.ventana_fin_utc "
        "ORDER BY m.ventana_fin_utc, m.emision_id", [texto_utc(ahora - timedelta(days=DIAS_SIN_PRELIMINAR))])
    if cerradas is None:
        return resultado
    for fila in cerradas:
        fin = datetime.strptime(fila["ventana_fin_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if fila["evaluaciones"] == 0:
            resultado.append(_alerta_sin_evaluar(fila, "preliminar"))
        if fin + timedelta(days=DIAS_SIN_DEFINITIVA) <= ahora and fila["definitivas"] == 0:
            resultado.append(_alerta_sin_evaluar(fila, "definitiva"))
    return resultado


def revisar(d1: BaseD1, ahora: datetime, enlace_readme: str = README_ETL) -> list[Alerta]:
    """Alertas vigentes: fuentes (por nombre), sismos (por hora) y registro de pronósticos."""
    return [*alertas_de_fuentes(d1, enlace_readme), *alertas_de_sismos(d1, ahora), *alertas_de_pronosticos(d1, ahora)]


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
            valores, faltan = leer_variables(secreto)
            if faltan:
                print(mensaje_faltantes(faltan), file=sys.stderr)
                return 2
            with crear_cliente() as cliente, abrir_base(valores, cliente) as base:
                datos = _construir(base, ahora)
    except Exception as exc:  # ErrorD1 o red: no se escribe nada
        print(limpiar_texto(f"No se pudieron leer las alertas en D1: {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Alertas vigentes: {len(datos['alertas'])}; fuentes en ok: {len(datos['fuentes_ok'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
