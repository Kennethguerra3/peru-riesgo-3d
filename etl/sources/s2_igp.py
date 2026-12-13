"""S2 · IGP (ultimosismo.igp.gob.pe): sismos reportados del año en curso -> `stg_sismos_igp`.

También sirve la carga única `igp_anio` (`extraer_anio`), que pide un año a elección y lo consolida
directo en `fact_sismos`. Esa carga acepta registros sin hora UTC calculándola desde la hora local.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter, ValidationError

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar
from etl.common.lote import Lote
from etl.fase0_puente import IgpSismoReportado, fecha_hora_utc_igp
from etl.registro import texto_utc
from etl.transform.sismos import SismoFuente, consolidar, leer_umbrales
from etl.transform.ubigeo import indice_por_defecto

URL_ANIO = "https://ultimosismo.igp.gob.pe/api/ultimo-sismo/ajaxb/{anio}"
ZONA_LIMA = ZoneInfo("America/Lima")
# Perú está en UTC-5 todo el año (sin horario de verano): para la conversión se usa un desfase fijo.
ZONA_PERU_FIJA = timezone(timedelta(hours=-5))
MAX_BYTES = 10 * MB
AVISO_FORMATO = "IGP respondió con un formato inesperado; no se escribió nada"
FUENTE_ANIO = "S2_anio"

# Motivos del conteo de `leer_igp`.
UTC_ORIGINAL = "utc_original"
UTC_DESDE_LOCAL = "utc_desde_hora_local"
SIN_HORA_LOCAL = "descartado_sin_hora_local_valida"
NO_CUMPLE_MODELO = "descartado_no_cumple_modelo"

_FECHA_HORA = TypeAdapter(datetime)


def _vacio(valor) -> bool:
    return valor is None or (isinstance(valor, str) and not valor.strip())


def _utc_desde_local(item: dict) -> datetime | None:
    """Fecha y hora UTC a partir de `fecha_local` (solo vale la fecha) y `hora_local` (solo vale la hora).

    El IGP las publica con sufijo `Z`, pero son hora de Perú: se toman la fecha y la hora tal cual y se
    les asigna UTC-5 fijo antes de pasar a UTC. Devuelve None si alguna falta o no se puede leer.
    """
    if _vacio(item.get("fecha_local")) or _vacio(item.get("hora_local")):
        return None
    try:
        fecha = _FECHA_HORA.validate_python(item["fecha_local"])
        hora = _FECHA_HORA.validate_python(item["hora_local"])
    except (ValidationError, TypeError, ValueError):
        return None
    local = datetime.combine(fecha.date(), hora.time().replace(tzinfo=None), tzinfo=ZONA_PERU_FIJA)
    return local.astimezone(timezone.utc)


def _con_utc_calculada(item: dict, utc: datetime) -> dict:
    """Copia del registro con `fecha_utc` y `hora_utc` en la forma del IGP (fecha a medianoche, hora en 1970-01-01)."""
    return {**item,
            "fecha_utc": datetime.combine(utc.date(), time(0), tzinfo=timezone.utc),
            "hora_utc": datetime.combine(date(1970, 1, 1), utc.time().replace(tzinfo=None), tzinfo=timezone.utc)}


def leer_igp(data: list, usar_hora_local: bool = False) -> tuple[list[dict], Counter]:
    """Filas de `stg_sismos_igp` (sin `actualizado_utc`) y el conteo por motivo.

    - Con `fecha_utc` y `hora_utc` presentes manda la hora UTC original (aunque venga la local).
    - Con `usar_hora_local` y alguna de las dos UTC ausente, la UTC se calcula como hora local de Perú + 5 h;
      si la hora o la fecha local faltan o no se leen, el registro se descarta y se cuenta.
    - Sin `usar_hora_local` (feed en vivo) un registro sin UTC se descarta como antes.
    """
    conteo: Counter = Counter()
    if not isinstance(data, list):
        return [], conteo
    filas: dict[str, dict] = {}
    for item in data:
        motivo = UTC_ORIGINAL
        if usar_hora_local and isinstance(item, dict) and (_vacio(item.get("fecha_utc")) or _vacio(item.get("hora_utc"))):
            utc = _utc_desde_local(item)
            if utc is None:
                conteo[SIN_HORA_LOCAL] += 1
                continue
            item = _con_utc_calculada(item, utc)
            motivo = UTC_DESDE_LOCAL
        try:
            s = IgpSismoReportado.model_validate(item)
        except (ValidationError, TypeError, ValueError):
            conteo[NO_CUMPLE_MODELO] += 1
            continue
        conteo[motivo] += 1
        filas[s.codigo] = {
            "codigo": s.codigo,
            "fecha_utc": texto_utc(fecha_hora_utc_igp(s)),
            "lat": s.latitud, "lon": s.longitud, "prof_km": s.profundidad, "mag": s.magnitud,
            "referencia": s.referencia, "intensidad": s.intensidad,
            "url": s.reporte_acelerometrico_pdf or None,
        }
    return list(filas.values()), conteo


def filas_igp(data: list, usar_hora_local: bool = False) -> list[dict]:
    """Filas de `stg_sismos_igp` (sin `actualizado_utc`). Descarta los registros que no cumplen el modelo."""
    return leer_igp(data, usar_hora_local)[0]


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


def _aviso_descartes(conteo: Counter) -> str | None:
    partes = [f"{conteo[m]} {m}" for m in (SIN_HORA_LOCAL, NO_CUMPLE_MODELO) if conteo[m]]
    return "; ".join(partes) if partes else None


def lote_anio(ctx: Contexto, data, anio: int) -> tuple[Lote, Counter]:
    """Lote de `fact_sismos` (nuevas o cambiadas) del año pedido, consolidado contra lo que ya hay en la base.

    No pasa por `stg_sismos_igp`: el paso SISMOS solo lee los últimos días del staging, así que un año
    pasado se consolida aquí con la misma `consolidar` del feed en vivo. Se leen de `fact_sismos` las filas
    entre la primera y la última fecha del año con un día de margen a cada lado (igual que el catálogo).
    """
    filas, conteo = leer_igp(data, usar_hora_local=True)
    if not filas:
        aviso = _aviso_descartes(conteo) or AVISO_FORMATO
        return Lote(FUENTE_ANIO, "fact_sismos", ["sismo_id"], [], aviso=f"ajaxb/{anio}: {aviso}"), conteo
    nuevos = sorted((a_sismo_fuente(f) for f in filas), key=lambda s: (s.fecha_utc, s.id))
    desde = texto_utc(nuevos[0].fecha_utc - timedelta(days=1))
    hasta = texto_utc(nuevos[-1].fecha_utc + timedelta(days=1))
    existentes = ctx.d1.consultar(
        "SELECT * FROM fact_sismos WHERE fecha_utc >= ? AND fecha_utc <= ? AND lat IS NOT NULL AND lon IS NOT NULL"
        " ORDER BY fecha_utc", [desde, hasta]).filas
    for f in existentes:
        f["lat"], f["lon"] = float(f["lat"]), float(f["lon"])
    cambiadas = consolidar(nuevos, existentes, indice_por_defecto(), leer_umbrales(ctx.d1))
    actualizado = texto_utc(ctx.ahora_utc)
    for fila in cambiadas:
        fila["actualizado_utc"] = actualizado
    aviso = _aviso_descartes(conteo)
    lote = Lote(FUENTE_ANIO, "fact_sismos", ["sismo_id"], cambiadas, fecha_dato_utc=nuevos[-1].fecha_utc,
                aviso=f"ajaxb/{anio}: {aviso}" if aviso else None)
    return lote, conteo


def extraer_anio(ctx: Contexto, anio: int) -> list[Lote]:
    """Carga única `igp_anio`: descarga `ajaxb/{anio}` y devuelve el lote de `fact_sismos` (ver `lote_anio`)."""
    resp = descargar(ctx.cliente, URL_ANIO.format(anio=anio), max_bytes=MAX_BYTES)
    try:
        data = json.loads(resp.texto())
    except ValueError:
        data = None
    return [lote_anio(ctx, data, anio)[0]]
