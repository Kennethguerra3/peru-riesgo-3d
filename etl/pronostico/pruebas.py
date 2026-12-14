"""Pruebas de consistencia del pronóstico que la evaluación necesita además de la N y la S de `etl.etas.pruebas_csep`.

- Binomial negativa para el número de sismos (cubre el exceso de dispersión que la Poisson no admite).
- Índice de dispersión de los conteos mensuales del catálogo (regla fija, solo con datos anteriores a la ventana).
- Prueba L condicional (cL) y prueba de magnitud (M) de Zechar, Gerstenberger y Rhoades (2010).

Todas son funciones puras; las simuladas usan `np.random.default_rng(semilla)` y dan siempre el mismo resultado.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from scipy import stats
from scipy.special import gammaln

from etl.etas import rejilla as rj
from etl.etas.pruebas_csep import PISO_TASA

LIMA = timedelta(hours=5)
MESES_MINIMOS = 24
DISPERSION_MINIMA = 1.0001
TOLERANCIA_MAG = 1e-9


def prueba_n_binomial_negativa(esperado: float, observados: int, dispersion: float | None) -> dict | None:
    """Prueba N con binomial negativa de media μ = `esperado` y varianza `dispersion` · μ.

    Con p = 1/dispersion y r = μ/(dispersion − 1), `scipy.stats.nbinom(n=r, p=p)` tiene esa media y esa varianza.
    Devuelve `{"delta1": P(X ≥ obs), "delta2": P(X ≤ obs), "dispersion": dispersion}`, o None si la dispersión falta,
    no es finita o es ≤ 1,0001, o si μ ≤ 0 (en esos casos la Poisson ya describe el conteo).
    """
    if dispersion is None:
        return None
    d = float(dispersion)
    mu = float(esperado)
    if not math.isfinite(d) or d <= DISPERSION_MINIMA or not math.isfinite(mu) or mu <= 0:
        return None
    n = int(observados)
    dist = stats.nbinom(n=mu / (d - 1.0), p=1.0 / d)
    delta1 = float(dist.sf(n - 1)) if n > 0 else 1.0
    return {"delta1": delta1, "delta2": float(dist.cdf(n)), "dispersion": d}


def _indice_mes_lima(tiempos: pd.Series) -> np.ndarray:
    """Índice de mes calendario de Lima (año · 12 + mes − 1) de instantes UTC sin zona."""
    local = pd.to_datetime(tiempos) - pd.Timedelta(LIMA)
    return (local.dt.year.to_numpy(dtype=np.int64) * 12 + local.dt.month.to_numpy(dtype=np.int64) - 1)


def indice_dispersion(catalogo: pd.DataFrame, antes_de: datetime, mag_min: float, meses: int = 120) -> float | None:
    """Varianza (ddof = 1) sobre media de los conteos mensuales de sismos M ≥ `mag_min` dentro de la rejilla.

    Usa los `meses` meses calendario de Lima completos que preceden a `antes_de` (los meses sin sismos cuentan 0) y solo
    sismos anteriores a `antes_de`: así la dispersión se fija antes de la ventana y la prueba es prospectiva. Si el
    catálogo empieza después del comienzo de ese rango, se cuenta desde su primer mes con sismos de la rejilla. Devuelve
    None con menos de 24 meses con datos o con media 0.
    """
    if catalogo.empty:
        return None
    if antes_de.tzinfo is not None:
        antes_de = antes_de.astimezone(timezone.utc).replace(tzinfo=None)
    limite = pd.Timestamp(antes_de)
    previo = catalogo.loc[pd.to_datetime(catalogo["time"]) < limite]
    if previo.empty:
        return None
    celda = rj.indices_celda(previo["latitude"].to_numpy(dtype=float), previo["longitude"].to_numpy(dtype=float))
    previo = previo.loc[celda >= 0]
    if previo.empty:
        return None
    mes = _indice_mes_lima(previo["time"])
    fin = int(_indice_mes_lima(pd.Series([limite]))[0])        # el mes de `antes_de` está incompleto: no entra
    inicio = max(fin - int(meses), int(mes.min()))
    n_meses = fin - inicio
    if n_meses < MESES_MINIMOS:
        return None
    mag = previo["magnitude"].to_numpy(dtype=float) >= mag_min - TOLERANCIA_MAG
    elegidos = mes[mag & (mes >= inicio) & (mes < fin)] - inicio
    conteos = np.bincount(elegidos, minlength=n_meses).astype(float)
    media = float(conteos.mean())
    if media <= 0:
        return None
    return float(conteos.var(ddof=1) / media)


def _cuantil_multinomial(esperado, conteos, n_sim: int, semilla: int) -> dict:
    """Cuantil de la log-verosimilitud observada entre `n_sim` catálogos multinomiales con el mismo N.

    El esperado se lleva a suma N (piso de tasa `PISO_TASA`). cuantil = fracción de simulados con LL ≤ LL observada.
    """
    obs = np.asarray(conteos, dtype=float)
    n = int(round(obs.sum()))
    lam = np.maximum(np.asarray(esperado, dtype=float), PISO_TASA)
    lam = lam * (n / lam.sum())
    log_lam = np.log(lam)

    def ll(c):
        return -lam.sum() + (c * log_lam).sum(axis=-1) - gammaln(c + 1).sum(axis=-1)

    ll_obs = float(ll(obs))
    rng = np.random.default_rng(semilla)
    sim = rng.multinomial(n, lam / lam.sum(), size=int(n_sim)).astype(float)
    return {"cuantil": float(np.mean(ll(sim) <= ll_obs)), "ll_observada": ll_obs, "n": n}


def prueba_l_condicional(esperado_por_unidad, conteos_obs, n_sim: int = 1000, semilla: int = 7) -> dict | None:
    """Prueba cL: la log-verosimilitud de Poisson conjunta de lo observado frente a catálogos simulados con N fijo.

    N es la suma de los conteos observados (con N = 0 devuelve None). Devuelve `{"cuantil", "ll_observada", "n"}`;
    un cuantil bajo indica que lo observado es poco verosímil para el pronóstico (ya normalizado a N).
    """
    obs = np.asarray(conteos_obs, dtype=float)
    if obs.sum() <= 0:
        return None
    return _cuantil_multinomial(esperado_por_unidad, obs, n_sim, semilla)


def prueba_m(tasas_por_umbral: dict[float, float], magnitudes_obs, n_sim: int = 1000, semilla: int = 7, minimo: int = 20) -> dict | None:
    """Prueba M: la distribución de magnitudes observada frente a la que implican las tasas del país por umbral.

    Clase i = [umbral_i, umbral_{i+1}) y la última, abierta; esperado de la clase = T(u_i) − T(u_{i+1}) (piso `PISO_TASA`).
    Se cuentan las magnitudes ≥ el umbral menor (tolerancia 1e-9 en los bordes). Con menos de `minimo` sismos devuelve
    None. Devuelve `{"cuantil", "n"}`.
    """
    umbrales = sorted(float(u) for u in tasas_por_umbral)
    if len(umbrales) < 2:
        return None
    tasas = [float(tasas_por_umbral[u]) for u in umbrales]
    esperado = [max(tasas[i] - tasas[i + 1], PISO_TASA) for i in range(len(tasas) - 1)] + [max(tasas[-1], PISO_TASA)]
    bordes = np.array(umbrales) - TOLERANCIA_MAG
    mags = np.asarray(magnitudes_obs, dtype=float)
    clases = np.searchsorted(bordes, mags, side="right") - 1
    clases = clases[clases >= 0]
    if len(clases) < minimo:
        return None
    conteos = np.bincount(clases, minlength=len(umbrales))
    r = _cuantil_multinomial(esperado, conteos, n_sim, semilla)
    return {"cuantil": r["cuantil"], "n": r["n"]}
