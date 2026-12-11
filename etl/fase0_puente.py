"""Puente a los módulos de la Fase 0.

Los módulos de `fase0/` se importan como de nivel superior (`from http_util import ...`),
así que su carpeta debe estar en `sys.path`. Este módulo la inserta una sola vez y
reexporta lo que el ETL usa. El resto de `etl` importa la Fase 0 únicamente por aquí.
Cada tarea que consuma otra función de `fase0/` debe agregarla a esta lista.
"""
from __future__ import annotations

import sys
from pathlib import Path

_DIR_FASE0 = str(Path(__file__).resolve().parent.parent / "fase0")
if _DIR_FASE0 not in sys.path:
    sys.path.insert(0, _DIR_FASE0)

from conectores import dkan  # noqa: E402
from conectores.base import leer_clave, quitar_secreto  # noqa: E402
from conectores.s3_catalogo_igp import analizar_csv  # noqa: E402
from conectores.s12_weatherapi import BASE as BASE_WEATHERAPI, PUNTOS as PUNTOS_PRONOSTICO, resumir_pronostico  # noqa: E402
from conectores.s13_senamhi_avisos import (  # noqa: E402
    PAGINA as PAGINA_AVISOS, WFS as WFS_AVISOS, extraer_avisos, params_wfs,
)
from conectores.s14_openweather import BASE as BASE_OPENWEATHER, resumir_forecast5  # noqa: E402
from conectores.s1_usgs import BASE as BASE_USGS, CAJA as CAJA_USGS  # noqa: E402
from conectores.s4b_fondes import (  # noqa: E402
    BIBLIOTECA as BIBLIOTECA_FONDES, MAX_ZIP_BYTES as MAX_ZIP_FONDES, MIN_DISTRITOS as MIN_DISTRITOS_FONDES,
    enlaces_fondes, fecha_actualizacion, leer_pdf, normalizar_fila, tipo_sustento,
)
from conectores.s6_icen import URL_HTTP as URL_ICEN  # noqa: E402
from conectores.s7_noaa import URLS as URLS_NOAA  # noqa: E402
from conectores.s8_enfen import (  # noqa: E402
    ENFEN_API, ENFEN_PARAMS, PAGINA as PAGINA_SENAMHI_ENFEN,
    comunicados_enfen, enlaces_comunicados, es_desafio_cloudflare,
)
from conectores.s15_dengue import (  # noqa: E402
    DATASET_API as DATASET_API_DENGUE, DATASET_ID as DATASET_ID_DENGUE, MAX_SALA_BYTES, SALA as SALA_DENGUE,
    _PATRON_XLSX as PATRON_XLSX_DENGUE, extraer_excels, fecha_corte, leer_xlsx, normalizar,
)
from conectores.s16_dhn_fensat import KPIS as URL_KPIS_DHN, resumir_kpis, ultima_fecha  # noqa: E402
from http_util import Respuesta, crear_cliente, ocultar_secretos, pedir  # noqa: E402
from models import IgpSismoReportado  # noqa: E402
from parsers import (  # noqa: E402
    ESTADOS_ENFEN, detectar_estado_enfen, extraer_cabecera_comunicado, fecha_hora_utc_igp,
    mes_de_temporada, parse_indice_texto, parse_usgs_geojson,
)

__all__ = [
    "BASE_OPENWEATHER",
    "BASE_WEATHERAPI",
    "ENFEN_API",
    "ENFEN_PARAMS",
    "ESTADOS_ENFEN",
    "PAGINA_AVISOS",
    "PAGINA_SENAMHI_ENFEN",
    "PUNTOS_PRONOSTICO",
    "URLS_NOAA",
    "URL_ICEN",
    "URL_KPIS_DHN",
    "WFS_AVISOS",
    "analizar_csv",
    "BASE_USGS",
    "BIBLIOTECA_FONDES",
    "MAX_ZIP_FONDES",
    "MIN_DISTRITOS_FONDES",
    "CAJA_USGS",
    "enlaces_fondes",
    "fecha_actualizacion",
    "leer_pdf",
    "normalizar_fila",
    "tipo_sustento",
    "DATASET_API_DENGUE",
    "DATASET_ID_DENGUE",
    "MAX_SALA_BYTES",
    "PATRON_XLSX_DENGUE",
    "SALA_DENGUE",
    "IgpSismoReportado",
    "Respuesta",
    "comunicados_enfen",
    "detectar_estado_enfen",
    "dkan",
    "enlaces_comunicados",
    "es_desafio_cloudflare",
    "extraer_avisos",
    "extraer_cabecera_comunicado",
    "extraer_excels",
    "fecha_corte",
    "fecha_hora_utc_igp",
    "crear_cliente",
    "leer_clave",
    "leer_xlsx",
    "mes_de_temporada",
    "normalizar",
    "ocultar_secretos",
    "parse_indice_texto",
    "params_wfs",
    "parse_usgs_geojson",
    "pedir",
    "quitar_secreto",
    "resumir_forecast5",
    "resumir_pronostico",
    "resumir_kpis",
    "ultima_fecha",
]
