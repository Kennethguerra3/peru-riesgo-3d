"""Pruebas de S8 (respaldo ENFEN), S15 (dengue CDC MINSA) y S16 (DHN FEN-SAT) con fragmentos REALES.

Fixtures: python fase0/validate_sources.py --solo S8,S15,S16 --guardar-fixtures, más
enfen_wp_posts_fragmento.json (API de ENFEN leída con curl el 2026-12-11) y
dengue_indicadores_diario.xlsx (Excel incrustado en la sala del 2026-12-10).
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

DIR_FASE0 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR_FASE0))

from conectores.s8_enfen import comunicados_enfen, es_desafio_cloudflare  # noqa: E402
from conectores.s15_dengue import (ESPERADOS, extraer_excels, fecha_corte, leer_xlsx, normalizar,  # noqa: E402
                                   resumir_excel, totales_departamento)
from conectores.s16_dhn_fensat import resumir_kpis, ultima_fecha  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


def _json(nombre: str):
    return json.loads((FIX / nombre).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- S8 respaldo ENFEN
def test_enfen_api_comunicados_reales():
    lista = comunicados_enfen(_json("enfen_wp_posts_fragmento.json"))
    assert [(e["numero"], e["anio"]) for e in lista] == [(20, 2026), (19, 2026), (18, 2026)]
    assert lista[0]["fecha"] == "2026-11-13"
    assert lista[0]["url"].startswith("https://enfen.imarpe.gob.pe/2026/11/13/")


def test_enfen_api_ignora_entradas_que_no_son_comunicados():
    posts = [{"title": {"rendered": "Nota de prensa"}, "content": {"rendered": "<p>Alerta de El Niño Costero</p>"}, "date": "2026-12-01T00:00:00"}]
    assert comunicados_enfen(posts) == []
    assert comunicados_enfen({"code": "rest_no_route"}) == []


def test_desafio_cloudflare():
    cuerpo = "<!DOCTYPE html><html><head><title>Just a moment...</title>"
    assert es_desafio_cloudflare(403, {"server": "cloudflare"}, cuerpo)
    assert not es_desafio_cloudflare(403, {"server": "Apache"}, cuerpo)
    assert not es_desafio_cloudflare(200, {"server": "cloudflare"}, cuerpo)


# ---------------------------------------------------------------- S15 dengue
def test_dengue_fecha_de_corte():
    html = '<p style="text-align: right;">*Acumulado al 10-12-2026&nbsp;&nbsp;Hora de corte: 08:00</p>'
    assert fecha_corte(html) == {"fecha": "2026-12-10", "hora": "08:00", "literal": "Acumulado al 10-12-2026\xa0\xa0Hora de corte: 08:00"}
    assert fecha_corte("<p>sin fecha</p>") is None


def test_dengue_extrae_excel_incrustado_real():
    xlsx = (FIX / "dengue_indicadores_diario.xlsx").read_bytes()
    b64 = base64.b64encode(xlsx).decode()
    html = ("<button onclick=\"fetch(&#39;data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,"
            f"{b64}&#39;).then(r => r.blob()).then(b => {{ const a = document.createElement(&#39;a&#39;); "
            "a.download = &#39;indicadores_dengue_diario.xlsx&#39;; a.click(); })\">Descargar</button>")
    assert extraer_excels(html) == {"indicadores_dengue_diario.xlsx": xlsx}


def test_dengue_lee_excel_real_y_cuadra_totales():
    filas = leer_xlsx((FIX / "dengue_indicadores_diario.xlsx").read_bytes())
    assert filas[0][:5] == ["N°", "Departamento", "Confirmados", "Probables", "Total de casos"]
    assert resumir_excel("indicadores_dengue_diario.xlsx", filas)["faltantes"] == []
    tot = totales_departamento(filas)
    # Fila literal del Excel: ['30', 'TOTAL', '104291', '50124', '154415', ..., '236', ...]
    assert tot["confirmados"] == {"suma": 104291.0, "fila_total": 104291.0, "coincide": True}
    assert tot["total de fallecidos"]["fila_total"] == 236.0 and tot["total de fallecidos"]["coincide"]


def test_dengue_detecta_descuadre_y_columnas_faltantes():
    filas = [["N°", "Departamento", "Confirmados"], ["1", "AMAZONAS", "10"], ["2", "TOTAL", "11"]]
    assert totales_departamento(filas)["confirmados"]["coincide"] is False
    assert "probables" in resumir_excel("indicadores_dengue_diario.xlsx", filas)["faltantes"]


def test_dengue_fragmento_real_tiene_las_columnas_esperadas():
    frag = _json("dengue_sala_fragmento.json")
    assert frag["corte"]["fecha"] == "2026-12-10"
    for nombre, cols in ESPERADOS.items():
        enc = [normalizar(c) for c in frag["tablas"][nombre][0]]
        assert all(c in enc for c in cols), nombre


# ---------------------------------------------------------------- S16 DHN FEN-SAT
def test_dhn_resumen_real():
    r = resumir_kpis(_json("dhn_kpis_fragmento.json"))
    assert r["faltantes"] == []
    assert set(r["regiones"]) == {"nino12", "nino34"}
    assert ultima_fecha(r) == "2026-10-01"  # el archivo de la DHN no se actualiza desde el 02/10/2026


def test_dhn_detecta_series_faltantes():
    r = resumir_kpis({"regiones": {"nino12": {"tsm": [{"fecha": "2026-12-01", "valor": 26.0}]}}})
    assert r["faltantes"] == ["nino12.atsm", "nino34"]
