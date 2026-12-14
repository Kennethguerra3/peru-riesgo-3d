"""Pruebas del modelo de largo plazo de ETAS (copia de `pronosticoSismos.ts`)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from etl.etas import base
from etl.etas import rejilla as rj


def tabla(filas):
    """filas: (fecha UTC, lat, lon, mag)."""
    return pd.DataFrame(
        {
            "id": [str(i) for i in range(len(filas))],
            "time": pd.to_datetime([f[0] for f in filas], format="ISO8601"),
            "latitude": [f[1] for f in filas],
            "longitude": [f[2] for f in filas],
            "depth": [30.0] * len(filas),
            "magnitude": [f[3] for f in filas],
        }
    )


def test_ventana_gardner_knopoff_igual_que_la_web():
    km, dias = base.ventana_gardner_knopoff(6.0)
    assert km == pytest.approx(10 ** (0.1238 * 6 + 0.983))
    assert dias == pytest.approx(10 ** (0.5409 * 6 - 0.547))
    km, dias = base.ventana_gardner_knopoff(7.0)
    assert dias == pytest.approx(10 ** (0.032 * 7 + 2.7389))


def test_desagrupar_catalogo_de_cinco_eventos():
    # 20 km al norte son 20/111,19 grados.
    df = tabla(
        [
            ("2000-01-01 00:00", -12.0, -77.0, 6.0),  # principal
            ("2000-01-11 00:00", -12.0 + 20 / 111.19, -77.0, 4.5),  # réplica: 20 km y 10 días
            ("2000-01-11 00:00", -12.0 + 500 / 111.19, -77.0, 4.5),  # a 500 km: no se marca
            ("1999-12-25 00:00", -12.05, -77.0, 4.0),  # premonitor cercano: se marca
            ("2003-01-01 00:00", -12.0, -77.0, 5.0),  # años después: no se marca
        ]
    )
    principales = base.desagrupar(df)
    assert list(principales["id"]) == ["0", "2", "4"]


def test_desagrupar_no_marca_un_evento_mayor():
    df = tabla([("2000-01-01", -12.0, -77.0, 5.0), ("2000-01-02", -12.0, -77.0, 6.0)])
    assert list(base.desagrupar(df)["id"]) == ["1"]


def test_desagrupar_empates_primero_el_mas_antiguo():
    df = tabla([("2000-01-02", -12.0, -77.0, 5.0), ("2000-01-01", -12.0, -77.0, 5.0)])
    assert list(base.desagrupar(df)["id"]) == ["1"]


def test_mapa_suavizado_de_un_evento():
    mapa = base.mapa_suavizado([-12.0], [-77.0])
    assert mapa.sum() == pytest.approx(1.0)
    # El fondo uniforme de 0,01 queda repartido en todas las celdas.
    assert mapa.min() == pytest.approx(0.01 / rj.N_CELDAS)
    i = rj.indice_celda(-12.0, -77.0)
    assert int(np.argmax(mapa)) == i
    # Ninguna celda a 150 km o más (3·sigma) recibe más que el fondo.
    clat, clon = rj.centros()
    lejos = rj.distancia_km(-12.0, -77.0, clat, clon) >= 150
    assert np.allclose(mapa[lejos], 0.01 / rj.N_CELDAS)


def test_mapa_suavizado_sin_eventos_es_uniforme():
    mapa = base.mapa_suavizado([], [])
    assert np.allclose(mapa, 1 / rj.N_CELDAS)


def test_tasa_anual_y_esperado_base_de_un_catalogo_uniforme():
    # Un M5 el 1 de julio de cada año de 1965 a 2004, en lugares distintos, y un M4 justo al empezar 2005 en
    # Lima: fija el fin del catálogo para que 2004 cuente como año entero.
    filas = [(f"{a}-07-01 05:00", -10.0 - (a % 10), -76.0, 5.0) for a in range(1965, 2005)]
    filas.append(("2005-01-01 05:00", -20.0, -70.0, 4.0))
    df = tabla(filas)
    assert base.tasa_anual(df, 5.0, 1965, 2004) == pytest.approx(1.0)
    t1, t2 = pd.Timestamp("2005-01-02"), pd.Timestamp("2005-04-03")
    esperado = base.esperado_base(df, 5.0, t1, t2, 1965, 2004)
    dias = (t2 - t1).days
    assert esperado.sum() == pytest.approx(1.0 * dias / 365.25)
    # El mapa es el de los mismos principales.
    m5 = df[df["magnitude"] >= 5]
    mapa = base.mapa_suavizado(m5["latitude"], m5["longitude"])
    assert np.allclose(esperado, dias / 365.25 * mapa)


def test_tasa_anual_omite_anios_sin_datos_y_cuenta_fraccion_del_ultimo():
    df = tabla([("2001-01-01 05:00", -12.0, -77.0, 5.0), ("2003-07-02 17:00", -12.0, -77.0, 5.0)])
    # 2002 sin eventos no cuenta; 2003 cuenta hasta el 2 de julio a mediodía de Lima (fracción de año).
    fraccion = (base.ms_de("2003-07-02 17:00") - base.inicio_anio_lima(2003)) / (base.inicio_anio_lima(2004) - base.inicio_anio_lima(2003))
    assert base.tasa_anual(df, 5.0, 2001, 2003) == pytest.approx(2 / (1 + fraccion))
    assert base.tasa_anual(df, 5.0, 2001, 2003, omitir_anios_vacios=False) == pytest.approx(2 / (2 + fraccion))


def test_anio_de_lima():
    # 2000-01-01 03:00 UTC es todavía 31 de diciembre de 1999 en Lima.
    assert base.anio_lima(base.ms_de("2000-01-01 03:00")) == 1999
    assert base.anio_lima(base.ms_de("2000-01-01 05:00")) == 2000
    assert base.inicio_anio_lima(2000) == base.ms_de("2000-01-01 05:00")


def _historia_sintetica() -> dict:
    """Catálogo sintético fijo de 98 sismos (80 principales y 18 réplicas cercanas), con la forma de /sismos/historia."""
    from datetime import datetime, timedelta

    filas = []
    t0 = datetime(1995, 1, 1, 3, 0, 0)
    for i in range(80):
        t = t0 + timedelta(days=29 * i, seconds=(i * 7919) % 86400)
        lat = round(-4.0 - (i * 37 % 170) / 10, 3)
        lon = round(-81.0 + (i * 53 % 120) / 10, 3)
        mag = round(4.0 + (i * 13 % 36) / 10, 1)
        filas.append([t.strftime("%Y-%m-%dT%H:%M:%S"), lat, lon, 30, mag, None, 0])
        if i % 9 == 0:  # dos réplicas cercanas
            for k in (1, 2):
                filas.append([(t + timedelta(days=k * 3)).strftime("%Y-%m-%dT%H:%M:%S"), round(lat + 0.05 * k, 3), lon, 30, round(mag - 0.8, 1), None, 0])
    return {"campos": ["fecha_lima", "lat", "lon", "prof_km", "mag", "ubigeo", "en_mar"], "filas": filas, "total": len(filas)}


# Valores calculados por la web (web/src/app/pronosticoSismos.ts, con node --experimental-strip-types) sobre
# `_historia_sintetica()`: eventosDeHistoria → desagrupar → tasaAnual y mapaSuavizado de los principales M ≥ 5.
# La web los comprueba con el mismo catálogo en web/test/pronosticoSismosFijos.test.ts.
WEB_N_PRINCIPALES = 80
WEB_TASA5_1995_2001 = 9.087669796302198
WEB_TASA45_1990_2026 = 10.841430634185079
WEB_MAPA_TOP = [
    (4916, 0.0018981952272878247),
    (4384, 0.0018918789917131433),
    (2406, 0.0018495182249675453),
    (4195, 0.001846940057672467),
    (2595, 0.0018155216127140397),
]
WEB_MAPA_CELDA_0 = 1.6835016835016836e-06


def test_reproduce_valores_fijos_calculados_por_la_web():
    from etl.etas.catalogo import historia_a_tabla

    df = historia_a_tabla(_historia_sintetica())
    principales = base.desagrupar(df)
    assert len(df) == 98
    assert len(principales) == WEB_N_PRINCIPALES
    assert base.tasa_anual(principales, 5, 1995, 2001) == pytest.approx(WEB_TASA5_1995_2001, rel=1e-13)
    assert base.tasa_anual(principales, 4.5, 1990, 2026) == pytest.approx(WEB_TASA45_1990_2026, rel=1e-13)
    m5 = base.filtrar(principales, 5, 0, 9999)
    mapa = base.mapa_suavizado(m5["latitude"], m5["longitude"])
    orden = sorted(range(rj.N_CELDAS), key=lambda i: (-mapa[i], i))[:5]
    assert orden == [i for i, _ in WEB_MAPA_TOP]
    for i, v in WEB_MAPA_TOP:
        assert mapa[i] == pytest.approx(v, rel=1e-12)
    assert mapa[0] == pytest.approx(WEB_MAPA_CELDA_0, rel=1e-12)
