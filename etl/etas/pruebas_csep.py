"""Pruebas CSEP sobre pronósticos en rejilla: N, S (Zechar, Gerstenberger y Rhoades 2010) y T, W (Rhoades y
otros 2011).

Un pronóstico es un arreglo de tasas esperadas por casilla (celda, o celda × ventana cuando se acumulan varias
ventanas) y los sismos observados son los índices de su casilla, uno por sismo (con repeticiones).
"""
from __future__ import annotations

import math

import numpy as np
from scipy import stats
from scipy.special import gammaln

PISO_TASA = 1e-12
MINIMO_S = 10


def _limpias(esperado) -> np.ndarray:
    return np.maximum(np.asarray(esperado, dtype=float), PISO_TASA)


def prueba_n(esperado_total: float, observados: int) -> dict:
    """Prueba N (número): delta1 = P(N ≥ n_obs) y delta2 = P(N ≤ n_obs) con N ~ Poisson(esperado_total).

    Pasa si las dos son ≥ 0,025 (prueba de dos colas al 5 %).
    """
    lam = float(esperado_total)
    n = int(observados)
    delta1 = float(stats.poisson.sf(n - 1, lam)) if n > 0 else 1.0
    delta2 = float(stats.poisson.cdf(n, lam))
    return {"n_obs": n, "n_esperado": lam, "delta1": delta1, "delta2": delta2, "pasa": bool(delta1 >= 0.025 and delta2 >= 0.025)}


def _log_verosimilitud(tasas: np.ndarray, conteos_idx: np.ndarray, conteos_n: np.ndarray) -> float:
    """Log-verosimilitud de Poisson por casilla: Σ_c [−λ_c + ω_c ln λ_c − ln ω_c!]."""
    return float(-tasas.sum() + np.sum(conteos_n * np.log(tasas[conteos_idx])) - np.sum(gammaln(conteos_n + 1)))


def prueba_s(esperado_por_celda, celdas_obs, n_sim: int = 1000, semilla: int = 7) -> dict:
    """Prueba S (espacial): log-verosimilitud con las tasas normalizadas a n_obs frente a catálogos simulados con
    n_obs sismos repartidos según esas tasas. cuantil = fracción de simulaciones con log-verosimilitud ≤ la
    observada; pasa si cuantil ≥ 0,05. Con menos de 10 observados no se decide (`pasa = None` y `motivo`).
    """
    celdas = np.asarray(celdas_obs, dtype=np.int64)
    n_obs = int(len(celdas))
    if n_obs < MINIMO_S:
        return {"cuantil": None, "pasa": None, "motivo": f"solo {n_obs} sismos observados; la prueba S pide al menos {MINIMO_S}"}
    tasas = _limpias(esperado_por_celda)
    tasas = tasas * (n_obs / tasas.sum())
    idx, n = np.unique(celdas, return_counts=True)
    ll_obs = _log_verosimilitud(tasas, idx, n)
    rng = np.random.default_rng(semilla)
    acumulada = np.cumsum(tasas / tasas.sum())
    acumulada[-1] = 1.0
    ll_sim = np.empty(n_sim)
    for k in range(n_sim):
        sim = np.searchsorted(acumulada, rng.random(n_obs), side="right")
        i, c = np.unique(sim, return_counts=True)
        ll_sim[k] = _log_verosimilitud(tasas, i, c)
    cuantil = float(np.mean(ll_sim <= ll_obs))
    return {"cuantil": cuantil, "pasa": bool(cuantil >= 0.05), "n_sim": int(n_sim)}


def _diferencias(esperado_a, esperado_b, celdas_obs) -> tuple[np.ndarray, float, int]:
    a = _limpias(esperado_a)
    b = _limpias(esperado_b)
    celdas = np.asarray(celdas_obs, dtype=np.int64)
    n = int(len(celdas))
    x = np.log(a[celdas]) - np.log(b[celdas])
    correccion = (a.sum() - b.sum()) / n if n else 0.0
    return x, float(correccion), n


def prueba_t(esperado_a, esperado_b, celdas_obs) -> dict:
    """Prueba T: ganancia de información por sismo de A sobre B,
    IGPE = (1/N)·Σ_k [ln λ_A(k) − ln λ_B(k)] − (N̂_A − N̂_B)/N, con intervalo t de Student al 95 %.
    A gana si el límite inferior es > 0.
    """
    x, correccion, n = _diferencias(esperado_a, esperado_b, celdas_obs)
    if n < 2:
        return {"ganancia": None, "ic95": None, "gana": False, "n": n, "motivo": "menos de 2 sismos observados"}
    ganancia = float(x.mean() - correccion)
    s = float(np.std(x, ddof=1))
    margen = float(stats.t.ppf(0.975, n - 1) * s / math.sqrt(n))
    lo, hi = ganancia - margen, ganancia + margen
    return {"ganancia": ganancia, "ic95": [lo, hi], "gana": bool(lo > 0), "n": n}


def prueba_w(esperado_a, esperado_b, celdas_obs) -> dict:
    """Prueba W: Wilcoxon de signos sobre ln λ_A(k) − ln λ_B(k) − (N̂_A − N̂_B)/N. A gana si la mediana es positiva y
    p < 0,05 (dos colas)."""
    x, correccion, n = _diferencias(esperado_a, esperado_b, celdas_obs)
    d = x - correccion
    if n < 2 or np.all(d == 0):
        return {"p": 1.0 if n else None, "mediana": float(np.median(d)) if n else None, "gana": False, "n": n}
    p = float(stats.wilcoxon(d).pvalue)
    mediana = float(np.median(d))
    return {"p": p, "mediana": mediana, "gana": bool(mediana > 0 and p < 0.05), "n": n}
