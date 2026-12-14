"""Rejilla de 0,25° del tablero, copia fiel de `web/src/app/pronosticoSismos.ts`.

Los valores de la rejilla son centros de celda: latitud de −23,5 a −1,25 y longitud de −83 a −66,75.
`indice_celda` redondea al centro más cercano como `Math.round` de JavaScript (0,5 hacia arriba), no
como `round` de Python (al par).
"""
from __future__ import annotations

import math

import numpy as np

LAT_MIN = -23.5
LAT_MAX = -1.25
LON_MIN = -83.0
LON_MAX = -66.75
PASO = 0.25
FILAS = 90
COLUMNAS = 66
N_CELDAS = FILAS * COLUMNAS  # 5940

R_TIERRA_KM = 6371.0
RAD = math.pi / 180
KM_GRADO = 111.19

# Rectángulo que cubre las celdas (bordes, no centros), como lista de [lat, lon]: es la región del modelo ETAS.
REGION = [
    [LAT_MIN - PASO / 2, LON_MIN - PASO / 2],
    [LAT_MAX + PASO / 2, LON_MIN - PASO / 2],
    [LAT_MAX + PASO / 2, LON_MAX + PASO / 2],
    [LAT_MIN - PASO / 2, LON_MAX + PASO / 2],
]


def redondeo_js(x):
    """`Math.round` de JavaScript: redondea 0,5 hacia arriba (también en arreglos)."""
    return np.floor(np.asarray(x, dtype=float) + 0.5)


def indice_celda(lat: float, lon: float) -> int:
    """Índice de la celda más cercana a (lat, lon), o −1 fuera de la rejilla (como `indiceCelda`)."""
    f = math.floor((lat - LAT_MIN) / PASO + 0.5)
    c = math.floor((lon - LON_MIN) / PASO + 0.5)
    if f < 0 or f >= FILAS or c < 0 or c >= COLUMNAS:
        return -1
    return f * COLUMNAS + c


def indices_celda(lat, lon) -> np.ndarray:
    """`indice_celda` vectorizado: arreglo de índices (−1 fuera de la rejilla o con coordenadas no finitas)."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    with np.errstate(invalid="ignore"):
        f = redondeo_js((lat - LAT_MIN) / PASO)
        c = redondeo_js((lon - LON_MIN) / PASO)
        dentro = np.isfinite(f) & np.isfinite(c) & (f >= 0) & (f < FILAS) & (c >= 0) & (c < COLUMNAS)
    salida = np.full(lat.shape, -1, dtype=np.int64)
    salida[dentro] = (f[dentro] * COLUMNAS + c[dentro]).astype(np.int64)
    return salida


def centro_celda(i: int) -> tuple[float, float]:
    """Centro (lat, lon) de la celda `i` (como `centroCelda`)."""
    f = i // COLUMNAS
    c = i % COLUMNAS
    return LAT_MIN + f * PASO, LON_MIN + c * PASO


def centros() -> tuple[np.ndarray, np.ndarray]:
    """Latitudes y longitudes de los centros de las N_CELDAS celdas, en el orden de los índices."""
    i = np.arange(N_CELDAS)
    return LAT_MIN + (i // COLUMNAS) * PASO, LON_MIN + (i % COLUMNAS) * PASO


def area_celda_km2(lat):
    """Área aproximada de una celda de 0,25° centrada en `lat`: (111,19·PASO)·(111,19·PASO·cos(lat))."""
    return (KM_GRADO * PASO) * (KM_GRADO * PASO * np.cos(np.asarray(lat, dtype=float) * RAD))


def distancia_km(lat1, lon1, lat2, lon2):
    """Distancia de gran círculo en km (haversine, R = 6371 km), igual que `distanciaKm` de la web."""
    lat1 = np.asarray(lat1, dtype=float)
    lat2 = np.asarray(lat2, dtype=float)
    d_lat = (lat2 - lat1) * RAD
    d_lon = (np.asarray(lon2, dtype=float) - np.asarray(lon1, dtype=float)) * RAD
    a = np.sin(d_lat / 2) ** 2 + np.cos(lat1 * RAD) * np.cos(lat2 * RAD) * np.sin(d_lon / 2) ** 2
    return 2 * R_TIERRA_KM * np.arcsin(np.minimum(1.0, np.sqrt(a)))
