"""S6 · ICEN (Índice Costero El Niño) del IGP -> `fact_clima_enso` con `indice="ICEN"`.

Solo responde por HTTP (sin TLS), como se comprobó en la Fase 0.
"""
from __future__ import annotations

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import URL_ICEN
from etl.sources.s7_noaa import filas_indice, lote_indice

ENCABEZADO = ("YY", "MM", "ICEN")
MAX_BYTES = 1 * MB
AVISO_FORMATO = "El ICEN del IGP respondió vacío o con columnas distintas de las esperadas; no se escribió nada"


def extraer(ctx: Contexto) -> list[Lote]:
    """Descarga el ICEN. Un error HTTP sube como excepción; un cuerpo vacío o raro da un lote sin filas."""
    resp = descargar(ctx.cliente, URL_ICEN, max_bytes=MAX_BYTES)
    filas = filas_indice(resp.texto(), "ICEN", ENCABEZADO, "S6")
    return [lote_indice("S6", "ICEN", filas, AVISO_FORMATO)]
