"""Pruebas de las pruebas de consistencia del pronóstico (datos SINTÉTICOS, sin red ni base)."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from etl.etas import rejilla as rj
from etl.pronostico import comun, pruebas

TASAS = {4.5: 12.3, 5.0: 3.9, 6.0: 0.40, 7.0: 0.05}


# --- Binomial negativa -------------------------------------------------------------------------------

@pytest.mark.parametrize("obs", [0, 1, 2, 5, 9])
def test_nb_con_dispersion_cercana_a_uno_se_parece_a_poisson(obs):
    nb = pruebas.prueba_n_binomial_negativa(3.0, obs, 1.001)
    assert nb["delta2"] == pytest.approx(float(stats.poisson.cdf(obs, 3.0)), abs=1e-3)
    assert nb["delta1"] == pytest.approx(float(stats.poisson.sf(obs - 1, 3.0)) if obs else 1.0, abs=1e-3)
    assert nb["dispersion"] == 1.001


@pytest.mark.parametrize("dispersion", [1.0, 1.0001, 0.5, None, float("nan"), float("inf")])
def test_nb_sin_exceso_de_dispersion_devuelve_none(dispersion):
    assert pruebas.prueba_n_binomial_negativa(3.0, 4, dispersion) is None


@pytest.mark.parametrize("esperado", [0.0, -1.0])
def test_nb_sin_media_devuelve_none(esperado):
    assert pruebas.prueba_n_binomial_negativa(esperado, 2, 3.0) is None


def test_nb_con_dispersion_alta_tiene_colas_mas_anchas():
    poisson = float(stats.poisson.sf(11 - 1, 3.0))
    nb = pruebas.prueba_n_binomial_negativa(3.0, 11, 5.0)
    assert nb["delta1"] > poisson * 10          # un observado muy alto es mucho menos raro con colas anchas


@pytest.mark.parametrize("obs", [0, 1, 4, 12])
def test_nb_las_dos_colas_suman_uno_mas_la_masa_puntual(obs):
    nb = pruebas.prueba_n_binomial_negativa(3.0, obs, 5.0)
    pmf = float(stats.nbinom(n=3.0 / 4.0, p=1 / 5.0).pmf(obs))
    assert nb["delta1"] + nb["delta2"] - pmf == pytest.approx(1.0, abs=1e-12)


def test_nb_tiene_la_media_y_la_varianza_pedidas():
    d, mu = 4.0, 2.5
    dist = stats.nbinom(n=mu / (d - 1), p=1 / d)
    assert dist.mean() == pytest.approx(mu) and dist.var() == pytest.approx(d * mu)


# --- Índice de dispersión -----------------------------------------------------------------------------

LIMA_CELDA = 5000
LAT, LON = rj.centro_celda(LIMA_CELDA)


def _mes_lima_a_utc(anio: int, mes: int, dia: int = 15) -> pd.Timestamp:
    """Mediodía de Lima del día dado, como instante UTC sin zona (la forma de la columna `time`)."""
    return pd.Timestamp(datetime(anio, mes, dia, 12)) + pd.Timedelta(hours=5)


def _meses(anio_ini: int, mes_ini: int, n: int):
    for k in range(n):
        total = anio_ini * 12 + mes_ini - 1 + k
        yield total // 12, total % 12 + 1


def _catalogo(filas) -> pd.DataFrame:
    return pd.DataFrame([(str(i), t, la, lo, 30.0, m) for i, (t, la, lo, m) in enumerate(filas)],
                        columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])


def _alterno(n_meses=120, inicio=(2017, 1)):
    """4 sismos M5 en los meses pares y ninguno en los impares, a partir de `inicio`."""
    filas = []
    for k, (a, m) in enumerate(_meses(*inicio, n_meses)):
        if k % 2 == 0:
            filas += [(_mes_lima_a_utc(a, m, d), LAT, LON, 5.0) for d in (3, 9, 15, 21)]
    return filas


ANTES = comun.inicio_mes_lima(2027, 1)   # los 120 meses van de 2017-01 a 2026-12


def test_indice_de_dispersion_alternando_cero_y_cuatro():
    cat = _catalogo(_alterno())
    # Conteos 4, 0, 4, 0, … (120 meses): media 2, varianza muestral 120·4/119.
    esperado = (120 * 4 / 119) / 2.0
    assert pruebas.indice_dispersion(cat, ANTES, 5.0) == pytest.approx(esperado, rel=1e-12)
    assert esperado > 1.0001   # el dato sintético sí produce sobredispersión


def test_indice_de_dispersion_ignora_posteriores_y_fuera_de_rejilla():
    base = _alterno()
    sucio = base + [(_mes_lima_a_utc(2027, 1, 20), LAT, LON, 5.0)] * 7           # posteriores a antes_de
    sucio += [(pd.Timestamp(ANTES.replace(tzinfo=None)), LAT, LON, 5.0)] * 3        # justo en antes_de: no entra
    sucio += [(_mes_lima_a_utc(2017, 2, 15), 10.0, -60.0, 5.0)] * 9                 # fuera de la rejilla
    sucio += [(_mes_lima_a_utc(2017, 2, 16), LAT, LON, 4.9)] * 9                    # magnitud menor
    limpio = pruebas.indice_dispersion(_catalogo(base), ANTES, 5.0)
    assert pruebas.indice_dispersion(_catalogo(sucio), ANTES, 5.0) == limpio
    # Sin los filtros el resultado sería otro: con 7 sismos extra en febrero de 2017 (mes impar) cambia.
    con_extra = pruebas.indice_dispersion(_catalogo(base + [(_mes_lima_a_utc(2017, 2, 20), LAT, LON, 5.0)] * 7), ANTES, 5.0)
    assert con_extra != limpio


def test_indice_de_dispersion_usa_solo_los_meses_pedidos_y_el_mes_de_lima():
    # El sismo del 31 de diciembre a las 23:30 de Lima ya es 1 de enero en UTC: cuenta en diciembre.
    cat = _catalogo(_alterno() + [(pd.Timestamp(datetime(2027, 1, 1, 4, 30)), LAT, LON, 5.0)])
    # Diciembre de 2026 es un mes impar (k = 119): antes tenía 0 sismos y ahora tiene 1.
    sin = pruebas.indice_dispersion(_catalogo(_alterno()), ANTES, 5.0)
    assert pruebas.indice_dispersion(cat, ANTES, 5.0) != sin
    # Con meses=24 solo importan 2025-01 a 2026-12 (12 pares y 12 impares): la mitad de la historia no pesa.
    assert pruebas.indice_dispersion(_catalogo(_alterno()), ANTES, 5.0, meses=24) == pytest.approx((24 * 4 / 23) / 2.0, rel=1e-12)


def test_indice_de_dispersion_none_con_poca_historia_o_sin_sismos():
    assert pruebas.indice_dispersion(_catalogo(_alterno(n_meses=23, inicio=(2025, 1))), comun.inicio_mes_lima(2026, 12), 5.0) is None
    assert pruebas.indice_dispersion(_catalogo(_alterno()), ANTES, 7.0) is None      # media 0
    assert pruebas.indice_dispersion(_catalogo([]), ANTES, 5.0) is None
    # El catálogo empieza en 2025-01: 24 meses de datos bastan aunque se pidan 120.
    assert pruebas.indice_dispersion(_catalogo(_alterno(n_meses=24, inicio=(2025, 1))), comun.inicio_mes_lima(2027, 1), 5.0) is not None


# --- Prueba cL --------------------------------------------------------------------------------------------

ESPERADO_L = np.array([10.0, 1.0, 1.0, 1.0, 1e-9])


def test_cl_en_la_unidad_de_mayor_tasa_da_cuantil_alto():
    r = pruebas.prueba_l_condicional(ESPERADO_L, [5, 0, 0, 0, 0])
    assert r["cuantil"] > 0.5 and r["n"] == 5


def test_cl_en_una_unidad_de_tasa_casi_nula_da_cuantil_bajo():
    r = pruebas.prueba_l_condicional(ESPERADO_L, [0, 0, 0, 0, 5])
    assert r["cuantil"] < 0.05
    assert r["ll_observada"] < pruebas.prueba_l_condicional(ESPERADO_L, [5, 0, 0, 0, 0])["ll_observada"]


def test_cl_es_determinista_con_la_semilla_y_none_sin_sismos():
    a = pruebas.prueba_l_condicional(ESPERADO_L, [2, 1, 1, 1, 0], n_sim=300, semilla=3)
    assert a == pruebas.prueba_l_condicional(ESPERADO_L, [2, 1, 1, 1, 0], n_sim=300, semilla=3)
    assert 0.0 <= a["cuantil"] <= 1.0
    assert pruebas.prueba_l_condicional(ESPERADO_L, [0, 0, 0, 0, 0]) is None


# --- Prueba M ---------------------------------------------------------------------------------------------

def test_m_con_pocos_sismos_devuelve_none():
    assert pruebas.prueba_m(TASAS, [4.6] * 19) is None
    assert pruebas.prueba_m(TASAS, [4.6] * 20) is not None


def test_m_con_magnitudes_muy_altas_da_cuantil_bajo():
    r = pruebas.prueba_m(TASAS, [7.1] * 30)
    assert r["cuantil"] < 0.05 and r["n"] == 30


def test_m_con_mezcla_proporcional_a_las_tasas_da_cuantil_alto():
    # Esperado por clase: 8,4 / 3,5 / 0,35 / 0,05 (suma 12,3) → con N = 40, ≈ 27 / 11 / 1 / 0 (+1).
    mags = [4.6] * 27 + [5.3] * 11 + [6.4] * 1 + [7.2] * 1
    r = pruebas.prueba_m(TASAS, mags)
    assert r["cuantil"] > 0.05 and r["n"] == 40


def test_m_cuenta_los_bordes_con_tolerancia_e_ignora_lo_menor_al_primer_umbral():
    # 4,4 queda fuera; 5,0 y 6,0 y 7,0 caen en su clase aunque vengan con error de coma flotante.
    mags = [4.4] * 50 + [4.5 - 1e-12] * 10 + [5.0 - 1e-12] * 5 + [6.0] * 3 + [7.0] * 2
    assert pruebas.prueba_m(TASAS, mags)["n"] == 20
    assert pruebas.prueba_m(TASAS, mags, minimo=21) is None


def test_m_es_determinista_con_la_semilla():
    mags = [4.6] * 15 + [5.3] * 8 + [6.4] * 2
    assert pruebas.prueba_m(TASAS, mags, n_sim=200, semilla=11) == pruebas.prueba_m(TASAS, mags, n_sim=200, semilla=11)
