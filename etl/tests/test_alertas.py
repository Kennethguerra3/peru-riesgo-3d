"""Pruebas de las alertas (fuentes que fallan y sismos rojos) contra una D1 local (sin red)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from etl import alertas
from etl.load.d1 import D1Local, aplicar_esquema

AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
FORMATO = "%Y-%m-%dT%H:%M:%SZ"


@pytest.fixture
def d1():
    base = D1Local()
    aplicar_esquema(base)
    return base


def _corrida(d1, run_id, fuente, inicio, estado="ok", error=None, grupo="sismos"):
    d1.consultar(
        "INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, fin_utc, filas_leidas, filas_escritas, estado, "
        "error, escrituras_d1) VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, 0)",
        [run_id, grupo, fuente, inicio.strftime(FORMATO), inicio.strftime(FORMATO), estado, error])
    # `source_health` guarda el estado de la última corrida, como hace `etl.run`.
    d1.consultar(
        "INSERT INTO source_health (fuente, ultimo_intento_utc, estado, desactualizada) VALUES (?, ?, ?, 0) "
        "ON CONFLICT (fuente) DO UPDATE SET estado = excluded.estado, ultimo_intento_utc = excluded.ultimo_intento_utc "
        "WHERE excluded.ultimo_intento_utc >= source_health.ultimo_intento_utc",
        [fuente, inicio.strftime(FORMATO), estado])


def _distrito(d1, ubigeo="150101", distrito="Lima", provincia="Lima", departamento="Lima"):
    d1.consultar("INSERT INTO dim_ubigeo (ubigeo, nivel, departamento, provincia, distrito) VALUES (?, 'distrito', ?, ?, ?)",
                 [ubigeo, departamento, provincia, distrito])


def _sismo(d1, sismo_id, fecha, mag=6.4, nivel="rojo", zona=1, en_mar=0, ubigeo="150101", prof=35.0,
           url="https://earthquake.usgs.gov/earthquakes/eventpage/us7000abcd"):
    d1.consultar(
        "INSERT INTO fact_sismos (sismo_id, fecha_utc, lat, lon, prof_km, mag, ubigeo, en_mar, zona_peru, nivel_alerta, "
        "url_fuente) VALUES (?, ?, -12.0, -77.0, ?, ?, ?, ?, ?, ?, ?)",
        [sismo_id, fecha.strftime(FORMATO), prof, mag, ubigeo, en_mar, zona, nivel, url])


def _claves(lista):
    return [a.clave for a in lista]


# --- Fuente fallando -------------------------------------------------------------------------------

def test_tres_fallos_seguidos_dan_alerta(d1):
    for i, estado in enumerate(["error", "fallo_fuente", "fallo_fuente"]):
        _corrida(d1, f"s1-{i}", "S1", AHORA - timedelta(hours=3 - i), estado, "ConnectTimeout: sin respuesta")
    lista = alertas.revisar(d1, AHORA)
    assert _claves(lista) == ["fuente-S1"]
    alerta = lista[0]
    # La más antigua de las tres fue a las 12:00 UTC, 07:00 en Lima.
    assert alerta.titulo == "Fuente S1 falla desde 2026-12-11 07:00"
    assert alerta.cuerpo.count("ConnectTimeout: sin respuesta") == 3
    assert "fallo_fuente" in alerta.cuerpo and "etl/README.md" in alerta.cuerpo
    assert "2026-12-11 09:00" in alerta.cuerpo   # la más reciente, en hora de Lima


def test_dos_fallos_no_dan_alerta(d1):
    _corrida(d1, "a", "S1", AHORA - timedelta(hours=3), "ok")
    _corrida(d1, "b", "S1", AHORA - timedelta(hours=2), "fallo_fuente")
    _corrida(d1, "c", "S1", AHORA - timedelta(hours=1), "fallo_fuente")
    assert alertas.revisar(d1, AHORA) == []


def test_solo_cuentan_las_ultimas_tres_corridas(d1):
    for i in range(4):
        _corrida(d1, f"v-{i}", "S7", AHORA - timedelta(days=10 - i), "error", grupo="diario")
    _corrida(d1, "nuevo", "S7", AHORA - timedelta(hours=1), "ok", grupo="diario")
    assert alertas.revisar(d1, AHORA) == []


def test_fuente_con_menos_de_tres_corridas_no_da_alerta(d1):
    _corrida(d1, "x", "S8", AHORA - timedelta(hours=1), "error", grupo="cada12h")
    assert alertas.revisar(d1, AHORA) == []


def test_fuentes_ok_son_las_que_terminaron_bien_la_ultima_vez(d1):
    _corrida(d1, "a", "S1", AHORA - timedelta(hours=2), "error")
    _corrida(d1, "b", "S1", AHORA - timedelta(hours=1), "ok")
    _corrida(d1, "c", "S2", AHORA - timedelta(hours=1), "fallo_fuente")
    _corrida(d1, "d", "S6", AHORA - timedelta(hours=1), "sin_datos", grupo="diario")
    assert alertas.fuentes_ok(d1) == ["S1"]


def test_el_cuerpo_no_muestra_secretos(d1):
    errores = ["Error 401: Bearer abc123 rechazado", "token cfat_XYZ987 vencido",
               "Falta la variable CLOUDFLARE_API_TOKEN"]
    for i, error in enumerate(errores):
        _corrida(d1, f"t-{i}", "S12", AHORA - timedelta(hours=3 - i), "error", error, grupo="cada6h")
    (alerta,) = alertas.revisar(d1, AHORA)
    for texto in (alerta.cuerpo, alerta.titulo):
        minusculas = texto.lower()
        assert "token" not in minusculas and "bearer" not in minusculas and "cfat_" not in minusculas
    assert "abc123" not in alerta.cuerpo and "XYZ987" not in alerta.cuerpo


def test_la_lectura_de_etl_runs_es_por_fuente_y_acotada(d1):
    """Cada fuente se lee con LIMIT 3 por el índice (fuente, inicio_utc); no se recorre toda la tabla."""
    consultas: list[str] = []
    original = d1.consultar

    def espia(sql, params=None):
        consultas.append(sql)
        return original(sql, params)

    for i in range(3):
        _corrida(d1, f"e-{i}", "S2", AHORA - timedelta(hours=3 - i), "error")
    d1.consultar = espia
    alertas.revisar(d1, AHORA)
    sobre_runs = [s for s in consultas if "etl_runs" in s]
    assert sobre_runs and all("LIMIT 3" in s and "fuente = ?" in s for s in sobre_runs)


# --- Sismo rojo ------------------------------------------------------------------------------------

def test_sismo_rojo_de_hace_5_horas_da_alerta(d1):
    _distrito(d1, "150101", "Lima", "Lima", "Lima")
    _sismo(d1, "igp:2026-0815", AHORA - timedelta(hours=5), mag=6.4, prof=35.4)
    (alerta,) = alertas.revisar(d1, AHORA)
    assert alerta.clave == "sismo-igp:2026-0815"
    assert alerta.titulo == "Sismo de magnitud 6.4 en Lima, Lima, Lima (2026-12-11 05:00)"
    assert "6.4" in alerta.cuerpo and "35 km" in alerta.cuerpo
    assert "https://earthquake.usgs.gov/earthquakes/eventpage/us7000abcd" in alerta.cuerpo
    assert "Información referencial. Consulta al IGP y a INDECI." in alerta.cuerpo
    assert "hora de Lima" in alerta.cuerpo


def test_sismo_rojo_de_hace_7_horas_no_da_alerta(d1):
    _sismo(d1, "igp:viejo", AHORA - timedelta(hours=7))
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_rojo_fuera_de_la_zona_no_da_alerta(d1):
    _sismo(d1, "usgs:chile", AHORA - timedelta(hours=1), zona=0, ubigeo=None)
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_amarillo_no_da_alerta(d1):
    _sismo(d1, "igp:medio", AHORA - timedelta(hours=1), mag=5.0, nivel="amarillo")
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_en_el_mar_dice_frente_a(d1):
    _distrito(d1, "150501", "Chilca", "Cañete", "Lima")
    _sismo(d1, "igp:mar", AHORA - timedelta(hours=2), en_mar=1, ubigeo="150501")
    (alerta,) = alertas.revisar(d1, AHORA)
    assert "en el mar, frente a Chilca, Cañete, Lima" in alerta.titulo
    assert "en el mar, frente a Chilca, Cañete, Lima" in alerta.cuerpo


def test_sismo_sin_distrito_conocido_no_rompe(d1):
    _sismo(d1, "igp:sin", AHORA - timedelta(hours=2), en_mar=1, ubigeo=None, url=None)
    (alerta,) = alertas.revisar(d1, AHORA)
    assert "en el mar, frente al Perú" in alerta.titulo


def test_claves_estables_entre_corridas(d1):
    _sismo(d1, "igp:estable", AHORA - timedelta(hours=2))
    for i in range(3):
        _corrida(d1, f"k-{i}", "S2", AHORA - timedelta(hours=3 - i), "error")
    primera = alertas.revisar(d1, AHORA)
    segunda = alertas.revisar(d1, AHORA + timedelta(minutes=15))
    assert _claves(primera) == _claves(segunda) == ["fuente-S2", "sismo-igp:estable"]
    assert [a.titulo for a in primera] == [a.titulo for a in segunda]


# --- CLI -------------------------------------------------------------------------------------------

def test_main_escribe_el_json(d1, tmp_path):
    _sismo(d1, "igp:json", AHORA - timedelta(hours=1))
    _corrida(d1, "ok-1", "S1", AHORA - timedelta(hours=1), "ok")
    salida = tmp_path / "sub" / "alertas.json"
    assert alertas.main(["--salida", str(salida)], d1=d1, ahora_utc=AHORA) == 0
    datos = json.loads(salida.read_text(encoding="utf-8"))
    assert [a["clave"] for a in datos["alertas"]] == ["sismo-igp:json"]
    assert set(datos["alertas"][0]) == {"clave", "titulo", "cuerpo"}
    assert datos["fuentes_ok"] == ["S1"]


def test_main_sin_variables_sale_con_2(tmp_path, monkeypatch):
    for nombre in ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setattr(alertas, "secreto", lambda nombre: None)
    assert alertas.main(["--salida", str(tmp_path / "a.json")]) == 2
    assert not (tmp_path / "a.json").exists()


def test_main_con_d1_caida_sale_con_1(tmp_path):
    class Caida:
        def consultar(self, sql, params=None):
            raise RuntimeError("D1 no responde")

    assert alertas.main(["--salida", str(tmp_path / "a.json")], d1=Caida(), ahora_utc=AHORA) == 1
    assert not (tmp_path / "a.json").exists()
