"""Publica las alertas como issues de GitHub: `python -m etl.publicar_alertas --entrada alertas.json`.

Lee el JSON de `etl.alertas` y usa la CLI `gh` (en Actions, con `GH_TOKEN` y `GH_REPO`):
- Cada issue lleva al final del cuerpo `<!-- clave: ... -->` y la etiqueta `alerta`.
- Una alerta cuya clave ya tiene un issue abierto no crea otro.
- Un sismo crea su issue una sola vez: también se busca entre los cerrados
  (`gh issue list --state all --search "<clave> in:body"`).
- Una fuente que vuelve a fallar después de que se cerró su issue abre uno nuevo (es otra caída).
- Si una fuente está en `fuentes_ok` y tiene un issue abierto, se comenta y se cierra.

La clave se compara exacta en el cuerpo: la búsqueda de GitHub es aproximada.
Sale con 0 si todo se publicó y con 1 si `gh` falló o el JSON no se pudo leer.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from etl.alertas import ZONA_LIMA
from etl.common.logs import limpiar_texto

ETIQUETA = "alerta"
LIMITE_ABIERTOS = 200
LIMITE_BUSQUEDA = 50
_RE_CLAVE = re.compile(r"<!-- clave: (\S+) -->")

Gh = Callable[[list[str]], str]


def ejecutar_gh(args: list[str]) -> str:
    """Corre `gh` con la lista de argumentos (sin shell) y devuelve su salida estándar."""
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def marca(clave: str) -> str:
    return f"<!-- clave: {clave} -->"


def clave_de(cuerpo: str | None) -> str | None:
    """La clave del último marcador del cuerpo, o None si no tiene."""
    encontradas = _RE_CLAVE.findall(cuerpo or "")
    return encontradas[-1] if encontradas else None


def _listar(gh: Gh, estado: str, busqueda: str | None = None, limite: int = LIMITE_ABIERTOS) -> list[dict]:
    args = ["issue", "list", "--state", estado, "--label", ETIQUETA, "--json", "number,body,state",
            "--limit", str(limite)]
    if busqueda:
        args += ["--search", busqueda]
    return json.loads(gh(args) or "[]")


def _sismo_ya_publicado(gh: Gh, clave: str) -> bool:
    encontrados = _listar(gh, "all", f'"{clave}" in:body', LIMITE_BUSQUEDA)
    return any(clave_de(i.get("body")) == clave for i in encontrados)


def publicar(datos: dict, gh: Gh = ejecutar_gh, ahora: datetime | None = None) -> dict:
    """Crea los issues que falten y cierra los de fuentes que volvieron a `ok`. Devuelve las claves tocadas."""
    abiertos: dict[str, int] = {}
    for issue in _listar(gh, "open"):
        clave = clave_de(issue.get("body"))
        if clave and clave not in abiertos:
            abiertos[clave] = issue["number"]

    creados = []
    for alerta in datos.get("alertas", []):
        clave = alerta["clave"]
        if clave in abiertos:
            continue
        if clave.startswith("sismo-") and _sismo_ya_publicado(gh, clave):
            continue
        cuerpo = f"{alerta['cuerpo'].rstrip()}\n\n{marca(clave)}\n"
        gh(["issue", "create", "--title", alerta["titulo"], "--body", cuerpo, "--label", ETIQUETA])
        abiertos[clave] = -1
        creados.append(clave)

    vigentes = {a["clave"] for a in datos.get("alertas", [])}
    hora = (ahora or datetime.now(timezone.utc)).astimezone(ZONA_LIMA).strftime("%Y-%m-%d %H:%M")
    cerrados = []
    for fuente in datos.get("fuentes_ok", []):
        clave = f"fuente-{fuente}"
        numero = abiertos.get(clave)
        if numero is None or numero < 0 or clave in vigentes:
            continue
        comentario = f"La fuente {fuente} volvió a terminar en `ok` ({hora}, hora de Lima). Se cierra esta alerta."
        gh(["issue", "close", str(numero), "--comment", comentario])
        cerrados.append(clave)
    return {"creados": creados, "cerrados": cerrados}


def main(argv: list[str] | None = None, gh: Gh = ejecutar_gh) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.publicar_alertas",
                                     description="Publica las alertas como issues de GitHub.")
    parser.add_argument("--entrada", required=True, help="JSON escrito por `python -m etl.alertas`")
    entrada = Path(parser.parse_args(argv).entrada)
    try:
        datos = json.loads(entrada.read_text(encoding="utf-8"))
        resumen = publicar(datos, gh)
    except subprocess.CalledProcessError as exc:
        detalle = limpiar_texto(str(exc.stderr or "").strip())[:500]
        print(f"La CLI gh falló (código {exc.returncode}): {detalle or 'sin detalle'}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError) as exc:
        print(limpiar_texto(f"No se pudo leer {entrada}: {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    print(f"Issues creados: {len(resumen['creados'])} {resumen['creados']}; "
          f"cerrados: {len(resumen['cerrados'])} {resumen['cerrados']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
