"""Pruebas de las correcciones pedidas en la auditoría de la Fase 0."""
from __future__ import annotations

import sys
from pathlib import Path

DIR_FASE0 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR_FASE0))

from conectores.base import nombre_archivo_seguro  # noqa: E402
from models import ResultadoFuente  # noqa: E402
from validate_sources import criterio_salida  # noqa: E402


def test_nombre_archivo_seguro_quita_rutas():
    assert nombre_archivo_seguro("https://x/y/DISTRITOS%20LIMITES.zip") == "DISTRITOS_LIMITES.zip"
    assert nombre_archivo_seguro("https://x/a%2F..%2F..%2Fmalo.zip") == "malo.zip"
    assert nombre_archivo_seguro("https://x/a%5C..%5Cmalo.zip") == "malo.zip"
    assert nombre_archivo_seguro("https://x/..") == "descarga.bin"
    assert nombre_archivo_seguro("https://x/C%3Amalo.zip") == "C_malo.zip"
    assert nombre_archivo_seguro("https://x/x.zip:flujo") == "x.zip_flujo"


def _r(id_, veredicto, motivo="ok"):
    return ResultadoFuente(id=id_, nombre=id_, url_principal="", veredicto=veredicto, motivo=motivo)


def _todas(**cambios):
    base = {k: _r(k, "APTA") for k in ("S1", "S4b", "S7")}
    base.update({k: _r(k, "APTA CON FALLBACK") for k in ("S2", "S6", "S8")})
    base.update(cambios)
    return base


def test_criterio_cumple_con_todo_en_orden():
    assert criterio_salida(_todas())["cumple"] is True


def test_criterio_falla_si_requerida_no_es_apta():
    assert criterio_salida(_todas(S4b=_r("S4b", "MANUAL")))["cumple"] is False
    assert criterio_salida(_todas(S1=_r("S1", "APTA CON FALLBACK")))["cumple"] is False


def test_error_del_validador_no_cuenta_como_decision():
    malo = _r("S6", "DESCARTADA", "Error no controlado del validador (revisar el código): X")
    assert criterio_salida(_todas(S6=malo))["cumple"] is False


def test_s4b_con_fallback_cumple():
    assert criterio_salida(_todas(S4b=_r("S4b", "APTA CON FALLBACK")))["cumple"] is True
