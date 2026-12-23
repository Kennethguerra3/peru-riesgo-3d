"""Cada extractor descarga por `etl.common.descarga`: reintenta un 503, falla como antes si no se recupera y corta cuerpos enormes.

Reutiliza los clientes simulados de las pruebas de cada fuente; ninguna sale a la red.
"""
from __future__ import annotations

import io
import zipfile

import httpx
import pytest

from etl import run
from etl.common.errores import FuenteNoDisponible
from etl.sources import pronostico, s1_usgs, s2_igp, s4b_fondes, s6_icen, s7_noaa, s8_enfen, s13_senamhi, s16_dhn
from etl.tests import test_clima, test_enso, test_fuentes_sismos, test_semanal


class _Transporte(httpx.BaseTransport):
    """Envuelve el transporte simulado: el primer pedido de cada URL (o todos) responde 503."""

    def __init__(self, interior, siempre: bool = False):
        self.interior, self.siempre, self.vistas = interior, siempre, set()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        clave = str(request.url)
        if self.siempre or clave not in self.vistas:
            self.vistas.add(clave)
            return httpx.Response(503, content=b"no disponible", request=request)
        return self.interior.handle_request(request)


def _intermitente(cliente: httpx.Client, siempre: bool = False) -> httpx.Client:
    return httpx.Client(transport=_Transporte(cliente._transport, siempre))


@pytest.fixture(autouse=True)
def _claves(monkeypatch):
    monkeypatch.setattr(pronostico, "secreto", lambda nombre: test_clima.CLAVE_FALSA)
    monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: test_enso.PDF_TEXTO)
    monkeypatch.setattr(s4b_fondes, "MIN_DISTRITOS", 10)


# (id, grupo, fuente, extractor, cliente simulado, constructor del contexto, módulo con el tope de bytes)
FUENTES = [
    ("S1", "sismos", s1_usgs.extraer, test_fuentes_sismos._cliente, test_fuentes_sismos._ctx, s1_usgs),
    ("S2", "sismos", s2_igp.extraer, test_fuentes_sismos._cliente, test_fuentes_sismos._ctx, s2_igp),
    ("S6", "diario", s6_icen.extraer, test_enso._cliente, test_enso._ctx, s6_icen),
    ("S7", "diario", s7_noaa.extraer, test_enso._cliente, test_enso._ctx, s7_noaa),
    ("S16", "diario", s16_dhn.extraer, test_enso._cliente, test_enso._ctx, s16_dhn),
    ("S8", "senamhi_pc", s8_enfen.extraer, test_enso._cliente, test_enso._ctx, s8_enfen),
    ("S13", "senamhi_pc", s13_senamhi.extraer, test_clima._cliente, test_clima._ctx, s13_senamhi),
    ("S12", "cada6h", pronostico.extraer_weatherapi, test_clima._cliente, test_clima._ctx, pronostico),
    ("S14", "cada6h", pronostico.extraer_openweather, test_clima._cliente, test_clima._ctx, pronostico),
    ("S4b", "semanal", s4b_fondes.extraer, test_semanal._cliente, test_semanal._ctx, s4b_fondes),
]
IDS = [f[0] for f in FUENTES]


def _resumen(lotes):
    return [(l.fuente, l.tabla, l.filas, l.aviso) for l in lotes]


@pytest.mark.parametrize("fuente,grupo,extractor,cliente,ctx,modulo", FUENTES, ids=IDS)
def test_reintenta_un_503_y_el_resultado_es_el_mismo(fuente, grupo, extractor, cliente, ctx, modulo, esperas):
    esperado = _resumen(extractor(ctx(cliente())))
    esperas.clear()
    obtenido = _resumen(extractor(ctx(_intermitente(cliente()))))
    assert obtenido == esperado
    assert 1.0 in esperas and max(esperas) == 1.0  # un solo reintento por URL (las demás esperas son pausas por host)


@pytest.mark.parametrize("fuente,grupo,extractor,cliente,ctx,modulo", FUENTES, ids=IDS)
def test_agota_reintentos_y_la_fuente_queda_en_fallo_fuente(fuente, grupo, extractor, cliente, ctx, modulo, esperas):
    contexto = ctx(_intermitente(cliente(), siempre=True))
    with pytest.raises(FuenteNoDisponible):
        extractor(contexto)
    assert 4.0 in esperas  # se llegó al último reintento
    assert run.ejecutar_grupo(grupo, contexto, pasos=[(fuente, extractor)]) == 0
    corrida = contexto.d1.consultar("SELECT estado FROM etl_runs WHERE fuente = ?", [fuente]).filas[-1]
    assert corrida["estado"] == "fallo_fuente"


@pytest.mark.parametrize("fuente,grupo,extractor,cliente,ctx,modulo", [f for f in FUENTES if f[0] not in ("S8", "S4b")],
                         ids=[f[0] for f in FUENTES if f[0] not in ("S8", "S4b")])
def test_corta_un_cuerpo_demasiado_grande(fuente, grupo, extractor, cliente, ctx, modulo, monkeypatch):
    for nombre in ("MAX_BYTES", "MAX_PAGINA_BYTES", "MAX_LISTA_BYTES", "MAX_WFS_BYTES"):
        if hasattr(modulo, nombre):
            monkeypatch.setattr(modulo, nombre, 10)
    contexto = ctx(cliente())
    with pytest.raises(FuenteNoDisponible, match="tamaño máximo"):
        extractor(contexto)


def test_s8_si_la_api_es_enorme_se_usa_el_respaldo_de_senamhi(monkeypatch):
    monkeypatch.setattr(s8_enfen, "MAX_JSON_BYTES", 10)
    (lote,) = s8_enfen.extraer(test_enso._ctx(test_enso._cliente()))
    assert lote.filas and {f["fuente"] for f in lote.filas} == {"senamhi_pdf"}
    assert "demasiado grande" in lote.aviso


def test_s8_si_la_pagina_y_la_api_son_enormes_la_fuente_falla(monkeypatch):
    monkeypatch.setattr(s8_enfen, "MAX_JSON_BYTES", 10)
    monkeypatch.setattr(s8_enfen, "MAX_PAGINA_BYTES", 10)
    with pytest.raises(FuenteNoDisponible):
        s8_enfen.extraer(test_enso._ctx(test_enso._cliente()))


def test_s4b_un_zip_enorme_da_lote_vacio_con_aviso(monkeypatch):
    monkeypatch.setattr(s4b_fondes, "MAX_ZIP_FONDES", 10)
    (lote,) = s4b_fondes.extraer(test_semanal._ctx(test_semanal._cliente()))
    assert lote.filas == [] and "tamaño máximo" in lote.aviso


def test_s4b_un_pdf_que_se_descomprime_enorme_da_lote_vacio_con_aviso(monkeypatch):
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("relacion.pdf", b"0" * 200_000)  # comprime a casi nada
    monkeypatch.setattr(s4b_fondes, "MAX_PDF_BYTES", 100_000)
    (lote,) = s4b_fondes.extraer(test_semanal._ctx(test_semanal._cliente(zip_bytes=memoria.getvalue())))
    assert lote.filas == [] and "descomprimirse" in lote.aviso

