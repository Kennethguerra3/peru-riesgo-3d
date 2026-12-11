"""Pruebas de la verificación de salida del ETL contra una D1 local (sin red)."""
from __future__ import annotations

import contextlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from etl import cargas_unicas, run, verificar
from etl.load.d1 import D1Local, aplicar_esquema

AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
FORMATO = "%Y-%m-%dT%H:%M:%SZ"


@pytest.fixture
def d1():
    base = D1Local()
    aplicar_esquema(base)
    return base


def _sismo(d1, sismo_id, fecha, lat=-12.0, lon=-77.0):
    d1.consultar("INSERT INTO fact_sismos (sismo_id, fecha_utc, lat, lon) VALUES (?, ?, ?, ?)",
                 [sismo_id, fecha.strftime(FORMATO), lat, lon])


def _corrida(d1, run_id, grupo, fuente, inicio, estado="ok", error=None):
    d1.consultar(
        "INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, fin_utc, filas_leidas, filas_escritas, estado, "
        "error, escrituras_d1) VALUES (?, ?, ?, ?, ?, 5, 3, ?, ?, 4)",
        [run_id, grupo, fuente, inicio.strftime(FORMATO), inicio.strftime(FORMATO), estado, error])


def test_cuenta_un_par_dentro_de_60_s_y_50_km(d1):
    base = AHORA - timedelta(days=2)
    _sismo(d1, "usgs:a", base)
    _sismo(d1, "igp:a", base + timedelta(seconds=45), lat=-12.2, lon=-77.0)   # unos 22 km
    informe = verificar.construir(d1, AHORA)
    assert informe["pares_sismos_duplicados"]["cantidad"] == 1
    assert informe["pares_sismos_duplicados"]["ejemplos"] == [["usgs:a", "igp:a"]]


def test_no_cuenta_pares_fuera_de_la_regla(d1):
    base = AHORA - timedelta(days=2)
    _sismo(d1, "usgs:a", base)
    _sismo(d1, "igp:lejos", base + timedelta(seconds=30), lat=-13.0)          # unos 111 km
    _sismo(d1, "igp:tarde", base + timedelta(seconds=90))                      # 90 s
    assert verificar.construir(d1, AHORA)["pares_sismos_duplicados"]["cantidad"] == 0


def test_ignora_pares_de_hace_mas_de_30_dias(d1):
    viejo = AHORA - timedelta(days=45)
    _sismo(d1, "usgs:v", viejo)
    _sismo(d1, "igp:v", viejo + timedelta(seconds=10))
    assert verificar.construir(d1, AHORA)["pares_sismos_duplicados"]["cantidad"] == 0


def test_reporta_una_clave_duplicada(d1):
    # Con el esquema real la clave primaria lo impide: se simula una tabla sin ella.
    d1.consultar("DROP TABLE fact_clima_enso")
    d1.consultar("CREATE TABLE fact_clima_enso (indice TEXT, anio INTEGER, periodo TEXT, mes INTEGER, valor REAL, fuente TEXT)")
    for _ in range(2):
        d1.consultar("INSERT INTO fact_clima_enso (indice, anio, periodo, valor) VALUES ('ICEN', 2026, '10', 0.4)")
    claves = verificar.construir(d1, AHORA)["claves_duplicadas"]
    assert claves["fact_clima_enso"] == 1
    assert claves["fact_sismos"] == 0
    assert "etl_runs" in claves and "dim_ubigeo" in claves


def test_ultimas_tres_corridas_por_grupo_y_fuente(d1):
    for i in range(5):
        _corrida(d1, f"s1-{i}", "sismos", "S1", AHORA - timedelta(hours=i),
                 "fallo_fuente" if i == 0 else "ok", "caída" if i == 0 else None)
    _corrida(d1, "d-0", "diario", "S6", AHORA, "sin_datos")
    corridas = verificar.construir(d1, AHORA)["ultimas_corridas"]
    s1 = corridas["sismos"]["S1"]
    assert len(s1) == 3
    assert [c["inicio_utc"] for c in s1] == sorted((c["inicio_utc"] for c in s1), reverse=True)
    assert s1[0]["estado"] == "fallo_fuente" and s1[0]["error"] == "caída"
    assert set(s1[0]) == {"inicio_utc", "estado", "filas_leidas", "filas_escritas", "error"}
    assert corridas["diario"]["S6"][0]["estado"] == "sin_datos"


