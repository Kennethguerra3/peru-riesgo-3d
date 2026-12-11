"""S16 · DHN (Marina de Guerra), FEN-SAT: temperatura del mar diaria -> `fact_tsm_dhn`.

`kpis_oceano.json` trae, por región (`nino12`, `nino34`), las series `tsm` y `atsm` (anomalía).
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import URL_KPIS_DHN, resumir_kpis, ultima_fecha

REGIONES = ("nino12", "nino34")
MAX_BYTES = 5 * MB
AVISO_FORMATO = "La DHN respondió vacío o con un formato inesperado; no se escribió nada"


def _fecha_valida(texto) -> bool:
    try:
        return isinstance(texto, str) and len(texto) == 10 and bool(datetime.strptime(texto, "%Y-%m-%d"))
    except ValueError:
        return False


def _numero(valor) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return None
    return float(valor)


def filas_dhn(data) -> list[dict]:
    """Filas de `fact_tsm_dhn` unidas por (región, fecha). Si falta una región o una serie, devuelve []."""
    if not isinstance(data, dict):
        return []
    try:
        if resumir_kpis(data)["faltantes"]:
            return []
    except (KeyError, TypeError, AttributeError, ValueError):
        return []
    filas: dict[tuple, dict] = {}
    for region in REGIONES:
        for serie, columna in (("tsm", "tsm"), ("atsm", "anomalia")):
            for punto in data["regiones"][region][serie]:
                if not isinstance(punto, dict):
                    continue
                fecha, valor = punto.get("fecha"), _numero(punto.get("valor"))
                if not _fecha_valida(fecha) or valor is None:
                    continue
                fila = filas.setdefault((region, fecha), {"region": region, "fecha": fecha, "tsm": None, "anomalia": None})
                fila[columna] = valor
    return list(filas.values())


def extraer(ctx: Contexto) -> list[Lote]:
    """Descarga el JSON de la DHN. Un error HTTP sube como excepción; un cuerpo vacío o raro da un lote sin filas."""
    resp = descargar(ctx.cliente, URL_KPIS_DHN, max_bytes=MAX_BYTES)
    try:
        data = json.loads(resp.texto())
    except ValueError:
        data = None
    filas = filas_dhn(data)
    fecha = None
    if filas:
        ultima = ultima_fecha(resumir_kpis(data))
        if not _fecha_valida(ultima):  # una fecha rara en la fuente: se usa la mayor de las filas válidas
            ultima = max(f["fecha"] for f in filas)
        fecha = datetime.strptime(ultima, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return [Lote("S16", "fact_tsm_dhn", ["region", "fecha"], filas, fecha_dato_utc=fecha,
                 aviso=None if filas else AVISO_FORMATO)]
