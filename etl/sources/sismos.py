"""Paso SISMOS: consolida USGS, IGP y catálogo (staging de los últimos 4 días) en `fact_sismos`.

Lee solo de D1, así que funciona aunque S1 o S2 hayan fallado en esta corrida.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from etl.common.contexto import Contexto
from etl.common.lote import Lote
from etl.registro import texto_utc
from etl.sources import s1_usgs, s2_igp
from etl.transform.sismos import UMBRALES_POR_DEFECTO, SismoFuente, consolidar
from etl.transform.ubigeo import indice_por_defecto

DIAS_VENTANA = 4
# `fact_sismos` se lee con un día más que el staging: una fila unida toma la fecha de la fuente de mayor
# prioridad (hasta 60 s antes que USGS) y no debe salir de la lectura mientras su registro siga en staging.
DIAS_MARGEN_FACT = 1


def _a_fecha(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _catalogo_a_sismo_fuente(fila: dict) -> SismoFuente:
    return SismoFuente("catalogo", fila["codigo"], _a_fecha(fila["fecha_utc"]), float(fila["lat"]),
                       float(fila["lon"]), fila["prof_km"], fila["mag"], None)


def _umbrales(ctx: Contexto) -> list[tuple[str, float]]:
    filas = ctx.d1.consultar("SELECT nivel, mag_min FROM dim_nivel_alerta ORDER BY mag_min").filas
    umbrales = [(f["nivel"], float(f["mag_min"])) for f in filas if f["mag_min"] is not None]
    return umbrales or UMBRALES_POR_DEFECTO


def extraer(ctx: Contexto) -> list[Lote]:
    corte = texto_utc(ctx.ahora_utc - timedelta(days=DIAS_VENTANA))

    corte_fact = texto_utc(ctx.ahora_utc - timedelta(days=DIAS_VENTANA + DIAS_MARGEN_FACT))

    def leer(tabla: str, desde: str = corte) -> list[dict]:
        sql = f"SELECT * FROM {tabla} WHERE fecha_utc >= ? AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY fecha_utc"
        return ctx.d1.consultar(sql, [desde]).filas

    nuevos = ([s1_usgs.a_sismo_fuente(f) for f in leer("stg_sismos_usgs")]
              + [s2_igp.a_sismo_fuente(f) for f in leer("stg_sismos_igp")]
              + [_catalogo_a_sismo_fuente(f) for f in leer("stg_sismos_catalogo")])
    existentes = []
    for f in leer("fact_sismos", corte_fact):
        f["lat"], f["lon"] = float(f["lat"]), float(f["lon"])
        existentes.append(f)

    cambiadas = consolidar(nuevos, existentes, indice_por_defecto(), _umbrales(ctx))
    actualizado = texto_utc(ctx.ahora_utc)
    for fila in cambiadas:
        fila["actualizado_utc"] = actualizado
    # Se informa la ventana completa: las existentes sin cambio conservan su `actualizado_utc` y
    # `upsert` solo escribe lo nuevo o cambiado. Así un paso sin cambios no queda en `sin_datos`.
    por_id = {f["sismo_id"]: f for f in existentes}
    por_id.update({f["sismo_id"]: f for f in cambiadas})
    filas = list(por_id.values())
    fecha = max((_a_fecha(f["fecha_utc"]) for f in filas), default=None)
    return [Lote("SISMOS", "fact_sismos", ["sismo_id"], filas, fecha_dato_utc=fecha)]
