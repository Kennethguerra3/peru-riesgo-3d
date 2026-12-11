"""Configuración y acceso a secretos del ETL."""
from __future__ import annotations

import os

from etl.fase0_puente import leer_clave

# Variables cuyo valor nunca debe llegar a logs, `etl_runs` ni mensajes de error.
# La cuenta y la base de D1 van en la URL de la API y también se ocultan. DATABASE_URL (PostgreSQL) lleva
# host, usuario y contraseña.
NOMBRES_SECRETOS = (
    "DATABASE_URL",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "D1_DATABASE_ID",
    "WEATHERAPI_KEY",
    "OPENWEATHER_KEY",
)


def secreto(nombre: str) -> str | None:
    """Valor del entorno o, si falta, el que resuelve `leer_clave` de la Fase 0."""
    valor = os.environ.get(nombre)
    if valor and valor.strip():
        return valor.strip()
    return leer_clave(nombre)
