"""Pruebas de las fuentes de El Niño: S6 (ICEN), S7 (NOAA), S16 (DHN) y S8 (ENFEN). No salen a la red."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from etl import run
from etl.common.contexto import Contexto
from etl.common.errores import FormatoCambiado, FuenteNoDisponible
from etl.common.logs import reiniciar_cache
from etl.fase0_puente import ESTADOS_ENFEN
from etl.load.d1 import D1Local, aplicar_esquema
from etl.registro import UMBRAL_DIAS, actualizar_salud
from etl.sources import s6_icen, s7_noaa, s8_enfen, s16_dhn

FIXTURES = Path(__file__).resolve().parents[2] / "fase0" / "tests" / "fixtures"
ICEN = (FIXTURES / "icen_fragmento.txt").read_text(encoding="utf-8")
RONI = (FIXTURES / "noaa_roni_fragmento.txt").read_text(encoding="utf-8")
RNINO34 = (FIXTURES / "noaa_rnino34_fragmento.txt").read_text(encoding="utf-8")
DHN = (FIXTURES / "dhn_kpis_fragmento.json").read_text(encoding="utf-8")
WP = (FIXTURES / "enfen_wp_posts_fragmento.json").read_text(encoding="utf-8")
# Las entradas del fixture no traen el estado en el texto (el fragmento no lo incluye): se le agrega
# la frase de la cabecera de un comunicado real para probar el camino de la API.
_POSTS = json.loads(WP)
for _p in _POSTS:
    _p["content"]["rendered"] = "<p>Alerta de El Niño costero</p>" + _p["content"]["rendered"]
WP_CON_ESTADO = json.dumps(_POSTS)
PDF_TEXTO = (FIXTURES / "enfen_comunicado_pagina1.txt").read_text(encoding="utf-8")
AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
ESTADOS_VALIDOS = {nombre for nombre, _ in ESTADOS_ENFEN}

URL_PDF = "https://www.senamhi.gob.pe/docs/comunicado-21-2026.pdf"
PAGINA_SENAMHI = f"""<html><body>
<h3>ENFEN - Comunicado Oficial</h3>
<a href="/docs/comunicado-20-2026.pdf">16 Noviembre - 2026</a>
<a href="{URL_PDF}">30 Noviembre - 2026</a>
</body></html>"""
DESAFIO = "<html><title>Just a moment...</title><body>Enable JavaScript and cookies to continue</body></html>"


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


@pytest.fixture(autouse=True)
def _pdf_simulado(monkeypatch):
    """El PDF real no existe en los fixtures: se simula el texto de su primera página."""
    monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: PDF_TEXTO)


def _cliente(icen=None, roni=None, rnino34=None, dhn=None, wp=None, senamhi=None, pdf=None, peticiones=None):
    """Cliente con descarga simulada; cada fuente es (status, cuerpo, cabeceras) o None para el fixture."""
    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(req)
        host, ruta = req.url.host, req.url.path
        if host == "met.igp.gob.pe":
            r = icen if icen is not None else (200, ICEN)
        elif host == "www.cpc.ncep.noaa.gov" and "RONI" in ruta:
            r = roni if roni is not None else (200, RONI)
        elif host == "www.cpc.ncep.noaa.gov":
            r = rnino34 if rnino34 is not None else (200, RNINO34)
        elif host == "www.naylamp.dhn.mil.pe":
            r = dhn if dhn is not None else (200, DHN)
        elif host == "enfen.imarpe.gob.pe":
            r = wp if wp is not None else (200, WP_CON_ESTADO)
        elif host == "www.senamhi.gob.pe" and ruta.endswith(".pdf"):
            r = pdf if pdf is not None else (200, "%PDF-1.4 simulado")
        elif host == "www.senamhi.gob.pe":
            r = senamhi if senamhi is not None else (200, PAGINA_SENAMHI)
        else:
            return httpx.Response(404)
        status, cuerpo, *resto = r
        return httpx.Response(status, content=cuerpo, headers=resto[0] if resto else None)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def _ctx(cliente, ahora=AHORA):
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    return Contexto(cliente=cliente, d1=d1, ahora_utc=ahora)


def _corridas(d1):
    return {f["fuente"]: f for f in d1.consultar("SELECT * FROM etl_runs").filas}


def _cuenta(d1, tabla):
    return d1.consultar(f"SELECT COUNT(*) AS n FROM {tabla}").filas[0]["n"]


# ---------------------------------------------------------------- S6 · ICEN
def test_icen_filas_claves_unicas_periodo_de_dos_digitos():
    (lote,) = s6_icen.extraer(_ctx(_cliente()))
    assert lote.tabla == "fact_clima_enso" and lote.clave == ["indice", "anio", "periodo"]
    claves = [(f["indice"], f["anio"], f["periodo"]) for f in lote.filas]
    assert len(set(claves)) == len(claves) == 24
    assert {f["indice"] for f in lote.filas} == {"ICEN"} and {f["fuente"] for f in lote.filas} == {"S6"}
    assert all(len(f["periodo"]) == 2 and int(f["periodo"]) == f["mes"] for f in lote.filas)
    assert all(isinstance(f["valor"], float) for f in lote.filas)
    assert lote.filas[0] == {"indice": "ICEN", "anio": 1950, "periodo": "01", "mes": 1, "valor": -0.75, "fuente": "S6"}
    assert lote.fecha_dato_utc == datetime(2026, 9, 1, tzinfo=timezone.utc)


def test_icen_pide_la_url_http_de_la_fase0():
    peticiones = []
    s6_icen.extraer(_ctx(_cliente(peticiones=peticiones)))
    assert [str(p.url) for p in peticiones] == ["http://met.igp.gob.pe/datos/ICEN.txt"]


@pytest.mark.parametrize("cuerpo", ["", "% yy mm OTRA\n1950 1 -0.75\n", "<html>cambió</html>", "% yy mm ICEN\nabc def ghi\n"])
def test_icen_cuerpo_vacio_o_columnas_cambiadas_da_cero_filas(cuerpo):
    ctx = _ctx(_cliente(icen=(200, cuerpo)))
    (lote,) = s6_icen.extraer(ctx)
    assert lote.filas == [] and lote.aviso
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S6", s6_icen.extraer)]) == 0
    assert _corridas(ctx.d1)["S6"]["estado"] == "sin_datos"
    assert _cuenta(ctx.d1, "fact_clima_enso") == 0


def test_icen_error_http_es_fallo_de_la_fuente():
    ctx = _ctx(_cliente(icen=(503, "x")))
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S6", s6_icen.extraer)]) == 0
    assert _corridas(ctx.d1)["S6"]["estado"] == "fallo_fuente"


# ---------------------------------------------------------------- S7 · NOAA
def test_noaa_roni_periodo_de_tres_letras_y_mes_central():
    lotes = s7_noaa.extraer(_ctx(_cliente()))
    roni = next(l for l in lotes if l.filas and l.filas[0]["indice"] == "RONI")
    claves = [(f["indice"], f["anio"], f["periodo"]) for f in roni.filas]
    assert len(set(claves)) == len(claves) > 0
    assert all(len(f["periodo"]) == 3 and f["periodo"].isalpha() for f in roni.filas)
    assert roni.filas[0] == {"indice": "RONI", "anio": 1950, "periodo": "DJF", "mes": 1, "valor": -1.19, "fuente": "S7"}
    assert all(isinstance(f["valor"], float) for f in roni.filas)


def test_noaa_rnino34_periodo_de_dos_digitos():
    lotes = s7_noaa.extraer(_ctx(_cliente()))
    n34 = next(l for l in lotes if l.filas and l.filas[0]["indice"] == "RNINO34")
    claves = [(f["indice"], f["anio"], f["periodo"]) for f in n34.filas]
    assert len(set(claves)) == len(claves) > 0
    assert all(len(f["periodo"]) == 2 and int(f["periodo"]) == f["mes"] for f in n34.filas)
    assert n34.filas[0] == {"indice": "RNINO34", "anio": 1949, "periodo": "12", "mes": 12, "valor": -1.03, "fuente": "S7"}
    assert all(l.tabla == "fact_clima_enso" and l.clave == ["indice", "anio", "periodo"] for l in lotes)


def test_noaa_fecha_dato_es_la_mas_reciente_de_los_dos():
    lotes = s7_noaa.extraer(_ctx(_cliente()))
    assert max(l.fecha_dato_utc for l in lotes if l.fecha_dato_utc) >= datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("cuerpo", ["", "A B C\n1 2 3\n", "<html>cambió</html>"])
def test_noaa_cuerpo_vacio_o_columnas_cambiadas_da_cero_filas(cuerpo):
    ctx = _ctx(_cliente(roni=(200, cuerpo), rnino34=(200, cuerpo)))
    lotes = s7_noaa.extraer(ctx)
    assert all(l.filas == [] for l in lotes) and any(l.aviso for l in lotes)
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S7", s7_noaa.extraer)]) == 0
    assert _corridas(ctx.d1)["S7"]["estado"] == "sin_datos"
    assert _cuenta(ctx.d1, "fact_clima_enso") == 0


def test_noaa_un_archivo_roto_no_borra_ni_bloquea_al_otro():
    ctx = _ctx(_cliente(roni=(200, "")))
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S7", s7_noaa.extraer)]) == 0
    assert _corridas(ctx.d1)["S7"]["estado"] == "ok"
    assert {f["indice"] for f in ctx.d1.consultar("SELECT indice FROM fact_clima_enso").filas} == {"RNINO34"}


# ---------------------------------------------------------------- S16 · DHN
def test_dhn_filas_por_region_y_fecha():
    (lote,) = s16_dhn.extraer(_ctx(_cliente()))
    assert lote.tabla == "fact_tsm_dhn" and lote.clave == ["region", "fecha"]
    claves = [(f["region"], f["fecha"]) for f in lote.filas]
    assert len(set(claves)) == len(claves) == 10
    assert {f["region"] for f in lote.filas} == {"nino12", "nino34"}
    assert all(isinstance(f["tsm"], float) and isinstance(f["anomalia"], float) for f in lote.filas)
    primera = next(f for f in lote.filas if f["region"] == "nino12" and f["fecha"] == "2026-09-27")
    assert (primera["tsm"], primera["anomalia"]) == (25.994, 5.5788)
    assert lote.fecha_dato_utc == datetime(2026, 10, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("cuerpo", ["", "{}", "[]", '{"regiones": {"nino12": {"tsm": []}}}', "<html>x</html>"])
def test_dhn_cuerpo_vacio_o_columnas_cambiadas_da_cero_filas(cuerpo):
    ctx = _ctx(_cliente(dhn=(200, cuerpo)))
    (lote,) = s16_dhn.extraer(ctx)
    assert lote.filas == [] and lote.aviso
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S16", s16_dhn.extraer)]) == 0
    assert _corridas(ctx.d1)["S16"]["estado"] == "sin_datos"
    assert _cuenta(ctx.d1, "fact_tsm_dhn") == 0


# ---------------------------------------------------------------- S8 · ENFEN
def test_enfen_api_da_filas_con_estado_valido():
    (lote,) = s8_enfen.extraer(_ctx(_cliente(senamhi=(500, "x"))))
    assert lote.tabla == "fact_estado_enfen" and lote.clave == ["anio", "numero"]
    claves = [(f["anio"], f["numero"]) for f in lote.filas]
    assert len(set(claves)) == len(claves) > 0
    assert {f["fuente"] for f in lote.filas} == {"enfen_api"}
    assert all(f["estado"] in ESTADOS_VALIDOS for f in lote.filas)
    assert all(f["frase_literal"] and f["url"].startswith("https://enfen.imarpe.gob.pe/") for f in lote.filas)
    assert (2026, 20) in claves
    assert lote.fecha_dato_utc == datetime(2026, 11, 13, tzinfo=timezone.utc)
    assert "No se pudo revisar el último comunicado en SENAMHI" in lote.aviso  # SENAMHI caído no borra la API


@pytest.mark.parametrize("respuesta", [
    (403, DESAFIO, {"server": "cloudflare"}),   # desafío de Cloudflare
    (403, "prohibido", {}),                     # 403 sin desafío
])
def test_enfen_respaldo_senamhi_cuando_la_api_responde_403(respuesta):
    peticiones = []
    (lote,) = s8_enfen.extraer(_ctx(_cliente(wp=respuesta, peticiones=peticiones)))
    assert len(lote.filas) == 1
    fila = lote.filas[0]
    assert (fila["anio"], fila["numero"], fila["fecha"]) == (2026, 21, "2026-11-30")
    assert fila["estado"] == "Alerta de El Niño costero" and fila["estado"] in ESTADOS_VALIDOS
    assert fila["fuente"] == "senamhi_pdf" and fila["url"] == URL_PDF
    assert "Alerta de El Niño Costero" in fila["frase_literal"]
    assert lote.fecha_dato_utc == datetime(2026, 11, 30, tzinfo=timezone.utc)
    assert [p.url.host for p in peticiones] == ["enfen.imarpe.gob.pe", "www.senamhi.gob.pe", "www.senamhi.gob.pe"]
    assert peticiones[-1].url.path == "/docs/comunicado-21-2026.pdf"  # el comunicado de fecha más reciente


def test_enfen_no_intenta_pasar_el_desafio():
    peticiones = []
    s8_enfen.extraer(_ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}), peticiones=peticiones)))
    assert sum(p.url.host == "enfen.imarpe.gob.pe" for p in peticiones) == 1


def test_enfen_si_fallan_los_dos_caminos_es_fallo_de_la_fuente():
    ctx = _ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}), senamhi=(500, "x")))
    with pytest.raises(FuenteNoDisponible):
        s8_enfen.extraer(ctx)
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "fallo_fuente"
    assert _cuenta(ctx.d1, "fact_estado_enfen") == 0


@pytest.mark.parametrize("cuerpo", ["", "[]", '{"error": "x"}', '[{"title": {"rendered": "Otra entrada"}}]'])
def test_enfen_cuerpo_vacio_o_cambiado_y_senamhi_caido_da_cero_filas(cuerpo):
    ctx = _ctx(_cliente(wp=(200, cuerpo), senamhi=(500, "x")))
    (lote,) = s8_enfen.extraer(ctx)
    assert lote.filas == [] and lote.aviso
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "sin_datos"
    assert _cuenta(ctx.d1, "fact_estado_enfen") == 0


def test_enfen_api_sin_estado_usa_senamhi():
    """El fixture original no trae estado: se pasa al PDF de SENAMHI y la fila sale de allí."""
    peticiones = []
    ctx = _ctx(_cliente(wp=(200, WP), peticiones=peticiones))
    (lote,) = s8_enfen.extraer(ctx)
    assert [(f["anio"], f["numero"], f["fuente"]) for f in lote.filas] == [(2026, 21, "senamhi_pdf")]
    assert "no traía un estado válido" in lote.aviso
    assert "www.senamhi.gob.pe" in {p.url.host for p in peticiones}
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "ok" and _cuenta(ctx.d1, "fact_estado_enfen") == 1


def test_enfen_api_con_estado_se_completa_con_el_ultimo_pdf_de_senamhi():
    """Caso de diciembre de 2026: la API llega hasta el N°20 y el N°21 solo está en el PDF de SENAMHI."""
    peticiones = []
    ctx = _ctx(_cliente(peticiones=peticiones))
    (lote,) = s8_enfen.extraer(ctx)
    claves = [(f["anio"], f["numero"], f["fuente"]) for f in lote.filas]
    assert (2026, 21, "senamhi_pdf") in claves and (2026, 20, "enfen_api") in claves
    assert len({(a, n) for a, n, _ in claves}) == len(claves)
    assert lote.fecha_dato_utc == datetime(2026, 11, 30, tzinfo=timezone.utc)
    assert "N°21-2026 salió del PDF de SENAMHI" in lote.aviso
    assert {p.url.host for p in peticiones} == {"enfen.imarpe.gob.pe", "www.senamhi.gob.pe"}
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "ok"
    ultimo = ctx.d1.consultar("SELECT numero, estado FROM fact_estado_enfen ORDER BY anio DESC, numero DESC LIMIT 1").filas[0]
    assert (ultimo["numero"], ultimo["estado"]) == (21, "Alerta de El Niño costero")


def test_enfen_si_el_pdf_repite_un_comunicado_de_la_api_gana_la_api(monkeypatch):
    monkeypatch.setattr(s8_enfen, "_texto_pdf",
                        lambda contenido: "COMUNICADO OFICIAL ENFEN N°20-2026\n13 noviembre 2026\nAlerta de El Niño Costero")
    (lote,) = s8_enfen.extraer(_ctx(_cliente()))
    assert {f["fuente"] for f in lote.filas} == {"enfen_api"}
    assert [(f["anio"], f["numero"]) for f in lote.filas].count((2026, 20)) == 1
    assert lote.aviso is None or "salió del PDF" not in lote.aviso


def test_enfen_api_con_estado_y_pdf_sin_estado_conserva_la_api(monkeypatch):
    monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: "COMUNICADO OFICIAL ENFEN N°21-2026\n30 noviembre 2026\nsin estado")
    (lote,) = s8_enfen.extraer(_ctx(_cliente()))
    assert lote.filas and {f["fuente"] for f in lote.filas} == {"enfen_api"}
    assert "El PDF de SENAMHI no trae un estado reconocible" in lote.aviso


@pytest.mark.parametrize("texto", [
    "COMUNICADO OFICIAL ENFEN N°21-2026\n31 noviembre 2026\nAlerta de El Niño Costero",  # fecha imposible
    None,                                                                               # error inesperado
])
def test_enfen_un_error_raro_en_senamhi_no_tumba_la_api(monkeypatch, texto):
    if texto is None:
        def falla(*_):
            raise KeyError("cabecera")
        monkeypatch.setattr(s8_enfen, "extraer_cabecera_comunicado", falla)
    else:
        monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: texto)
    ctx = _ctx(_cliente())
    (lote,) = s8_enfen.extraer(ctx)
    assert lote.filas and {f["fuente"] for f in lote.filas} == {"enfen_api"}
    assert "No se pudo revisar el último comunicado en SENAMHI" in lote.aviso
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "ok"


def test_enfen_solo_senamhi_con_fecha_imposible_es_formato_cambiado(monkeypatch):
    """Desde la PC la API da 403: una errata de fecha en el PDF queda como formato cambiado, no como error."""
    monkeypatch.setattr(s8_enfen, "_texto_pdf",
                        lambda contenido: "COMUNICADO OFICIAL ENFEN N°21-2026\n31 noviembre 2026\nAlerta de El Niño Costero")
    with pytest.raises(FormatoCambiado, match="fecha imposible"):
        s8_enfen.extraer(_ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}))))


def test_enfen_solo_senamhi_sin_enlaces_con_fecha_es_formato_cambiado():
    """API en 403 y la página de SENAMHI sin enlaces fechados: formato cambiado y nada escrito."""
    pagina = "<html><body><h3>ENFEN - Comunicado Oficial</h3><a href='/docs/x.pdf'>Comunicado</a></body></html>"
    ctx = _ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}), senamhi=(200, pagina)))
    with pytest.raises(FormatoCambiado, match="no trae enlaces"):
        s8_enfen.extraer(ctx)
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "fallo_fuente"
    assert _cuenta(ctx.d1, "fact_estado_enfen") == 0


def test_enfen_solo_senamhi_con_el_pdf_caido_es_fallo_de_la_fuente():
    """API en 403, la página de SENAMHI responde y el PDF da 503: fallo de la fuente, sin filas."""
    ctx = _ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}), pdf=(503, "x")))
    with pytest.raises(FuenteNoDisponible, match="PDF de SENAMHI falló"):
        s8_enfen.extraer(ctx)
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "fallo_fuente"
    assert _cuenta(ctx.d1, "fact_estado_enfen") == 0


def test_enfen_api_con_estado_y_pdf_ilegible_conserva_la_api(monkeypatch):
    def ilegible(contenido):
        raise ValueError("PDF roto")
    monkeypatch.setattr(s8_enfen, "_texto_pdf", ilegible)
    (lote,) = s8_enfen.extraer(_ctx(_cliente()))
    assert lote.filas and {f["fuente"] for f in lote.filas} == {"enfen_api"}
    assert "No se pudo revisar el último comunicado en SENAMHI" in lote.aviso


def test_enfen_ninguno_da_estado_valido_es_sin_datos_y_nunca_inventa(monkeypatch):
    monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: "COMUNICADO OFICIAL ENFEN N°21-2026\n30 noviembre 2026\nsin estado")
    ctx = _ctx(_cliente(wp=(200, WP)))
    (lote,) = s8_enfen.extraer(ctx)
    assert lote.filas == [] and lote.aviso
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert _corridas(ctx.d1)["S8"]["estado"] == "sin_datos" and _cuenta(ctx.d1, "fact_estado_enfen") == 0


def test_enfen_solo_se_descarta_el_comunicado_sin_estado():
    posts = json.loads(WP_CON_ESTADO)
    posts[0]["content"]["rendered"] = "<p>Texto sin ningún estado reconocible.</p>"
    (lote,) = s8_enfen.extraer(_ctx(_cliente(wp=(200, json.dumps(posts)), senamhi=(500, "x"))))
    assert [(f["anio"], f["numero"]) for f in lote.filas] == [(2026, 19), (2026, 18)]
    assert all(f["estado"] in ESTADOS_VALIDOS for f in lote.filas)
    assert "1 comunicado(s) descartado(s)" in lote.aviso


def test_enfen_pdf_sin_estado_no_inventa_nada(monkeypatch):
    monkeypatch.setattr(s8_enfen, "_texto_pdf", lambda contenido: "COMUNICADO OFICIAL ENFEN N°21-2026\n30 noviembre 2026\nsin estado")
    (lote,) = s8_enfen.extraer(_ctx(_cliente(wp=(403, DESAFIO, {"server": "cloudflare"}))))
    assert lote.filas == [] and lote.aviso


# ---------------------------------------------------------------- grupos y salud
GRUPO_DIARIO = ["S6", "S7", "S15", "S16", "RETENCION"]


def test_grupos_registran_las_fuentes_de_el_nino():
    assert [f for f, _ in run.GRUPOS["diario"]] == GRUPO_DIARIO
    assert [f for f, _ in run.GRUPOS["senamhi_pc"]] == ["S13", "S8"]
    assert "cada12h" not in run.GRUPOS  # S8 ya no corre en GitHub: no llega a SENAMHI


@pytest.mark.parametrize("grupo", ["diario", "senamhi_pc"])
def test_repetir_la_corrida_escribe_cero(grupo, monkeypatch):
    # S15 (dengue) se prueba en test_dengue.py: este cliente simulado no tiene la sala diaria.
    # RETENCION no es una fuente (solo borra corridas viejas); se prueba en test_retencion.py.
    monkeypatch.setitem(run.GRUPOS, "diario", [p for p in run.GRUPOS["diario"] if p[0] not in ("S15", "RETENCION")])
    # S13 se prueba en test_clima.py: este cliente simulado no tiene los avisos de SENAMHI.
    monkeypatch.setitem(run.GRUPOS, "senamhi_pc", [p for p in run.GRUPOS["senamhi_pc"] if p[0] != "S13"])
    ctx = _ctx(_cliente())
    assert run.ejecutar_grupo(grupo, ctx) == 0
    primera = _corridas(ctx.d1)
    assert {v["estado"] for v in primera.values()} == {"ok"}
    assert all(v["filas_escritas"] > 0 for v in primera.values())
    ctx.d1.consultar("DELETE FROM etl_runs")
    assert run.ejecutar_grupo(grupo, ctx) == 0
    assert {k: v["filas_escritas"] for k, v in _corridas(ctx.d1).items()} == {k: 0 for k in primera}


def test_diario_escribe_en_las_tres_tablas():
    ctx = _ctx(_cliente())
    assert run.ejecutar_grupo("diario", ctx) == 0
    assert {f["indice"] for f in ctx.d1.consultar("SELECT DISTINCT indice FROM fact_clima_enso").filas} == {"ICEN", "RONI", "RNINO34"}
    assert _cuenta(ctx.d1, "fact_tsm_dhn") == 10


def test_umbral_de_s8_deja_margen_sobre_los_17_dias_entre_comunicados():
    assert UMBRAL_DIAS["S8"] == 35


def test_s6_no_queda_desactualizada_por_el_retraso_normal_del_icen():
    """El ICEN de septiembre (fecha 01/09) es normal hasta que debería salir el de octubre."""
    ctx = _ctx(_cliente())
    septiembre = datetime(2026, 9, 1, tzinfo=timezone.utc)
    sql = "SELECT desactualizada FROM source_health WHERE fuente = 'S6'"
    actualizar_salud(ctx.d1, "S6", True, datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc), septiembre)
    assert ctx.d1.consultar(sql).filas[0]["desactualizada"] == 0
    actualizar_salud(ctx.d1, "S6", True, datetime(2026, 12, 16, tzinfo=timezone.utc), septiembre)
    assert ctx.d1.consultar(sql).filas[0]["desactualizada"] == 1


def test_s8_no_queda_desactualizada_entre_comunicados():
    ctx = _ctx(_cliente(), datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc))
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=[("S8", s8_enfen.extraer)]) == 0
    assert ctx.d1.consultar("SELECT desactualizada FROM source_health WHERE fuente = 'S8'").filas[0]["desactualizada"] == 0
    actualizar_salud(ctx.d1, "S8", True, datetime(2027, 1, 20, tzinfo=timezone.utc), datetime(2026, 11, 13, tzinfo=timezone.utc))
    assert ctx.d1.consultar("SELECT desactualizada FROM source_health WHERE fuente = 'S8'").filas[0]["desactualizada"] == 1


# ---------------------------------------------------------------- S16 con formatos raros no queda en rojo
def _dhn_con(cambio) -> str:
    data = json.loads(DHN)
    cambio(data["regiones"])
    return json.dumps(data)


@pytest.mark.parametrize("cambio", [
    lambda r: r["nino12"].__setitem__("tsm", {"2026-12-01": 20.0}),         # serie que es un objeto
    lambda r: r["nino12"].__setitem__("tsm", "20.0"),                       # serie que es un texto
    lambda r: r["nino34"].__setitem__("atsm", 5),                           # serie que es un número
    lambda r: r["nino12"].__setitem__("tsm", [[1, 2], [3, 4]]),             # puntos que no son objetos
    lambda r: r["nino12"]["tsm"].append({"fecha": 20261201, "valor": 1}),   # fechas de tipos mezclados
    lambda r: r.__setitem__("nino34", ["no", "es", "objeto"]),
])
def test_dhn_con_formato_raro_no_pone_el_paso_en_rojo(cambio):
    ctx = _ctx(_cliente(dhn=(200, _dhn_con(cambio))))
    assert run.ejecutar_grupo("diario", ctx, pasos=[("S16", s16_dhn.extraer)]) == 0
    assert _corridas(ctx.d1)["S16"]["estado"] in ("ok", "sin_datos")