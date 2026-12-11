"""Configuración común de las pruebas del ETL."""
from __future__ import annotations

import pytest

from etl.fase0_puente import pedir  # noqa: F401  (asegura fase0 en sys.path antes de importar http_util)


@pytest.fixture(autouse=True)
def esperas(monkeypatch):
    """Anula las esperas de `pedir` (reintentos y pausa por host) y devuelve la lista de esperas pedidas.

    `pedir` duerme con `time.sleep`; así la suite no tarda y una prueba puede comprobar la espera exponencial.
    """
    import http_util

    pedidas: list[float] = []
    monkeypatch.setattr(http_util.time, "sleep", lambda segundos: pedidas.append(segundos))
    return pedidas
