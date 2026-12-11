"""S2 · IGP (ultimosismo.igp.gob.pe): sismos reportados del año en curso -> `stg_sismos_igp`."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import IgpSismoReportado, fecha_hora_utc_igp
from etl.registro import texto_utc
from etl.transform.sismos import SismoFuente

URL_ANIO = "https://ultimosismo.igp.gob.pe/api/ultimo-sismo/ajaxb/{anio}"
ZONA_LIMA = ZoneInfo("America/Lima")
MAX_BYTES = 10 * MB
AVISO_FORMATO = "IGP respondió con un formato inesperado; no se escribió nada"


def filas_igp(data: list) -> list[dict]:
    """Filas de `stg_sismos_igp` (sin `actualizado_utc`). Descarta los registros que no cumplen el modelo."""
    if not isinstance(data, list):
        return []
    filas: dict[str, dict] = {}
    for item in data:
        try:
            s = IgpSismoReportado.model_validate(item)
        except (ValidationError, TypeError, ValueError):
            continue
        filas[s.codigo] = {
            "codigo": s.codigo,
            "fecha_utc": texto_utc(fecha_hora_utc_igp(s)),
            "lat": s.latitud, "lon": s.longitud, "prof_km": s.profundidad, "mag": s.magnitud,
            "referencia": s.referencia, "intensidad": s.intensidad,
            "url": s.reporte_acelerometrico_pdf or None,
        }
    return list(filas.values())


def a_sismo_fuente(fila: dict) -> SismoFuente:
    """Convierte una fila de `stg_sismos_igp` en el registro que consume `consolidar`."""
    fecha = datetime.strptime(fila["fecha_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return SismoFuente("igp", fila["codigo"], fecha, float(fila["lat"]), float(fila["lon"]),
                       fila["prof_km"], fila["mag"], fila["url"])


def _anios(ahora_utc: datetime) -> list[int]:
    """Año en curso en hora de Lima; en enero también el anterior."""
    lima = ahora_utc.astimezone(ZONA_LIMA)
    return [lima.year, lima.year - 1] if lima.month == 1 else [lima.year]


def extraer(ctx: Contexto) -> list[Lote]:
    """Descarga el IGP. Un error HTTP sube como excepción; un cuerpo vacío o raro da un lote sin filas."""
    filas: dict[str, dict] = {}
    respuestas_raras = 0
    anios = _anios(ctx.ahora_utc)
    for anio in anios:
        resp = descargar(ctx.cliente, URL_ANIO.format(anio=anio), max_bytes=MAX_BYTES)
        try:
            data = json.loads(resp.texto())
        except ValueError:
            data = None
        nuevas = filas_igp(data) if isinstance(data, list) else []
        if not nuevas and data != []:
            respuestas_raras += 1
        filas.update({f["codigo"]: f for f in nuevas})
    actualizado = texto_utc(ctx.ahora_utc)
    for fila in filas.values():
        fila["actualizado_utc"] = actualizado
    lista = list(filas.values())
    fecha = max((a_sismo_fuente(f).fecha_utc for f in lista), default=None)
    aviso = AVISO_FORMATO if respuestas_raras and not lista else None
    return [Lote("S2", "stg_sismos_igp", ["codigo"], lista, fecha_dato_utc=fecha, aviso=aviso)]
