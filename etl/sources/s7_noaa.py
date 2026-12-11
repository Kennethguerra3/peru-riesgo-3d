"""S7 · NOAA CPC: RONI (trimestre móvil) y Rnino34 (mensual) -> `fact_clima_enso`.

También aloja `filas_indice`, que comparte S6 (ICEN): lee una serie de texto plano solo si su
encabezado es el esperado, de modo que un archivo con columnas distintas no escribe nada.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import URLS_NOAA, mes_de_temporada, parse_indice_texto

TABLA = "fact_clima_enso"
MAX_BYTES = 1 * MB
CLAVE = ["indice", "anio", "periodo"]
# (nombre en la URL de la Fase 0, índice guardado, encabezado esperado)
SERIES = (
    ("RONI", "RONI", ("SEAS", "YR", "ANOM")),
    ("Rnino34", "RNINO34", ("YR", "MTH", "ANOM")),
)


def filas_indice(texto: str, indice: str, encabezado: tuple[str, ...], fuente: str) -> list[dict]:
    """Filas de `fact_clima_enso`. Si el encabezado no es el esperado, o no hay datos, devuelve [].

    RONI usa la temporada de tres letras como `periodo` y su mes central como `mes`; las series
    mensuales (ICEN, RNINO34) usan el mes con dos dígitos.
    """
    res = parse_indice_texto(texto)
    cabecera = tuple((res["encabezado"] or "").upper().split())
    if cabecera != encabezado:
        return []
    filas: dict[tuple, dict] = {}
    for r in res["registros"]:
        if not math.isfinite(r.valor):
            continue
        if indice == "RONI":
            if r.temporada is None:
                continue
            periodo, mes = r.temporada, mes_de_temporada(r.temporada)
        else:
            if r.mes is None or r.temporada is not None:
                continue
            periodo, mes = f"{r.mes:02d}", r.mes
        filas[(indice, r.anio, periodo)] = {"indice": indice, "anio": r.anio, "periodo": periodo,
                                            "mes": mes, "valor": r.valor, "fuente": fuente}
    return list(filas.values())


def lote_indice(fuente: str, indice: str, filas: list[dict], aviso: str) -> Lote:
    """Lote de un índice; sin filas queda vacío, con aviso, y no se escribe ni borra nada."""
    fecha = max((datetime(f["anio"], f["mes"], 1, tzinfo=timezone.utc) for f in filas), default=None)
    return Lote(fuente, TABLA, CLAVE, filas, fecha_dato_utc=fecha, aviso=None if filas else aviso)


def extraer(ctx: Contexto) -> list[Lote]:
    """Descarga RONI y Rnino34. Un error HTTP sube como excepción; un cuerpo vacío o raro da un lote sin filas."""
    lotes = []
    for nombre, indice, encabezado in SERIES:
        resp = descargar(ctx.cliente, URLS_NOAA[nombre], max_bytes=MAX_BYTES)
        filas = filas_indice(resp.texto(), indice, encabezado, "S7")
        aviso = f"NOAA ({indice}) respondió vacío o con columnas distintas de las esperadas; no se escribió nada"
        lotes.append(lote_indice("S7", indice, filas, aviso))
    return lotes
