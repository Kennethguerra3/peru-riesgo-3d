"""Pruebas de las pruebas CSEP (N, S, T y W)."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import stats

from etl.etas import pruebas_csep as csep


def test_prueba_n_con_la_media_pasa():
    r = csep.prueba_n(20.0, 20)
    assert r["pasa"] is True
    assert r["delta1"] == pytest.approx(1 - stats.poisson.cdf(19, 20))
    assert r["delta2"] == pytest.approx(stats.poisson.cdf(20, 20))


def test_prueba_n_sin_sismos_y_esperado_20_falla():
    r = csep.prueba_n(20.0, 0)
    assert r["pasa"] is False
    assert r["delta1"] == 1.0
    assert r["delta2"] == pytest.approx(np.exp(-20))


def test_prueba_n_con_demasiados_sismos_falla():
    assert csep.prueba_n(5.0, 30)["pasa"] is False


def test_prueba_t_de_un_modelo_contra_si_mismo():
    rng = np.random.default_rng(1)
    tasas = rng.uniform(0.01, 1, 200)
    obs = rng.integers(0, 200, 40)
    r = csep.prueba_t(tasas, tasas, obs)
    assert r["ganancia"] == pytest.approx(0.0, abs=1e-12)
    assert r["ic95"][0] <= 0 <= r["ic95"][1]
    assert r["gana"] is False
    assert csep.prueba_w(tasas, tasas, obs)["gana"] is False


def test_prueba_t_con_un_modelo_que_concentra_la_tasa_donde_ocurren():
    n = 100
    uniforme = np.full(n, 0.2)
    concentrado = np.full(n, 0.02)
    concentrado[:10] = 1.82  # mismo total (20) que el uniforme
    rng = np.random.default_rng(2)
    obs = rng.integers(0, 10, 20)  # todos los sismos en las 10 casillas con más tasa
    r = csep.prueba_t(concentrado, uniforme, obs)
    assert r["ganancia"] == pytest.approx(np.log(1.82 / 0.2))
    assert r["ganancia"] > 0
    w = csep.prueba_w(concentrado, uniforme, obs)
    assert w["gana"] is True
    # Con tasas distintas entre casillas el intervalo tiene ancho y queda por encima de 0.
    concentrado[:10] = np.linspace(1.5, 2.1, 10)
    r = csep.prueba_t(concentrado, uniforme, obs)
    assert r["ic95"][0] > 0 and r["gana"] is True


def test_prueba_t_corrige_por_el_total_esperado():
    a = np.full(10, 2.0)
    b = np.full(10, 1.0)
    obs = np.arange(10)
    # ln 2 por sismo menos (20 − 10)/10.
    assert csep.prueba_t(a, b, obs)["ganancia"] == pytest.approx(np.log(2) - 1)


def test_prueba_s_pasa_con_sismos_donde_dice_el_modelo_y_falla_si_no():
    n = 500
    tasas = np.full(n, 0.001)
    tasas[:20] = 1.0
    rng = np.random.default_rng(3)
    obs_bien = rng.integers(0, 20, 30)
    obs_mal = rng.integers(100, 500, 30)
    assert csep.prueba_s(tasas, obs_bien, n_sim=500, semilla=1)["pasa"] is True
    assert csep.prueba_s(tasas, obs_mal, n_sim=500, semilla=1)["pasa"] is False


def test_prueba_s_con_pocos_sismos_no_decide():
    r = csep.prueba_s(np.ones(50), [1, 2, 3], n_sim=10)
    assert r["pasa"] is None and "motivo" in r


def test_tasas_acotadas_por_abajo():
    a = np.array([0.0, 1.0])
    b = np.array([1.0, 1.0])
    r = csep.prueba_t(a, b, [0, 0, 1])
    assert np.isfinite(r["ganancia"])
