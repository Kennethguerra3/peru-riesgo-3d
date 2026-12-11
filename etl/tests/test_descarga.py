"""Pruebas del punto único de descarga (reintentos, espera exponencial y tope de tamaño). No salen a la red."""
from __future__ import annotations

import httpx
import pytest

from etl.common.descarga import ErrorDescarga, descargar
from etl.common.errores import FuenteNoDisponible

URL = "https://ejemplo.test/datos"


def _cliente(respuestas, peticiones=None):
    """Cliente que contesta en orden con `respuestas` (status/cuerpo o una excepción); la última se repite."""
    pendientes = list(respuestas)

    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(req)
        item = pendientes.pop(0) if len(pendientes) > 1 else pendientes[0]
        if isinstance(item, Exception):
            raise item
        status, cuerpo = item
        return httpx.Response(status, content=cuerpo)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def test_descarga_ok_a_la_primera(esperas):
    resp = descargar(_cliente([(200, b"hola")]), URL, max_bytes=100)
    assert resp.contenido == b"hola" and resp.status == 200 and esperas == []


def test_reintenta_un_503_y_luego_tiene_exito(esperas):
    peticiones = []
    resp = descargar(_cliente([(503, b"x"), (200, b"ok")], peticiones), URL, max_bytes=100)
    assert resp.contenido == b"ok"
    assert len(peticiones) == 2 and esperas == [1.0]


def test_reintenta_429_y_errores_de_red_con_espera_exponencial(esperas):
    error = httpx.ConnectError("sin conexion")
    resp = descargar(_cliente([(429, b""), error, (502, b""), (200, b"ok")]), URL, max_bytes=100)
    assert resp.contenido == b"ok"
    assert esperas == [1.0, 2.0, 4.0]


def test_agota_los_reintentos_y_sube_fuente_no_disponible(esperas):
    peticiones = []
    with pytest.raises(FuenteNoDisponible) as e:
        descargar(_cliente([(503, b"x")], peticiones), URL, max_bytes=100)
    assert isinstance(e.value, ErrorDescarga) and e.value.status == 503 and not e.value.excede_tamano
    assert len(peticiones) == 4 and esperas == [1.0, 2.0, 4.0]


def test_error_de_red_definitivo_sube_fuente_no_disponible(esperas):
    with pytest.raises(ErrorDescarga) as e:
        descargar(_cliente([httpx.ConnectError("sin conexion")]), URL, max_bytes=100)
    assert e.value.status is None and esperas == [1.0, 2.0, 4.0]


def test_un_404_no_se_reintenta(esperas):
    peticiones = []
    with pytest.raises(ErrorDescarga) as e:
        descargar(_cliente([(404, b"no")], peticiones), URL, max_bytes=100)
    assert e.value.status == 404 and len(peticiones) == 1 and esperas == []


def test_corta_un_cuerpo_demasiado_grande_sin_reintentar(esperas):
    peticiones = []
    with pytest.raises(ErrorDescarga) as e:
        descargar(_cliente([(200, b"x" * 5000)], peticiones), URL, max_bytes=1000)
    assert e.value.excede_tamano and len(peticiones) == 1 and esperas == []


def test_sin_exigir_exito_devuelve_el_error_http(esperas):
    resp = descargar(_cliente([(403, b"desafio")]), URL, max_bytes=100, exigir_exito=False)
    assert resp.status == 403 and resp.contenido == b"desafio"


def test_sin_exigir_exito_igual_falla_si_no_hubo_respuesta():
    with pytest.raises(ErrorDescarga):
        descargar(_cliente([httpx.ConnectError("x")]), URL, max_bytes=100, exigir_exito=False)


def test_el_mensaje_de_error_no_lleva_la_clave(monkeypatch):
    url = "https://ejemplo.test/api?key=ABC123&q=Lima"
    with pytest.raises(ErrorDescarga) as e:
        descargar(_cliente([httpx.ConnectError(f"fallo GET {url}")]), url, max_bytes=100)
    assert "ABC123" not in str(e.value)
