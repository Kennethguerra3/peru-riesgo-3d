"""Pruebas del modelo poisson_suavizado del registro de pronósticos (catálogos SINTÉTICOS, no datos reales)."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from etl.etas import base
from etl.etas import rejilla as rj
from etl.pronostico import comun, modelo

# 100 lugares a 0,5° (unos 55 km) entre sí, como la prueba «años de corte» de web/test/pronosticoSismos.test.ts.
LUGARES = [(-5 - (i // 10) * 0.5, -80 + (i % 10) * 0.5) for i in range(100)]


def sintetico_anios_de_corte() -> pd.DataFrame:
    """Catálogo sintético: 100 M5,1 por año de 1965 a 2018 y 45 desde 2019 hasta el 15/06/2026."""
    filas = []
    for a in range(1965, 2027):
        n = 100 if a <= 2018 else 45
        for i in range(n):
            t = pd.Timestamp(a, 6, 15, 17) + pd.Timedelta(hours=i)
            filas.append((t, LUGARES[i][0], LUGARES[i][1], 30.0, 5.1))
    df = pd.DataFrame(filas, columns=["time", "latitude", "longitude", "depth", "magnitude"])
    df.insert(0, "id", [str(i) for i in range(len(df))])
    return df


def sintetico_completo() -> pd.DataFrame:
    """El catálogo anterior más sismos sintéticos M4,6, M6,2 y M7,1 y una réplica cercana (para que total ≠ principal)."""
    df = sintetico_anios_de_corte()
    extra = []
    for a in range(1960, 2027):
        extra.append((pd.Timestamp(a, 3, 1, 12), -15.0, -75.0, 40.0, 6.2))
        extra.append((pd.Timestamp(a, 3, 2, 12), -15.05, -75.0, 40.0, 4.6))  # réplica del M6,2
        extra.append((pd.Timestamp(a, 9, 1, 3), -10.0, -78.0, 60.0, 4.6))
        if a % 10 == 0:
            extra.append((pd.Timestamp(a, 11, 1, 8), -18.0, -71.0, 50.0, 7.1))
    e = pd.DataFrame(extra, columns=["time", "latitude", "longitude", "depth", "magnitude"])
    e.insert(0, "id", [f"x{i}" for i in range(len(e))])
    return pd.concat([df, e], ignore_index=True)


@pytest.fixture(scope="module")
def asignacion():
    return comun.cargar_asignacion()


@pytest.fixture(scope="module")
def filas_completas(asignacion):
    cat = sintetico_completo()
    inicio, fin = comun.ventana_mes(2027, 1)
    return modelo.pronosticar(cat, datetime(2026, 12, 14, 12, tzinfo=timezone.utc), inicio, fin, asignacion)


def test_asignacion_tiene_5940_celdas_y_25_departamentos(asignacion):
    assert len(asignacion) == rj.N_CELDAS == 5940
    assert len(comun.codigos_departamento(asignacion)) == 25
    assert all(c is None or (isinstance(c, str) and len(c) == 2) for c in asignacion)
    assert comun.hash_asignacion(asignacion) == modelo.PARAMETROS["asignacion_departamentos"]["sha256_json_canonico"]


def test_el_modelo_da_11984_filas(filas_completas):
    assert len(filas_completas) == 11_984
    tipos = pd.Series([f["unidad_tipo"] for f in filas_completas]).value_counts().to_dict()
    assert tipos == {"celda": 11_880, "departamento": 100, "pais": 4}
    claves = {(f["unidad_tipo"], f["unidad"], f["mag_min"]) for f in filas_completas}
    assert len(claves) == 11_984


def test_celdas_suman_lo_mismo_que_el_pais_y_probabilidades_validas(filas_completas):
    for m in modelo.MAGNITUDES_CELDA:
        celdas = sum(f["tasa_esperada"] for f in filas_completas if f["unidad_tipo"] == "celda" and f["mag_min"] == m)
        pais = next(f["tasa_esperada"] for f in filas_completas if f["unidad_tipo"] == "pais" and f["mag_min"] == m)
        assert celdas == pytest.approx(pais, rel=1e-9)
        # La probabilidad del país es 1 − Π(1 − p_celda).
        p_celdas = [f["probabilidad"] for f in filas_completas if f["unidad_tipo"] == "celda" and f["mag_min"] == m]
        p_pais = next(f["probabilidad"] for f in filas_completas if f["unidad_tipo"] == "pais" and f["mag_min"] == m)
        assert -math.expm1(sum(math.log1p(-p) for p in p_celdas)) == pytest.approx(p_pais, rel=1e-9)
    for f in filas_completas:
        assert 0.0 <= f["probabilidad"] <= 1.0
        assert f["tasa_esperada"] >= 0.0


def test_probabilidad_no_supera_la_de_la_tasa_total_si_principal_menor(asignacion):
    cat = sintetico_completo()
    ajuste = modelo.ajustar(comun.anteriores_a(cat, datetime(2026, 12, 14, tzinfo=timezone.utc)))
    for m in modelo.MAGNITUDES:
        assert ajuste.tasa_principal[m] <= ajuste.tasa_total[m]
    # La réplica sintética hace que la tasa total de M4,5 supere a la de principales.
    assert ajuste.tasa_principal[4.5] < ajuste.tasa_total[4.5]
    for f in modelo.filas_de_ajuste(ajuste, 31.0, asignacion):
        assert f["probabilidad"] <= -math.expm1(-f["tasa_esperada"]) + 1e-15


def test_recalibracion_coincide_con_la_web():
    # Cifras de la prueba «años de corte» de web/test/pronosticoSismos.test.ts.
    eventos = sintetico_anios_de_corte()
    ajuste = modelo.ajustar(eventos)
    tasa_hoy = base.tasa_anual(eventos, 5, 2019, 2026)
    assert tasa_hoy == pytest.approx(48.27, abs=0.05)
    assert ajuste.tasa_total[5.0] == pytest.approx(tasa_hoy, rel=1e-9)
    assert ajuste.tasa_principal[5.0] == pytest.approx(tasa_hoy, rel=1e-9)
    assert ajuste.tasa_total[4.5] == pytest.approx(tasa_hoy, rel=1e-9)
    assert ajuste.recalibrada is True
    assert ajuste.periodos[5.0] == (2019, 2026)
    assert ajuste.periodos[6.0] == (1960, 2026)
    assert ajuste.tasa_total[6.0] == 0.0
    # Con menos de 5 años de la escala nueva (catálogo hasta 2021) vuelve a 1965-2018.
    corto = modelo.ajustar(eventos.loc[eventos["time"] < pd.Timestamp(2022, 1, 1)].reset_index(drop=True))
    assert corto.recalibrada is False
    assert corto.tasa_total[5.0] == pytest.approx(100, rel=1e-9)
    assert corto.periodos[5.0] == (1965, 2018)
    # Con 5 años o más pero menos de 30 principales M5 desde 2019, también.
    sel = (eventos["time"] < pd.Timestamp(2019, 1, 1)) | ((eventos["latitude"] > -5.1) & (eventos["longitude"] < -79.9))
    pocos = modelo.ajustar(eventos.loc[sel].reset_index(drop=True))
    assert pocos.recalibrada is False
    assert pocos.tasa_total[5.0] == pytest.approx(100, rel=1e-9)
    assert pocos.periodos[5.0] == (1965, 2018)
    # Un año vacío (2024) no cuenta en la tasa recalibrada.
    sin2024 = eventos.loc[base.anios_lima(base.a_ms(eventos["time"])) != 2024].reset_index(drop=True)
    a = modelo.ajustar(sin2024)
    assert a.recalibrada is True
    assert a.tasa_total[5.0] == pytest.approx(315 / (360 / tasa_hoy - 1), rel=1e-6)


def test_tasa_esperada_y_probabilidad_por_celda(asignacion):
    eventos = sintetico_anios_de_corte()
    ajuste = modelo.ajustar(eventos)
    filas = modelo.filas_de_ajuste(ajuste, 31.0, asignacion)
    i = int(np.argmax(ajuste.pdf))
    f = next(x for x in filas if x["unidad_tipo"] == "celda" and x["unidad"] == str(i) and x["mag_min"] == 5.0)
    assert f["tasa_esperada"] == pytest.approx(ajuste.tasa_total[5.0] * 31 / 365.25 * ajuste.pdf[i], rel=1e-12)
    assert f["probabilidad"] == pytest.approx(1 - math.exp(-ajuste.tasa_principal[5.0] * 31 / 365.25 * ajuste.pdf[i]), rel=1e-12)


def test_hash_parametros_es_determinista_y_cambia_con_los_parametros(monkeypatch):
    h = modelo.hash_parametros()
    assert h == modelo.hash_parametros()
    assert len(h) == 64
    assert h == comun.sha256_texto(comun.json_canonico(modelo.PARAMETROS))
    otro = dict(modelo.PARAMETROS, mapa={**modelo.PARAMETROS["mapa"], "sigma_km": 40.0})
    monkeypatch.setattr(modelo, "PARAMETROS", otro)
    assert modelo.hash_parametros() != h


def test_hash_contenido_es_determinista_e_independiente_del_orden(filas_completas):
    h = modelo.hash_contenido(filas_completas)
    assert h == modelo.hash_contenido(list(reversed(filas_completas)))
    cambiada = [dict(f) for f in filas_completas]
    cambiada[0]["tasa_esperada"] = math.nextafter(cambiada[0]["tasa_esperada"], math.inf)
    assert modelo.hash_contenido(cambiada) != h


def test_sismos_fuera_de_la_rejilla_no_cuentan_en_la_tasa():
    cat = sintetico_completo()
    lejos = pd.DataFrame(
        [("y%d" % a, pd.Timestamp(a, 6, 1, 12), 2.0, -78.0, 20.0, 6.5) for a in range(1960, 2027)],
        columns=["id", "time", "latitude", "longitude", "depth", "magnitude"],
    )
    con_lejos = pd.concat([cat, lejos], ignore_index=True)
    a, b = modelo.ajustar(cat), modelo.ajustar(con_lejos)
    assert a.tasa_total == b.tasa_total
    assert a.tasa_principal == b.tasa_principal
    assert np.array_equal(a.pdf, b.pdf)
