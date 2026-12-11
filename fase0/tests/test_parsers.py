"""Pruebas de los parsers con fragmentos REALES guardados por el validador.

Los fixtures se generan con:
    python fase0/validate_sources.py --guardar-fixtures
Los valores esperados se calculan a partir del propio fixture (no se escriben a mano),
salvo los que se citan literalmente del documento real (p. ej. el número del comunicado).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

DIR_FASE0 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR_FASE0))

from conectores.s3_catalogo_igp import analizar_csv  # noqa: E402
from models import IgpEstadisticaAnual, IgpSismoReportado, IgpUltimoSismo, UsgsConteo, UsgsFeature  # noqa: E402
from parsers import (  # noqa: E402
    TEMPORADAS,
    ErrorArcgis,
    detectar_estado_enfen,
    esquema_usgs,
    extraer_cabecera_comunicado,
    fecha_hora_utc_igp,
    parse_arcgis_layer,
    parse_indice_texto,
    parse_usgs_geojson,
    resumen_capa,
    resumir_usgs,
    revisar_error_arcgis,
)

FIX = Path(__file__).resolve().parent / "fixtures"


def leer(nombre: str) -> str:
    return (FIX / nombre).read_text(encoding="utf-8")


def leer_json(nombre: str):
    return json.loads(leer(nombre))


# ------------------------------------------------------------------ USGS
def test_usgs_fragmento_cumple_modelo():
    data = leer_json("usgs_query_fragmento.json")
    fc = parse_usgs_geojson(data)
    assert len(fc.features) == len(data["features"]) > 0
    for f, crudo in zip(fc.features, data["features"]):
        assert len(f.geometry.coordinates) == 3
        assert f.properties.time == crudo["properties"]["time"]
        assert f.id == crudo["id"]


def test_usgs_resumen_y_zona_horaria_lima():
    fc = parse_usgs_geojson(leer_json("usgs_query_fragmento.json"))
    res = resumir_usgs(fc)
    assert res["n_eventos"] == len(fc.features)
    assert res["mas_reciente"]["fecha_utc"].endswith("+00:00")
    assert res["mas_reciente"]["fecha_lima"].endswith("-05:00")
    mags = [f.properties.mag for f in fc.features]
    assert res["magnitud_min"] == min(mags) and res["magnitud_max"] == max(mags)


def test_usgs_esquema_sin_faltantes():
    esq = esquema_usgs(leer_json("usgs_query_fragmento.json"))
    assert esq.faltantes == []
    assert "properties.mag" in esq.detectado


def test_usgs_rechaza_coordenadas_incompletas():
    crudo = leer_json("usgs_query_fragmento.json")["features"][0]
    crudo["geometry"]["coordinates"] = crudo["geometry"]["coordinates"][:2]
    with pytest.raises(ValidationError):
        UsgsFeature.model_validate(crudo)


def test_usgs_count():
    conteo = UsgsConteo.model_validate(leer_json("usgs_count.json"))
    assert conteo.count >= 0


# ------------------------------------------------------------------ Índices (ICEN, RONI, Rnino34)
def _lineas_datos(texto: str) -> list[list[str]]:
    return [l.split() for l in texto.splitlines() if l.strip() and not l.startswith("%") and l.split()[0][0] in "-0123456789"]


def test_icen_formato_y_valores():
    texto = leer("icen_fragmento.txt")
    res = parse_indice_texto(texto)
    assert res["formato"].startswith("anio_mes_valor (ICEN)")
    datos = _lineas_datos(texto)
    assert len(res["registros"]) == len(datos)
    primero, ultimo = res["registros"][0], res["registros"][-1]
    assert (primero.anio, primero.mes, primero.valor) == (int(datos[0][0]), int(datos[0][1]), float(datos[0][2]))
    assert (ultimo.anio, ultimo.mes, ultimo.valor) == (int(datos[-1][0]), int(datos[-1][1]), float(datos[-1][2]))
    assert res["lineas_descartadas"] == []


def test_roni_formato_temporada():
    texto = leer("noaa_roni_fragmento.txt")
    res = parse_indice_texto(texto)
    assert res["formato"].startswith("temporada_anio_anomalia")
    assert res["encabezado"].split() == ["SEAS", "YR", "ANOM"]
    assert all(r.temporada in TEMPORADAS and r.mes is None for r in res["registros"])
    ult = texto.strip().splitlines()[-1].split()
    assert (res["registros"][-1].temporada, res["registros"][-1].anio, res["registros"][-1].valor) == (ult[0], int(ult[1]), float(ult[2]))


def test_rnino34_formato_mensual():
    texto = leer("noaa_rnino34_fragmento.txt")
    res = parse_indice_texto(texto)
    assert res["formato"].startswith("anio_mes_anomalia")
    assert all(1 <= r.mes <= 12 for r in res["registros"])
    ult = texto.strip().splitlines()[-1].split()
    assert (res["registros"][-1].anio, res["registros"][-1].mes) == (int(ult[0]), int(ult[1]))


# ------------------------------------------------------------------ ENFEN
def test_enfen_estado_en_comunicado_real():
    texto = leer("enfen_comunicado_pagina1.txt")
    est = detectar_estado_enfen(texto)
    assert est is not None
    assert est["estado"] == "Alerta de El Niño costero"
    # La frase literal debe existir tal cual en el texto del PDF
    assert est["frase_literal"] in texto
    assert est["coincidencia"].lower().startswith("alerta de el niño costero")


def test_enfen_cabecera_comunicado_real():
    cab = extraer_cabecera_comunicado(leer("enfen_comunicado_pagina1.txt"))
    assert (cab["numero"], cab["anio"]) == (21, 2026)  # "COMUNICADO OFICIAL ENFEN N°21-2026"
    assert cab["fecha"] == "2026-11-30"  # "30 noviembre 2026"


def test_enfen_sin_estado_devuelve_none():
    # Solo el título del comunicado real (sin la línea de estado)
    titulo = leer("enfen_comunicado_pagina1.txt").splitlines()[:4]
    assert detectar_estado_enfen("\n".join(titulo)) is None


# ------------------------------------------------------------------ ArcGIS
def test_arcgis_layer_info_real():
    data = leer_json("arcgis_layer_info.json")
    capa = parse_arcgis_layer(data)
    assert capa.name == data["name"]
    assert capa.soporta_query == ("query" in data["capabilities"].lower())
    assert capa.soporta_geojson == ("geojson" in data["supportedQueryFormats"].lower())
    assert capa.wkid == (data["sourceSpatialReference"].get("latestWkid") or data["sourceSpatialReference"]["wkid"])
    res = resumen_capa(capa)
    assert len(res["campos"]) == len(data["fields"])


def test_arcgis_error_token_required_real():
    data = leer_json("arcgis_error_token_required.json")
    with pytest.raises(ErrorArcgis) as e:
        revisar_error_arcgis(data)
    assert e.value.code == 499
    with pytest.raises(ErrorArcgis):
        parse_arcgis_layer(data)


def test_arcgis_query_geojson_y_count_reales():
    q = leer_json("arcgis_query_geojson.json")
    assert q["type"] == "FeatureCollection" and len(q["features"]) <= 1
    assert isinstance(leer_json("arcgis_count.json")["count"], int)


# ------------------------------------------------------------------ IGP (S2/S3)
def test_igp_ajaxb_modelo_y_hora_utc():
    datos = leer_json("igp_ajaxb_fragmento.json")["datos"]
    for crudo in datos:
        s = IgpSismoReportado.model_validate(crudo)
        utc = fecha_hora_utc_igp(s)
        local = s.fecha_local.replace(tzinfo=None).date()
        # La hora local (Lima, UTC-5) más 5 h debe dar la hora UTC
        dt_local = datetime.combine(local, s.hora_local.time())
        assert dt_local + timedelta(hours=5) == utc.replace(tzinfo=None)


def test_igp_ultimo_e_inicio():
    u = IgpUltimoSismo.model_validate(leer_json("igp_ultimo_sismo.json"))
    assert u.codigo
    e = IgpEstadisticaAnual.model_validate(leer_json("igp_inicio.json"))
    assert len(e.numSismosPorMes) == 12


def test_catalogo_igp_csv_fragmento():
    an = analizar_csv((FIX / "igp_catalogo_fragmento.csv").read_bytes())
    assert an["separador"] == ";"
    assert "FECHA_UTC" in an["encabezados"]
    assert an["n_filas"] == len(leer("igp_catalogo_fragmento.csv").strip().splitlines()) - 1
    assert an["fecha_min"] <= an["fecha_max"]
