"""Elige la base del ETL: PostgreSQL si hay `DATABASE_URL`; si no, Cloudflare D1 por su API REST.

Con `DATABASE_URL` no hacen falta las variables de Cloudflare. Sin ella se exigen las tres de D1.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Callable, Iterator

import httpx

from etl.load.d1 import BaseD1, D1Rest
from etl.load.pg import PgBase

VARIABLE_POSTGRES = "DATABASE_URL"
SECRETOS_CLOUDFLARE = ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN")


def leer_variables(leer: Callable[[str], str | None]) -> tuple[dict[str, str | None], list[str]]:
    """(valores, faltantes). `leer` es la función de secretos del módulo que llama (así las pruebas la sustituyen)."""
    url = leer(VARIABLE_POSTGRES)
    if url:
        return {VARIABLE_POSTGRES: url}, []
    valores = {nombre: leer(nombre) for nombre in SECRETOS_CLOUDFLARE}
    return valores, [nombre for nombre, valor in valores.items() if not valor]


def mensaje_faltantes(faltan: list[str]) -> str:
    return f"Falta la variable de entorno: {', '.join(faltan)} (o define {VARIABLE_POSTGRES} para usar PostgreSQL)"


@contextmanager
def abrir_base(valores: dict[str, str | None], cliente: httpx.Client | None) -> Iterator[BaseD1]:
    """Abre la base que corresponde a `valores` (ver `leer_variables`) y la cierra al salir."""
    if valores.get(VARIABLE_POSTGRES):
        base = PgBase(valores[VARIABLE_POSTGRES])
        try:
            yield base
        finally:
            base.cerrar()
        return
    yield D1Rest(valores["CLOUDFLARE_ACCOUNT_ID"], valores["D1_DATABASE_ID"], valores["CLOUDFLARE_API_TOKEN"], cliente)
