"""S1 · USGS FDSN Event API: sismos de los últimos 3 días en el recuadro de Perú -> `stg_sismos_usgs`."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import BASE_USGS, CAJA_USGS, parse_usgs_geojson
from etl.registro import texto_utc
from etl.transform.sismos import SismoFuente

DIAS_ATRAS = 3
MAX_BYTES = 10 * MB
AVISO_FORMATO = "USGS respondió con un formato inesperado; no se escribió nada"


def filas_usgs(data: dict) -> list[dict]:
    """Filas de `stg_sismos_usgs` (sin `actualizado_utc`). Formato inesperado: lista vacía."""
    try:
        coleccion = parse_usgs_geojson(data)
    except (ValidationError, TypeError, ValueError):
        return []
    filas: dict[str, dict] = {}
    for f in coleccion.features:
        p = f.properties
        lon, lat, prof = f.geometry.coordinates
        filas[f.id] = {
            "event_id": f.id,
            "fecha_utc": texto_utc(datetime.fromtimestamp(p.time / 1000, tz=timezone.utc)),
            "lat": lat, "lon": lon, "prof_km": prof, "mag": p.mag, "mag_tipo": p.magType,
            "lugar": p.place, "estado": p.status, "url": p.url,
        }
    return list(filas.values())


def a_sismo_fuente(fila: dict) -> SismoFuente:
    """Convierte una fila de `stg_sismos_usgs` en el registro que consume `consolidar`."""
    fecha = datetime.strptime(fila["fecha_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return SismoFuente("usgs", fila["event_id"], fecha, float(fila["lat"]), float(fila["lon"]),
                       fila["prof_km"], fila["mag"], fila["url"])


def extraer(ctx: Contexto) -> list[Lote]:
    """Descarga USGS. Un error HTTP sube como excepción; un cuerpo vacío o raro da un lote sin filas."""
    params = {"format": "geojson", **CAJA_USGS, "orderby": "time",
              "starttime": (ctx.ahora_utc - timedelta(days=DIAS_ATRAS)).strftime("%Y-%m-%dT%H:%M:%S")}
    resp = descargar(ctx.cliente, f"{BASE_USGS}/query", params=params, max_bytes=MAX_BYTES)
    try:
        data = json.loads(resp.texto())
    except ValueError:
        data = None
    filas = filas_usgs(data) if isinstance(data, dict) else []
    actualizado = texto_utc(ctx.ahora_utc)
    for fila in filas:
        fila["actualizado_utc"] = actualizado
    fecha = max((a_sismo_fuente(f).fecha_utc for f in filas), default=None)
    # Una colección válida sin sismos es un periodo tranquilo, no una falla: en el último año hubo 70 tramos
    # de más de 2 días sin sismos en el recuadro (32 de más de 3; el más largo, 9,3 días desde el 24/11/2026).
    sin_novedad = not filas and isinstance(data, dict) and data.get("type") == "FeatureCollection" \
        and data.get("features") == []
    return [Lote("S1", "stg_sismos_usgs", ["event_id"], filas, fecha_dato_utc=fecha,
                 aviso=AVISO_FORMATO if not filas and not sin_novedad else None, sin_novedad=sin_novedad)]
