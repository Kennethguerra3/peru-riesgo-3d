"""Modelo de referencia `poisson_suavizado` 1.0.0: Poisson con mapa suavizado, como el de la web.

Con el catálogo anterior a la emisión:
- mapa: sismos principales (Gardner y Knopoff) M≥5 con año de Lima de 1965 a 2018, suavizados con sigma 50 km;
  el mismo mapa para todas las magnitudes;
- tasa anual de M≥4,5 y M≥5,0: de 2019 al año del último sismo (escala de magnitud de hoy) si hay al menos
  5 años desde 2019 y 30 principales M≥5 en ese tramo; si no, de 1965 a 2018 (la regla de `pronostico` en
  `web/src/app/pronosticoSismos.ts`); M≥6 y M≥7: de 1960 al año del último sismo;
- dos tasas por magnitud: `tasa_total` con todos los sismos (el número esperado, con réplicas) y
  `tasa_principal` con los principales (la probabilidad de al menos uno).

Por celda y ventana de d días: tasa_esperada = tasa_total·d/365,25·pdf y probabilidad = 1 − exp(−tasa_principal·
d/365,25·pdf). Un departamento suma sus celdas y el país ('PE') toda la rejilla; su probabilidad sale de la
tasa de principales sumada (1 − Π(1 − p_celda)).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from etl.etas import base
from etl.etas import rejilla as rj
from etl.pronostico import comun

MODELO = "poisson_suavizado"
VERSION = "1.0.0"
ROL = "referencia"
MAGNITUDES = (4.5, 5.0, 6.0, 7.0)
MAGNITUDES_CELDA = (4.5, 5.0)
PAIS = "PE"

PARAMETROS: dict = {
    "modelo": MODELO,
    "version": VERSION,
    "objetivo": "todos los sismos M>=mag_min del catalogo dentro de la rejilla, sin desagrupar",
    "catalogo": "/api/v1/sismos/historia, sismos anteriores al instante de emision, solo los de dentro de la rejilla",
    "desagrupado": {"metodo": "gardner_knopoff_1974", "uso": "mapa y tasa_principal"},
    "rejilla": {"lat_min": rj.LAT_MIN, "lat_max": rj.LAT_MAX, "lon_min": rj.LON_MIN, "lon_max": rj.LON_MAX, "paso": rj.PASO, "n_celdas": rj.N_CELDAS},
    "mapa": {"eventos": "principales", "mag_min": 5.0, "anio_desde": 1965, "anio_hasta": 2018, "sigma_km": 50.0, "fondo": 0.01},
    "magnitudes": list(MAGNITUDES),
    "magnitudes_celda": list(MAGNITUDES_CELDA),
    "tasa_m45_m5": {
        "anio_corte_escala": 2019,
        "hasta": "anio_lima_del_ultimo_sismo",
        "anios_minimos_escala_nueva": 5,
        "minimo_principales_m5_escala_nueva": 30,
        "respaldo": [1965, 2018],
    },
    "tasa_m6_m7": {"anio_desde": 1960, "hasta": "anio_lima_del_ultimo_sismo"},
    "tasa_anual": {"omitir_anios_vacios": True, "anio_en_curso": "fraccion_hasta_el_ultimo_sismo"},
    "tasa_esperada": "tasa_total*dias/365.25*pdf",
    "probabilidad": "1-exp(-tasa_principal*dias/365.25*pdf)",
    "dias_anio": base.DIAS_ANIO,
    "asignacion_departamentos": {
        "archivo": "etl/pronostico/asignacion_celdas.json",
        "sha256_json_canonico": "aadffe4beee7650be904a2ada0faaae1d57b41f0dc0fe1a0a8336067ef9d8eb4",
        "origen": "asignacionRejilla de web/src/app/pronosticoDepartamentos.ts con geo/distritos.json",
    },
}


def parametros_json() -> str:
    """JSON canónico de PARAMETROS (lo que se guarda en `pron_modelos.parametros_json`)."""
    return comun.json_canonico(PARAMETROS)


def hash_parametros() -> str:
    return comun.sha256_texto(parametros_json())


def modelo_version() -> str:
    return f"{MODELO}@{VERSION}"


@dataclass
class Ajuste:
    """Lo que el modelo aprende del catálogo: mapa (suma 1) y tasas anuales por magnitud."""

    pdf: np.ndarray
    tasa_total: dict[float, float]
    tasa_principal: dict[float, float]
    periodos: dict[float, tuple[int, int]]
    recalibrada: bool
    ultimo_anio: int
    n_eventos: int
    n_principales: int


def ajustar(catalogo: pd.DataFrame) -> Ajuste:
    """Ajusta el modelo con todo `catalogo` (columnas `time`, `latitude`, `longitude`, `magnitude`)."""
    p = PARAMETROS
    mapa_desde, mapa_hasta = p["mapa"]["anio_desde"], p["mapa"]["anio_hasta"]
    corte = p["tasa_m45_m5"]["anio_corte_escala"]
    # Solo sismos dentro de la rejilla: la evaluación cuenta los observados por celda, y una tasa con sismos de
    # fuera inflaría el número esperado. Hoy el catálogo de la API ya viene recortado a la rejilla (0 fuera).
    if not catalogo.empty:
        dentro = rj.indices_celda(catalogo["latitude"].to_numpy(dtype=float), catalogo["longitude"].to_numpy(dtype=float)) >= 0
        catalogo = catalogo.loc[dentro]
    principales = base.desagrupar(catalogo)
    if catalogo.empty:
        ultimo = float("-inf")
        ultimo_anio = mapa_hasta
    else:
        ultimo = float(np.max(base.a_ms(catalogo["time"])))
        ultimo_anio = base.anio_lima(ultimo)
    sel_mapa = base.filtrar(principales, p["mapa"]["mag_min"], mapa_desde, mapa_hasta)
    pdf = base.mapa_suavizado(
        sel_mapa["latitude"].to_numpy(dtype=float) if not sel_mapa.empty else [],
        sel_mapa["longitude"].to_numpy(dtype=float) if not sel_mapa.empty else [],
        p["mapa"]["sigma_km"],
        p["mapa"]["fondo"],
    )
    # Regla de la web: años de la escala nueva hasta el último sismo y principales M≥5 desde el corte.
    anios_nuevos = (ultimo - base.inicio_anio_lima(corte)) / (base.DIAS_ANIO * base.DIA_MS) if np.isfinite(ultimo) else 0.0
    nuevos = len(base.filtrar(principales, 5.0, corte, ultimo_anio))
    recalibrada = bool(anios_nuevos >= p["tasa_m45_m5"]["anios_minimos_escala_nueva"] and nuevos >= p["tasa_m45_m5"]["minimo_principales_m5_escala_nueva"])
    periodo_bajo = (corte, ultimo_anio) if recalibrada else tuple(p["tasa_m45_m5"]["respaldo"])
    periodo_alto = (p["tasa_m6_m7"]["anio_desde"], ultimo_anio)
    periodos = {m: (periodo_bajo if m < 6 else periodo_alto) for m in MAGNITUDES}
    tasa_total = {m: float(base.tasa_anual(catalogo, m, *periodos[m])) for m in MAGNITUDES}
    tasa_principal = {m: float(base.tasa_anual(principales, m, *periodos[m])) for m in MAGNITUDES}
    return Ajuste(pdf, tasa_total, tasa_principal, {m: (int(a), int(b)) for m, (a, b) in periodos.items()}, recalibrada, int(ultimo_anio), len(catalogo), len(principales))


def filas_de_ajuste(ajuste: Ajuste, dias: float, asignacion: list[str | None]) -> list[dict]:
    """Filas del pronóstico (celdas de M≥4,5 y M≥5,0; departamentos y país de las 4 magnitudes), en orden canónico."""
    factor = dias / base.DIAS_ANIO
    pdf = np.asarray(ajuste.pdf, dtype=float)
    por_codigo = comun.celdas_por_codigo(asignacion)
    filas: list[dict] = []
    for m in MAGNITUDES:
        total, principal = ajuste.tasa_total[m], ajuste.tasa_principal[m]
        if m in MAGNITUDES_CELDA:
            esperada = total * factor * pdf
            prob = -np.expm1(-principal * factor * pdf)
            filas.extend(_fila("celda", str(i), m, esperada[i], prob[i]) for i in range(rj.N_CELDAS))
        for codigo, celdas in por_codigo.items():
            s = float(np.sum(pdf[celdas]))
            filas.append(_fila("departamento", codigo, m, total * factor * s, -np.expm1(-principal * factor * s)))
        s = float(np.sum(pdf))
        filas.append(_fila("pais", PAIS, m, total * factor * s, -np.expm1(-principal * factor * s)))
    return ordenar(filas)


def _fila(unidad_tipo: str, unidad: str, mag_min: float, tasa_esperada, probabilidad) -> dict:
    # float() de Python: repr estable y lo mismo que vuelve de DOUBLE PRECISION.
    return {
        "unidad_tipo": unidad_tipo,
        "unidad": unidad,
        "mag_min": float(mag_min),
        "tasa_esperada": float(tasa_esperada),
        "probabilidad": min(1.0, max(0.0, float(probabilidad))),
    }


def ordenar(filas: list[dict]) -> list[dict]:
    """Orden canónico: unidad_tipo, unidad (como texto) y mag_min."""
    return sorted(filas, key=lambda f: (f["unidad_tipo"], f["unidad"], f["mag_min"]))


def hash_contenido(filas: list[dict]) -> str:
    """SHA-256 de las filas en orden canónico: `unidad_tipo|unidad|mag_min|tasa_esperada|probabilidad`, números con repr."""
    lineas = (
        f"{f['unidad_tipo']}|{f['unidad']}|{float(f['mag_min'])!r}|{float(f['tasa_esperada'])!r}|{float(f['probabilidad'])!r}\n"
        for f in ordenar(filas)
    )
    return comun.sha256_texto("".join(lineas))


def pronosticar(catalogo: pd.DataFrame, emitido_utc: datetime, ventana_inicio_utc: datetime, ventana_fin_utc: datetime,
                asignacion: list[str | None]) -> list[dict]:
    """Filas del pronóstico de [ventana_inicio, ventana_fin) con los sismos anteriores a `emitido_utc`."""
    previos = comun.ordenar_catalogo(comun.anteriores_a(catalogo, emitido_utc))
    dias = (ventana_fin_utc - ventana_inicio_utc).total_seconds() / 86_400.0
    return filas_de_ajuste(ajustar(previos), dias, asignacion)
