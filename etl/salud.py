"""Salud de las fuentes: `python -m etl.salud --salida estado/salud.json`.

Lee `source_health` de D1 (solo SELECT, no escribe) y deja un JSON público ordenado por fuente con las claves
`fuente`, `estado`, `ultimo_exito_utc`, `ultima_corrida_utc` y `desactualizada`. No incluye el texto de error.
El formato es estable (claves ordenadas, sangría de 2, salto de línea final) para que el flujo semanal
haga commit solo cuando algo cambió. Si D1 no se puede leer o la tabla está vacía, sale con código 1 y
no toca el archivo que ya exista.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from etl.common.config import secreto
from etl.common.logs import limpiar_texto
from etl.fase0_puente import crear_cliente
from etl.load.d1 import BaseD1, D1Rest

SECRETOS_CLOUDFLARE = ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN")


class SaludNoDisponible(Exception):
    """No se pudo leer `source_health` o no tiene filas."""


def construir(d1: BaseD1) -> list[dict]:
    """Filas de `source_health` listas para publicar, ordenadas por fuente."""
    filas = d1.consultar("SELECT fuente, estado, ultimo_exito_utc, ultimo_intento_utc, desactualizada "
                         "FROM source_health ORDER BY fuente").filas
    if not filas:
        raise SaludNoDisponible("source_health no tiene filas; no se escribió el archivo")
    return [{"fuente": f["fuente"], "estado": f["estado"], "ultimo_exito_utc": f["ultimo_exito_utc"],
             "ultima_corrida_utc": f["ultimo_intento_utc"], "desactualizada": bool(f["desactualizada"])}
            for f in sorted(filas, key=lambda f: f["fuente"])]


def _texto(filas: list[dict]) -> str:
    return json.dumps(filas, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _escribir(destino: Path, texto: str) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None, d1: BaseD1 | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.salud", description="Escribe la salud de las fuentes en JSON.")
    parser.add_argument("--salida", required=True, help="Ruta del JSON de salida, p. ej. estado/salud.json")
    destino = Path(parser.parse_args(argv).salida)
    try:
        if d1 is not None:
            texto = _texto(construir(d1))
        else:
            valores = {nombre: secreto(nombre) for nombre in SECRETOS_CLOUDFLARE}
            faltan = [nombre for nombre, valor in valores.items() if not valor]
            if faltan:
                print(f"Falta la variable de entorno: {', '.join(faltan)}", file=sys.stderr)
                return 2
            with crear_cliente() as cliente:
                texto = _texto(construir(D1Rest(valores["CLOUDFLARE_ACCOUNT_ID"], valores["D1_DATABASE_ID"],
                                                valores["CLOUDFLARE_API_TOKEN"], cliente)))
    except Exception as exc:  # ErrorD1, red o tabla vacía: el archivo anterior se conserva
        print(limpiar_texto(f"No se pudo leer la salud de las fuentes en D1: {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    _escribir(destino, texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())
