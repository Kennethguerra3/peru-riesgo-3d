"""Excepciones propias del ETL."""
from __future__ import annotations


class FuenteNoDisponible(Exception):
    """La fuente no respondió o respondió con error; no se escribe nada de ella."""


class FormatoCambiado(FuenteNoDisponible):
    """La fuente respondió 200 pero sus columnas o claves no son las esperadas."""


class DescuadreTotales(Exception):
    """Los totales calculados no coinciden con los publicados por la fuente."""


class ErrorD1(Exception):
    """Falló una escritura o lectura en Cloudflare D1."""
