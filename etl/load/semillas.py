"""Datos de referencia que el ETL siembra en D1: niveles de alerta, fuentes y calendario."""
from __future__ import annotations

from datetime import date, timedelta

from etl.common.lote import Lote
from etl.load.d1 import BaseD1, upsert

NOTA_SEMAFORO = "referencial, no oficial del IGP"
# Cuando la licencia no consta en la documentación del proyecto no se inventa.
POR_CONFIRMAR = "por confirmar"

NIVELES_ALERTA = [
    {"nivel": "verde", "mag_min": 0.0, "mag_max": 4.5, "color": "#2e7d32", "nota": NOTA_SEMAFORO},
    {"nivel": "amarillo", "mag_min": 4.5, "mag_max": 6.0, "color": "#f9a825", "nota": NOTA_SEMAFORO},
    {"nivel": "rojo", "mag_min": 6.0, "mag_max": None, "color": "#c62828", "nota": NOTA_SEMAFORO},
]


def _f(fuente, nombre, url, licencia, frecuencia):
    return {"fuente": fuente, "nombre": nombre, "url": url, "licencia": licencia, "frecuencia": frecuencia}


# Nombres, URL y frecuencias salen del diseño de la Fase 1 y del reporte de la Fase 0.
# Las licencias solo constan para S12 y S14 (términos de uso) y el histórico de S15 (ODC-BY).
# S9 y S10 no existen en el diseño.
FUENTES = [
    _f("S1", "USGS FDSN, sismos", "https://earthquake.usgs.gov/fdsnws/event/1", POR_CONFIRMAR, "Cada 15 min"),
    _f("S2", "IGP CENSIS, sismos reportados", "https://ultimosismo.igp.gob.pe/ultimo-sismo/sismos-reportados",
       POR_CONFIRMAR, "Cada 15 min"),
    _f("S3", "Catálogo sísmico IGP 1960-2025", None, POR_CONFIRMAR, "Una vez (carga inicial)"),
    _f("S4", "SIGRID ArcGIS REST (descartada, la reemplaza S4b)", None, POR_CONFIRMAR, "No se usa"),
    _f("S4b", "FONDES, distritos en peligro o riesgo (CENEPRED/SIGRID)",
       "https://sigrid.cenepred.gob.pe/sigridv3/documento/biblioteca", POR_CONFIRMAR, "Semanal"),
    _f("S5", "SIGRID, microzonificación de Lima y Callao (PDF)",
       "https://sigrid.cenepred.gob.pe/sigridv3/documento/21520/descargar", POR_CONFIRMAR, "Carga manual"),
    _f("S6", "ICEN, índice costero El Niño (IGP)", "http://met.igp.gob.pe/datos/ICEN.txt", POR_CONFIRMAR,
       "Diaria (el dato es mensual)"),
    _f("S7", "NOAA CPC, índices RONI y Rnino34", "https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt",
       POR_CONFIRMAR, "Diaria (el dato es mensual o trimestral)"),
    _f("S8", "ENFEN, estado de alerta y comunicado oficial", "https://www.senamhi.gob.pe/?p=fenomeno-el-nino",
       POR_CONFIRMAR, "Cada 3 h"),
    _f("S11", "INEI e IGN, límites y ubigeo", None, POR_CONFIRMAR, "Una vez"),
    _f("S12", "WeatherAPI, pronóstico de lluvia", "https://api.weatherapi.com/v1",
       ("Términos de WeatherAPI: exige crédito por nombre o logo, un aviso (disclaimer) visible a los usuarios "
        "y caché de pronóstico de hasta 24 horas"), "Cada 6 h"),
    _f("S13", "SENAMHI, avisos meteorológicos", "https://observatorio.senamhi.gob.pe/gestion-riesgo-desastres/avisos-meteorologicos",
       POR_CONFIRMAR, "Cada 3 h"),
    _f("S14", "OpenWeatherMap, pronóstico de lluvia", "https://api.openweathermap.org/data/2.5",
       ('ODbL (datos) y CC BY-SA 4.0 (servicios); atribución obligatoria: "Weather data provided by OpenWeather", '
        "enlace a https://openweathermap.org y logo"), "Cada 6 h"),
    _f("S15", "CDC MINSA, dengue (sala diaria e histórico 2000-2025)",
       "https://app7.dge.gob.pe/maps2/sala_diaria_dengue.html",
       "Histórico 2000-2025: ODC-BY; sala diaria: por confirmar",
       "Diaria, después del corte de las 08:00 de Lima"),
    _f("S16", "DHN FEN-SAT, TSM y anomalía en Niño 1+2 y 3.4", "https://www.naylamp.dhn.mil.pe/monitoreo/",
       POR_CONFIRMAR, "Diaria"),
]

INICIO_TIEMPO = date(1960, 1, 1)
FIN_TIEMPO = date(2030, 12, 31)


def _filas_tiempo() -> list[dict]:
    filas = []
    dia = INICIO_TIEMPO
    while dia <= FIN_TIEMPO:
        iso = dia.isocalendar()
        filas.append({"fecha": dia.isoformat(), "anio": dia.year, "mes": dia.month, "dia": dia.day,
                      "dia_semana": iso.weekday, "semana_iso": iso.week})
        dia += timedelta(days=1)
    return filas


def lotes_semillas() -> list[Lote]:
    """Lotes de las tablas de referencia.

    `dim_nivel_riesgo` queda vacía: sus niveles se definen con los datos de FONDES en la Fase 3.
    """
    return [Lote("semillas", "dim_nivel_alerta", ["nivel"], NIVELES_ALERTA, columnas_sin_comparar=()),
            Lote("semillas", "dim_fuente", ["fuente"], FUENTES, columnas_sin_comparar=()),
            Lote("semillas", "dim_tiempo", ["fecha"], _filas_tiempo(), columnas_sin_comparar=())]


def sembrar(d1: BaseD1) -> None:
    """Siembra las tablas de referencia con `upsert`; repetirlo escribe 0 filas."""
    for lote in lotes_semillas():
        upsert(d1, lote)
