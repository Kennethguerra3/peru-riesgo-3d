"""Pruebas del cruce punto -> ubigeo y de la dimensión `dim_ubigeo` (con los GeoJSON reales de etl/data)."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import cache

import pytest
from shapely.geometry import Point, box

from etl import run
from etl.common.contexto import Contexto
from etl.load.d1 import D1Local, aplicar_esquema, upsert
from etl.sources.s11_limites import extraer_dim_ubigeo
from etl.transform import ubigeo
from etl.transform.ubigeo import Asignacion, IndiceUbigeo, indice_por_defecto


@pytest.fixture(scope="module")
def idx() -> IndiceUbigeo:
    return IndiceUbigeo.desde_archivos(ubigeo.RUTA_DISTRITOS, ubigeo.RUTA_ZONA)


def test_lima_cercado(idx):
    a = idx.asignar(-77.0365, -12.0464)
    assert a.ubigeo == "150101"
    assert not a.en_mar
    assert a.distancia_km == 0.0


def test_mar_frente_al_callao(idx):
    a = idx.asignar(-77.30, -12.05)
    assert a.en_mar and a.ubigeo.startswith("0701")
    assert 0 < a.distancia_km < 50


def test_zona_300_km_mar_adentro(idx):
    assert idx.zona_peru(-79.79, -12.05)


def test_fuera_450_km(idx):
    assert not idx.zona_peru(-81.17, -12.05)


def test_la_paz_bolivia_fuera(idx):
    assert not idx.zona_peru(-68.15, -16.50)


def test_arica_chile_fuera(idx):
    assert not idx.zona_peru(-70.31, -18.48)


def test_territorio_peruano_dentro_de_la_zona(idx):
    assert idx.zona_peru(-77.03, -12.05)  # Lima
    assert idx.zona_peru(-73.25, -3.75)   # Iquitos, en plena selva


def test_punto_en_bolivia_no_tiene_ubigeo_ni_es_mar(idx):
    a = idx.asignar(-68.15, -16.50)
    assert a.ubigeo is None
    assert not a.en_mar
    assert a.distancia_km > 50


def test_punto_en_mar_lejos_de_la_zona_queda_sin_ubigeo(idx):
    a = idx.asignar(-81.17, -12.05)
    assert a.ubigeo is None and not a.en_mar


@pytest.mark.parametrize("lon,lat", [(-76.12, -11.02), (-70.06, -15.17)], ids=["lago_junin", "titicaca"])
def test_hueco_interior_del_inei_es_tierra_dentro_de_la_zona(idx, lon, lat):
    assert idx.zona_peru(lon, lat)
    a = idx.asignar(lon, lat)
    assert a.ubigeo is not None
    assert not a.en_mar
    assert a.distancia_km > 0


def test_asignacion_es_un_dataclass_con_tres_campos():
    a = Asignacion(ubigeo="150101", en_mar=False, distancia_km=0.0)
    assert (a.ubigeo, a.en_mar, a.distancia_km) == ("150101", False, 0.0)


def test_distritos_que_tocan_un_rectangulo_sobre_lima(idx):
    codigos = idx.distritos_que_tocan(box(-77.05, -12.06, -77.02, -12.03))
    assert "150101" in codigos
    assert codigos == sorted(codigos)
    assert all(len(c) == 6 for c in codigos)


def test_distritos_que_tocan_un_punto_en_el_mar_es_vacio(idx):
    assert idx.distritos_que_tocan(Point(-81.17, -12.05)) == []


def test_indice_por_defecto_se_carga_una_sola_vez():
    assert indice_por_defecto() is indice_por_defecto()


def test_geojson_con_solo_las_propiedades_pedidas():
    import json
    datos = json.loads(ubigeo.RUTA_DISTRITOS.read_text(encoding="utf-8"))
    assert len(datos["features"]) == 1891
    assert {tuple(sorted(f["properties"])) for f in datos["features"]} == {("departamento", "distrito", "provincia", "ubigeo")}
    assert ubigeo.RUTA_DISTRITOS.stat().st_size < 10_000_000
    assert ubigeo.RUTA_ZONA.stat().st_size < 10_000_000


AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


@cache
def _lote():
    """El extractor se corre una sola vez: unir geometrías de provincias y departamentos tarda unos segundos."""
    return extraer_dim_ubigeo(Contexto(cliente=None, d1=None, ahora_utc=AHORA))


def test_dim_ubigeo_niveles():
    lotes = _lote()
    assert len(lotes) == 1
    lote = lotes[0]
    assert (lote.fuente, lote.tabla, lote.clave) == ("S11", "dim_ubigeo", ["ubigeo"])
    codigos = [f["ubigeo"] for f in lote.filas]
    assert len(codigos) == len(set(codigos))
    por_nivel = {n: [f for f in lote.filas if f["nivel"] == n] for n in ("departamento", "provincia", "distrito")}
    assert len(por_nivel["departamento"]) == 25
    assert len(por_nivel["distrito"]) == 1891
    assert len(por_nivel["provincia"]) == 196
    assert all(len(f["ubigeo"]) == 2 for f in por_nivel["departamento"])
    assert all(len(f["ubigeo"]) == 4 for f in por_nivel["provincia"])
    assert all(len(f["ubigeo"]) == 6 and f["ubigeo"].isdigit() for f in por_nivel["distrito"])
    assert sum(len(v) for v in por_nivel.values()) == len(lote.filas)


def test_dim_ubigeo_campos_por_nivel():
    filas = {f["ubigeo"]: f for f in _lote()[0].filas}
    lima = filas["15"]
    assert lima["nivel"] == "departamento" and lima["departamento"] == "LIMA"
    assert lima["provincia"] is None and lima["distrito"] is None
    prov = filas["1501"]
    assert prov["nivel"] == "provincia" and prov["departamento"] == "LIMA" and prov["provincia"] == "LIMA"
    assert prov["distrito"] is None
    dist = filas["150101"]
    assert dist["nivel"] == "distrito" and dist["distrito"] == "LIMA" and dist["provincia"] == "LIMA"


def test_dim_ubigeo_centros_dentro_del_pais_y_con_5_decimales():
    for f in _lote()[0].filas:
        assert -81.4 < f["lon_centro"] < -68.6 and -18.4 < f["lat_centro"] < 0.0, f
        assert f["lon_centro"] == round(f["lon_centro"], 5) and f["lat_centro"] == round(f["lat_centro"], 5)


def test_dim_ubigeo_centro_del_distrito_cae_dentro_de_si_mismo(idx):
    filas = [f for f in _lote()[0].filas if f["nivel"] == "distrito"]
    for f in filas[:200]:
        assert idx.asignar(f["lon_centro"], f["lat_centro"]).ubigeo == f["ubigeo"]


def test_dim_ubigeo_se_escribe_en_d1_y_repetir_no_escribe():
    d1 = D1Local()
    aplicar_esquema(d1)
    lote = _lote()[0]
    assert upsert(d1, lote) == len(lote.filas)
    assert upsert(d1, _lote()[0]) == 0
    assert d1.consultar("SELECT COUNT(*) AS n FROM dim_ubigeo").filas[0]["n"] == len(lote.filas)


def test_dim_ubigeo_esta_en_el_grupo_semanal():
    assert ("S11", extraer_dim_ubigeo) in run.GRUPOS["semanal"]
