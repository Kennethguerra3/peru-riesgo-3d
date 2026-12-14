"""Modelo de largo plazo, copia fiel de `web/src/app/pronosticoSismos.ts`.

Mismas fórmulas y mismo orden de operaciones que `ventanaGardnerKnopoff`, `desagrupar`, `tasaAnual` y
`mapaSuavizado`, y año de Lima como `anioLima` e `inicioAnioLima` (`web/src/nucleo/lineaTiempo.ts`).
Los instantes se manejan como en la web: milisegundos UTC en coma flotante.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from etl.etas import rejilla as rj

DIA_MS = 86_400_000.0
DIAS_ANIO = 365.25
LIMA_MS = 5 * 3_600_000


def a_ms(tiempos) -> np.ndarray:
    """Instantes (datetime UTC sin zona, Series o arreglo) a milisegundos UTC en coma flotante."""
    t = pd.to_datetime(pd.Series(tiempos) if not isinstance(tiempos, pd.Series) else tiempos)
    return (t.to_numpy(dtype="datetime64[ns]").astype(np.int64) // 1_000_000).astype(float)


def ms_de(fecha: datetime | pd.Timestamp | str) -> float:
    """Un instante (sin zona = UTC) a milisegundos UTC."""
    ts = pd.Timestamp(fecha)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return float(ts.value // 1_000_000)


def inicio_anio_lima(anio: int) -> float:
    """Inicio (ms UTC) del 1 de enero de `anio` en Lima (00:00 de Lima = 05:00 UTC)."""
    return datetime(anio, 1, 1, 5, tzinfo=timezone.utc).timestamp() * 1000.0


def anios_lima(t_ms) -> np.ndarray:
    """Año de Lima (UTC−5) de cada instante en ms UTC."""
    t = np.asarray(t_ms, dtype=float) - LIMA_MS
    return (t.astype("int64").astype("datetime64[ms]").astype("datetime64[Y]").astype(int) + 1970)


def anio_lima(t_ms: float) -> int:
    """Año de Lima (UTC−5) de un instante en ms UTC."""
    return int(anios_lima(np.array([t_ms]))[0])


def ventana_gardner_knopoff(m: float) -> tuple[float, float]:
    """Ventanas de Gardner y Knopoff (1974): (distancia en km, tiempo en días) para la magnitud m."""
    km = 10 ** (0.1238 * m + 0.983)
    dias = 10 ** (0.032 * m + 2.7389) if m >= 6.5 else 10 ** (0.5409 * m - 0.547)
    return km, dias


def _eventos(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    return (
        a_ms(df["time"]),
        df["latitude"].to_numpy(dtype=float),
        df["longitude"].to_numpy(dtype=float),
        df["magnitude"].to_numpy(dtype=float),
    )


def marcar_replicas(t: np.ndarray, lat: np.ndarray, lon: np.ndarray, mag: np.ndarray) -> np.ndarray:
    """Marcado de Gardner y Knopoff sobre arreglos; devuelve True en los eventos marcados (réplicas o premonitores).

    De mayor a menor magnitud (empates: primero el más antiguo), cada evento no marcado marca a todo evento de
    magnitud menor o igual a distancia ≤ L y |Δt| ≤ T.
    """
    n = len(t)
    por_tiempo = np.argsort(t, kind="stable")
    tiempos = t[por_tiempo]
    por_mag = np.lexsort((t, -mag))  # magnitud descendente; empates por tiempo ascendente (estable)
    marcado = np.zeros(n, dtype=bool)
    for i in por_mag:
        if marcado[i]:
            continue
        km, dias = ventana_gardner_knopoff(mag[i])
        dt = dias * DIA_MS
        grados_lat = km / 111.19
        lo = np.searchsorted(tiempos, t[i] - dt, side="left")
        fin = np.searchsorted(tiempos, t[i] + dt + 1, side="left")
        if fin - lo <= 1:
            continue
        cand = por_tiempo[lo:fin]
        sel = (cand != i) & ~marcado[cand] & (mag[cand] <= mag[i]) & (np.abs(lat[cand] - lat[i]) <= grados_lat)
        cand = cand[sel]
        if not len(cand):
            continue
        sel = (np.abs(t[cand] - t[i]) <= dt) & (rj.distancia_km(lat[i], lon[i], lat[cand], lon[cand]) <= km)
        marcado[cand[sel]] = True
    return marcado


def desagrupar(df: pd.DataFrame) -> pd.DataFrame:
    """Sismos principales (no marcados) con Gardner y Knopoff, en el orden de entrada (como `desagrupar`)."""
    if df.empty:
        return df.copy()
    marcado = marcar_replicas(*_eventos(df))
    return df.loc[~marcado].copy()


def tasa_anual(principales: pd.DataFrame, mag_min: float, anio_desde: int, anio_hasta: int, omitir_anios_vacios: bool = True) -> float:
    """Tasa anual de eventos M ≥ mag_min con año de Lima en [anio_desde, anio_hasta] (como `tasaAnual`).

    El año en curso (el del último evento) cuenta como fracción hasta ese evento; un año sin ningún evento en
    `principales` se toma como hueco del catálogo y no cuenta (salvo `omitir_anios_vacios=False`).
    """
    if principales.empty:
        return 0.0
    t, _, _, mag = _eventos(principales)
    fin = float(np.max(t))
    anios = anios_lima(t)
    con_datos = set(int(a) for a in np.unique(anios))
    cuenta_anios = 0.0
    for a in range(anio_desde, anio_hasta + 1):
        if omitir_anios_vacios and a not in con_datos:
            continue
        ini = inicio_anio_lima(a)
        sig = inicio_anio_lima(a + 1)
        cuenta_anios += min(1.0, max(0.0, (min(sig, fin) - ini) / (sig - ini)))
    if not cuenta_anios > 0:
        return 0.0
    n = int(np.sum((mag >= mag_min - 1e-9) & (anios >= anio_desde) & (anios <= anio_hasta)))
    return n / cuenta_anios


def mapa_suavizado(lat, lon, sigma_km: float = 50.0, fondo: float = 0.01) -> np.ndarray:
    """Densidad espacial suavizada (Frankel 1995) en la rejilla, igual que `mapaSuavizado` de la web.

    Cada evento reparte un peso de 1 entre las celdas a menos de 3·sigma con el núcleo exp(−d²/sigma²); el total
    se normaliza a suma 1 y se mezcla con un fondo uniforme: (1 − fondo)·suavizado + fondo/N_CELDAS. Sin
    eventos, uniforme.
    """
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    mapa = np.zeros(rj.N_CELDAS)
    radio = 3 * sigma_km
    s2 = sigma_km * sigma_km
    d_fila = math.ceil(radio / 111.19 / rj.PASO) + 1
    for la, lo in zip(lat, lon):
        f0 = math.floor((la - rj.LAT_MIN) / rj.PASO + 0.5)
        c0 = math.floor((lo - rj.LON_MIN) / rj.PASO + 0.5)
        km_lon = max(1.0, 111.19 * math.cos(la * rj.RAD))
        d_col = math.ceil(radio / km_lon / rj.PASO) + 1
        f_ini, f_fin = max(0, f0 - d_fila), min(rj.FILAS - 1, f0 + d_fila)
        c_ini, c_fin = max(0, c0 - d_col), min(rj.COLUMNAS - 1, c0 + d_col)
        if f_ini > f_fin or c_ini > c_fin:
            continue
        ff, cc = np.meshgrid(np.arange(f_ini, f_fin + 1), np.arange(c_ini, c_fin + 1), indexing="ij")
        ff = ff.ravel()
        cc = cc.ravel()
        d = rj.distancia_km(la, lo, rj.LAT_MIN + ff * rj.PASO, rj.LON_MIN + cc * rj.PASO)
        dentro = d < radio
        if not np.any(dentro):
            continue
        w = np.exp(-(d[dentro] ** 2) / s2)
        suma = float(np.sum(w))
        if not suma > 0:
            continue
        np.add.at(mapa, ff[dentro] * rj.COLUMNAS + cc[dentro], w / suma)
    total = float(np.sum(mapa))
    uniforme = 1.0 / rj.N_CELDAS
    if total > 0:
        return (1 - fondo) * (mapa / total) + fondo * uniforme
    return np.full(rj.N_CELDAS, uniforme)


def filtrar(df: pd.DataFrame, mag_min: float, anio_desde: int, anio_hasta: int) -> pd.DataFrame:
    """Eventos con magnitud ≥ mag_min y año de Lima en [anio_desde, anio_hasta] (como `filtrar` de la web)."""
    if df.empty:
        return df
    anios = anios_lima(a_ms(df["time"]))
    sel = (df["magnitude"].to_numpy(dtype=float) >= mag_min - 1e-9) & (anios >= anio_desde) & (anios <= anio_hasta)
    return df.loc[sel]


def anteriores(df: pd.DataFrame, t1) -> pd.DataFrame:
    """Eventos con instante estrictamente anterior a t1."""
    return df.loc[a_ms(df["time"]) < ms_de(t1)]


def esperado_base(principales: pd.DataFrame, m: float, t1, t2, anio_desde: int, anio_hasta: int, sigma_km: float = 50.0) -> np.ndarray:
    """Número esperado de sismos principales M ≥ m por celda en [t1, t2).

    Tasa anual de M ≥ m (principales anteriores a t1 con año de Lima en anio_desde..anio_hasta) × (t2 − t1) en
    años de 365,25 días × mapa suavizado de esos mismos principales M ≥ m.
    """
    tasa, mapa = tasa_y_mapa(principales, m, t1, anio_desde, anio_hasta, sigma_km)
    dias = (ms_de(t2) - ms_de(t1)) / DIA_MS
    return tasa * dias / DIAS_ANIO * mapa


def tasa_y_mapa(principales: pd.DataFrame, m: float, t1, anio_desde: int, anio_hasta: int, sigma_km: float = 50.0) -> tuple[float, np.ndarray]:
    """Tasa anual de M ≥ m y mapa suavizado (suma 1) con los principales anteriores a t1 de anio_desde..anio_hasta."""
    previos = anteriores(principales, t1)
    tasa = tasa_anual(previos, m, anio_desde, anio_hasta)
    sel = filtrar(previos, m, anio_desde, anio_hasta)
    mapa = mapa_suavizado(sel["latitude"].to_numpy(dtype=float), sel["longitude"].to_numpy(dtype=float), sigma_km)
    return tasa, mapa
