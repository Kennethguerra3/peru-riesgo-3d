"""Pruebas de S4b (FONDES), S12 (WeatherAPI), S13 (SENAMHI) y S14 (OpenWeather) con fragmentos REALES.

Los fixtures los guarda: python fase0/validate_sources.py --solo S4b,S12,S13,S14 --guardar-fixtures
Los valores esperados se toman del propio fixture o se citan literalmente del documento real.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

DIR_FASE0 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR_FASE0))

from conectores.base import quitar_secreto  # noqa: E402
from conectores.s4b_fondes import analizar_registros, enlaces_fondes, fecha_actualizacion, normalizar_fila  # noqa: E402
from conectores.s12_weatherapi import resumir_pronostico  # noqa: E402
from conectores.s13_senamhi_avisos import ErrorFormato, extraer_avisos, params_wfs, resumir_avisos, resumir_geojson  # noqa: E402
from conectores.s14_openweather import resumir_forecast5  # noqa: E402
from http_util import ocultar_secretos  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


def _json(nombre: str):
    return json.loads((FIX / nombre).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- S4b FONDES
def test_fondes_fecha_de_la_primera_pagina():
    texto = _json("fondes_tablas_fragmento.json")["texto_pagina1"]
    assert fecha_actualizacion(texto) == "2026-11-05"  # literal: "Actualizado al 05 de noviembre del 2026"


def test_fondes_fila_normal():
    r = normalizar_fila(["1", "AMAZONAS", "CHACHAPOYAS", "CHACHAPOYAS", "010101", "Muy Bajo", "Oficio"])
    assert r["ubigeo"] == "010101" and r["reparada"] is False


def test_fondes_ignora_encabezado():
    assert normalizar_fila(["N°", "DEPARTAMENTO", "PROVINCIA", "DISTRITO", "UBIGEO", "NIVEL", "DOC"]) is None


def test_fondes_repara_filas_reales_mezcladas():
    paginas = _json("fondes_tablas_fragmento.json")["paginas"]
    filas = [f for filas in paginas.values() for f in filas]
    registros = [r for f in filas if (r := normalizar_fila(f))]
    reparadas = {r["n"]: (r["ubigeo"], r["distrito"]) for r in registros if r["reparada"]}
    # Ubigeos INEI de esos distritos (los 5 que faltaban al cruzar con el ubigeo oficial).
    assert {n: u for n, (u, _) in reparadas.items()} == {460: "050116", 1160: "120807", 1280: "140204",
                                                         1559: "190108", 1843: "230110"}
    assert reparadas[460][1].endswith("DORREGARAY")
    assert all(r["ubigeo"] for r in registros)


def test_fondes_ubigeo_irrecuperable_queda_sin_ubigeo():
    r = normalizar_fila(["9", "X", "Y", "Z", "AB12", "Alto", "Oficio"])
    assert r["ubigeo"] is None and r["ubigeo_original"] == "AB12"


def test_fondes_analisis_detecta_repetidos_y_niveles():
    regs = [normalizar_fila([str(i), "D", "P", "X", "010101", nivel, "Oficio CENEPRED"])
            for i, nivel in ((1, "Alto"), (2, "Rarísimo"))]
    an = analizar_registros(regs)
    assert an["ubigeos_repetidos"] == ["010101"] and an["niveles_desconocidos"] == ["Rarísimo"]


def test_fondes_enlaces():
    html = '<a href="https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/FONDES_relacion_distritos_nov26.zip">x</a>'
    assert enlaces_fondes(html) == ["https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/FONDES_relacion_distritos_nov26.zip"]
    assert enlaces_fondes('<a href="https://otro.pe/storage/fondes/a.zip">') == []


# ---------------------------------------------------------------- S13 SENAMHI
def _html_avisos() -> str:
    d = _json("senamhi_avisos_fragmento.json")
    return (f"<script>\n    var AVMET_FILAS = {json.dumps(d['AVMET_FILAS'])};\n"
            f"    var AVMET_NIVELES = {json.dumps(d['AVMET_NIVELES'])};\n</script>")


def test_senamhi_extrae_avisos_del_fixture():
    d = _json("senamhi_avisos_fragmento.json")
    avisos, niveles = extraer_avisos(_html_avisos())
    assert len(avisos) == len(d["AVMET_FILAS"])
    primero = d["AVMET_FILAS"][0]
    assert avisos[0]["nro"] == primero[4] and avisos[0]["titulo"] == primero[3] and avisos[0]["nivel"] == primero[9]
    res = resumir_avisos(avisos, niveles)
    assert res["emision_max"] == max(f[5] for f in d["AVMET_FILAS"])
    assert sum(res["niveles"].values()) == len(avisos)


def test_senamhi_cambio_de_formato_falla_claro():
    with pytest.raises(ErrorFormato):
        extraer_avisos("<html>sin variables</html>")
    with pytest.raises(ErrorFormato):
        extraer_avisos('var AVMET_FILAS = [["e","1",2026]];\nvar AVMET_NIVELES = {};\n')


def test_senamhi_params_wfs():
    p = params_wfs(510, 1, 2026)
    assert p["viewparams"] == "qry:510_1_2026" and p["typeName"] == "g_aviso:view_aviso"


def test_senamhi_resumen_geojson_real():
    geo = _json("senamhi_wfs_zona.json")
    rg = resumir_geojson(geo)
    assert rg["n_zonas"] == 1 and rg["propiedades_faltantes"] == []
    assert rg["crs"] == "urn:ogc:def:crs:EPSG::4326"
    assert rg["geometrias"] == {geo["features"][0]["geometry"]["type"]: 1}


def test_senamhi_geojson_sin_propiedades():
    rg = resumir_geojson({"features": [{"properties": {"nivel": "Nivel 2"}, "geometry": {"type": "Polygon"}}]})
    assert "fech_ini" in rg["propiedades_faltantes"]


# ---------------------------------------------------------------- S12 / S14
def test_weatherapi_resumen_real():
    data = _json("weatherapi_forecast_fragmento.json")
    r = resumir_pronostico(data)
    dia = data["forecast"]["forecastday"][0]
    assert r["pais"] == "Peru" and r["faltan_dia"] == [] and r["faltan_hora"] == []
    assert r["lluvia_mm_por_dia"][dia["date"]] == dia["day"]["totalprecip_mm"]


def test_openweather_resumen_real():
    data = _json("openweather_forecast5_fragmento.json")  # Piura, 4 pasos de 3 h leídos el 2026-12-11
    r = resumir_forecast5(data)
    con_lluvia = [x["rain"]["3h"] for x in data["list"] if (x.get("rain") or {}).get("3h") is not None]
    assert r["pais"] == "PE" and r["ciudad"] == "Piura" and r["n_pasos"] == len(data["list"])
    assert r["pasos_con_lluvia"] == len(con_lluvia) and r["lluvia_mm_total"] == round(sum(con_lluvia), 2)
    assert r["sin_pop"] == 0 and r["desde_utc"] < r["hasta_utc"]


# ---------------------------------------------------------------- Secretos
def test_ocultar_secretos_en_url():
    u = ocultar_secretos("https://api.weatherapi.com/v1/forecast.json?key=ABC123&q=-5.1,-80.6&days=3")
    assert "ABC123" not in u and "key=***" in u and "q=-5.1,-80.6" in u
    assert "XYZ" not in ocultar_secretos("https://api.openweathermap.org/data/2.5/forecast?lat=1&appid=XYZ")
    assert ocultar_secretos("https://x.pe/a") == "https://x.pe/a" and ocultar_secretos(None) is None


def test_quitar_secreto_recorre_estructuras():
    obj = {"a": ["error con ABC123", {"b": "ABC123"}], "n": 5}
    assert quitar_secreto(obj, "ABC123") == {"a": ["error con ***", {"b": "***"}], "n": 5}
    assert quitar_secreto(obj, None) is obj