def test_incluye_todos_los_grupos_aunque_no_tengan_corridas(d1):
    corridas = verificar.construir(d1, AHORA)["ultimas_corridas"]
    assert set(run.GRUPOS) <= set(corridas)
    assert corridas["sismos"] == {}


def test_main_imprime_json_y_sale_en_0_si_todo_esta_limpio(d1, capsys):
    assert verificar.main([], d1=d1, ahora_utc=AHORA) == 0
    assert set(json.loads(capsys.readouterr().out)) == {"pares_sismos_duplicados", "claves_duplicadas", "ultimas_corridas"}


def test_main_sale_en_1_si_hay_pares_duplicados(d1, capsys):
    base = AHORA - timedelta(days=1)
    _sismo(d1, "usgs:a", base)
    _sismo(d1, "igp:a", base)
    assert verificar.main([], d1=d1, ahora_utc=AHORA) == 1
    assert json.loads(capsys.readouterr().out)["pares_sismos_duplicados"]["cantidad"] == 1


def test_verificar_es_una_carga_aceptada(monkeypatch):
    assert "verificar" in cargas_unicas.OPCIONES_CARGA
    assert "verificar" not in cargas_unicas.CARGAS      # no escribe: no es una carga con lotes
    llamadas = []
    monkeypatch.setattr(cargas_unicas, "ejecutar_verificar", lambda d1: llamadas.append(d1) or 0)
    monkeypatch.setattr(cargas_unicas, "secreto", lambda nombre: "x")
    monkeypatch.setattr(cargas_unicas, "crear_cliente", lambda: contextlib.nullcontext(None))
    assert cargas_unicas.main(["--carga", "verificar"]) == 0
    assert len(llamadas) == 1


def _sismo_de(d1, sismo_id, fecha, fuente, id_fuente, lat=-12.0, lon=-77.0):
    d1.consultar(f"INSERT INTO fact_sismos (sismo_id, fecha_utc, lat, lon, id_{fuente}) VALUES (?, ?, ?, ?, ?)",
                 [sismo_id, fecha.strftime(FORMATO), lat, lon, id_fuente])


def test_dos_replicas_de_la_misma_fuente_no_son_duplicados(d1):
    """La consolidación nunca une dos ids distintos de una misma fuente (réplicas del IGP): no son un par."""
    base = AHORA - timedelta(days=2)
    _sismo_de(d1, "igp:2026-0100", base, "igp", "2026-0100")
    _sismo_de(d1, "igp:2026-0101", base + timedelta(seconds=45), "igp", "2026-0101", lat=-12.2)   # unos 22 km
    informe = verificar.construir(d1, AHORA)["pares_sismos_duplicados"]
    assert informe == {"cantidad": 0, "ejemplos": []}


def test_una_fila_con_dos_fuentes_y_otra_de_una_de_ellas_no_son_un_par(d1):
    base = AHORA - timedelta(days=2)
    _sismo_de(d1, "usgs:a", base, "usgs", "a")
    d1.consultar("UPDATE fact_sismos SET id_igp = 'x' WHERE sismo_id = 'usgs:a'")
    _sismo_de(d1, "igp:y", base + timedelta(seconds=20), "igp", "y")
    assert verificar.construir(d1, AHORA)["pares_sismos_duplicados"]["cantidad"] == 0


def test_fuentes_distintas_cercanas_siguen_contando_como_par(d1):
    base = AHORA - timedelta(days=2)
    _sismo_de(d1, "usgs:a", base, "usgs", "a")
    _sismo_de(d1, "igp:a", base + timedelta(seconds=45), "igp", "a", lat=-12.2)
    assert verificar.construir(d1, AHORA)["pares_sismos_duplicados"]["cantidad"] == 1