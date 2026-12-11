"""Pruebas de las utilidades comunes del ETL (puente a la Fase 0, logs, config, lote)."""
from __future__ import annotations

import json

import pytest

from etl.common.config import NOMBRES_SECRETOS, secreto
from etl.common.errores import DescuadreTotales, ErrorD1, FormatoCambiado, FuenteNoDisponible
from etl.common.logs import limpiar_texto, log_evento, reiniciar_cache
from etl.common.lote import Lote


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


def test_limpiar_texto_oculta_clave_en_url(monkeypatch):
    monkeypatch.setenv("WEATHERAPI_KEY", "ABC123")
    t = limpiar_texto("fallo GET https://api.weatherapi.com/v1/forecast.json?key=ABC123&q=Lima")
    assert "ABC123" not in t and "key=***" in t


def test_limpiar_texto_oculta_clave_suelta(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-XYZ")
    assert "tok-XYZ" not in limpiar_texto("Authorization: Bearer tok-XYZ")


def test_limpiar_texto_oculta_cuenta_y_base_d1(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "cuenta-falsa-1")
    monkeypatch.setenv("D1_DATABASE_ID", "base-falsa-2")
    t = limpiar_texto("POST https://api.cloudflare.com/client/v4/accounts/cuenta-falsa-1/d1/database/base-falsa-2/query")
    assert "cuenta-falsa-1" not in t and "base-falsa-2" not in t


def test_limpiar_texto_url_sin_secretos_queda_igual():
    assert limpiar_texto("GET https://x.org/a?q=1") == "GET https://x.org/a?q=1"


def test_log_evento_es_json_de_una_linea(capsys):
    log_evento("prueba", fuente="S1", filas=3)
    linea = capsys.readouterr().out.strip()
    assert "\n" not in linea and json.loads(linea)["fuente"] == "S1"


def test_log_evento_limpia_cadenas(monkeypatch, capsys):
    monkeypatch.setenv("OPENWEATHER_KEY", "ABC123")
    log_evento("error", mensaje="fallo https://x.org/d?appid=ABC123", detalle={"k": ["ABC123"]})
    salida = capsys.readouterr().out
    assert "ABC123" not in salida


def test_puente_reexporta_fase0():
    from etl.fase0_puente import pedir, ocultar_secretos
    assert callable(pedir) and ocultar_secretos("https://x?appid=1") == "https://x?appid=***"


def test_puente_reexporta_todo():
    from etl import fase0_puente as p
    for n in ("crear_cliente", "pedir", "Respuesta", "ocultar_secretos", "leer_clave", "quitar_secreto"):
        assert hasattr(p, n)


def test_nombres_secretos():
    assert set(NOMBRES_SECRETOS) == {
        "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID",
        "WEATHERAPI_KEY", "OPENWEATHER_KEY", "DATABASE_URL",
    }


def test_secreto_lee_entorno(monkeypatch):
    monkeypatch.setenv("WEATHERAPI_KEY", "ABC123")
    assert secreto("WEATHERAPI_KEY") == "ABC123"


def test_secreto_cae_a_leer_clave(monkeypatch):
    monkeypatch.delenv("OPENWEATHER_KEY", raising=False)
    from etl.common import config
    monkeypatch.setattr(config, "leer_clave", lambda n: "desde-fase0")
    assert secreto("OPENWEATHER_KEY") == "desde-fase0"


def test_errores_jerarquia():
    assert issubclass(FormatoCambiado, FuenteNoDisponible)
    assert issubclass(DescuadreTotales, Exception) and issubclass(ErrorD1, Exception)


def test_lote_valores_por_defecto():
    lote = Lote(fuente="S1", tabla="sismos", clave=["id"], filas=[])
    assert lote.fecha_dato_utc is None
    assert lote.columnas_sin_comparar == ("actualizado_utc",)
    assert lote.aviso is None and lote.al_escribir is None


def test_limpiar_texto_oculta_secreto_leido_fuera_del_entorno(monkeypatch):
    for n in NOMBRES_SECRETOS:
        monkeypatch.delenv(n, raising=False)
    from etl.common import config
    monkeypatch.setattr(config, "leer_clave", lambda n: "reg-falso-77" if n == "D1_DATABASE_ID" else None)
    t = limpiar_texto("POST https://api.cloudflare.com/client/v4/accounts/x/d1/database/reg-falso-77/query")
    assert "reg-falso-77" not in t and "***" in t


def test_log_evento_limpia_excepciones_y_claves(monkeypatch, capsys):
    monkeypatch.setenv("WEATHERAPI_KEY", "ABC123")
    exc = RuntimeError("fallo GET https://api.weatherapi.com/v1/f.json?key=ABC123&q=Lima y token ABC123")
    log_evento("error", error=exc, datos={"clave ABC123": 1})
    salida = capsys.readouterr().out
    assert "ABC123" not in salida and "key=***" in salida
