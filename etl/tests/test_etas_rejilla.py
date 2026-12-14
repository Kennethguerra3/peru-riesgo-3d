"""Pruebas de la rejilla de ETAS (copia de la rejilla de la web)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from etl.etas import rejilla as rj


def test_constantes_iguales_a_la_web():
    assert (rj.FILAS, rj.COLUMNAS, rj.N_CELDAS) == (90, 66, 5940)
    assert round((rj.LAT_MAX - rj.LAT_MIN) / rj.PASO) + 1 == rj.FILAS
    assert round((rj.LON_MAX - rj.LON_MIN) / rj.PASO) + 1 == rj.COLUMNAS


@pytest.mark.parametrize(
    ("lat", "lon", "esperado"),
    [
        (-23.5, -83.0, 0),  # primera celda
        (-1.25, -66.75, 89 * 66 + 65),  # última celda
        (-12.0, -77.0, 46 * 66 + 24),
        (-12.125, -77.0, 46 * 66 + 24),  # ,5 sube (Math.round): fila de −12,0, no de −12,25
        (-12.0, -76.875, 46 * 66 + 25),  # ,5 sube también en longitud
        (-23.625, -83.0, 0),  # −0,5 redondea a 0 (dentro)
        (-23.75, -83.0, -1),  # fuera por el sur
        (-1.125, -70.0, -1),  # 89,5 redondea a 90: fuera por el norte
        (-1.2, -70.0, 89 * 66 + 52),  # cerca del borde −1,25, dentro
        (-10.0, -83.2, -1),  # fuera por el oeste
    ],
)
def test_indice_celda_casos_a_mano(lat, lon, esperado):
    assert rj.indice_celda(lat, lon) == esperado
    assert rj.indices_celda(np.array([lat]), np.array([lon]))[0] == esperado


def test_redondeo_de_medio_hacia_arriba_y_no_al_par():
    # Python round(0.5) = 0 y round(2.5) = 2; Math.round da 1 y 3.
    assert rj.indice_celda(rj.LAT_MIN + 0.5 * rj.PASO, rj.LON_MIN) == 1 * rj.COLUMNAS
    assert rj.indice_celda(rj.LAT_MIN + 2.5 * rj.PASO, rj.LON_MIN) == 3 * rj.COLUMNAS


def test_centro_de_la_celda_es_el_mas_cercano():
    rng = np.random.default_rng(3)
    lats = rng.uniform(rj.LAT_MIN, rj.LAT_MAX, 300)
    lons = rng.uniform(rj.LON_MIN, rj.LON_MAX, 300)
    clat, clon = rj.centros()
    for la, lo in zip(lats, lons):
        i = rj.indice_celda(la, lo)
        c_la, c_lo = rj.centro_celda(i)
        assert abs(c_la - la) <= rj.PASO / 2 + 1e-12 and abs(c_lo - lo) <= rj.PASO / 2 + 1e-12
        cercano = int(np.argmin((clat - la) ** 2 + (clon - lo) ** 2))
        assert cercano == i
    assert rj.centro_celda(rj.indice_celda(-1.25, -66.75)) == (-1.25, -66.75)
    assert rj.centro_celda(rj.indice_celda(-23.5, -83.0)) == (-23.5, -83.0)


def test_area_y_distancia():
    assert rj.area_celda_km2(0.0) == pytest.approx((111.19 * 0.25) ** 2)
    assert rj.area_celda_km2(-60.0) == pytest.approx((111.19 * 0.25) ** 2 * 0.5)
    # Un grado de latitud con R = 6371 km.
    assert rj.distancia_km(-12.0, -77.0, -13.0, -77.0) == pytest.approx(6371 * math.pi / 180)
    assert rj.distancia_km(-12.0, -77.0, -12.0, -77.0) == 0.0
