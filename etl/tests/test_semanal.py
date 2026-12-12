"""Pruebas de S4b (FONDES semanal) y de `etl.salud`. No salen a la red ni leen un PDF real."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from etl import run, salud
from etl.common.contexto import Contexto
from etl.common.errores import ErrorD1
from etl.common.logs import reiniciar_cache
from etl.load.d1 import D1Local, aplicar_esquema
from etl.registro import actualizar_salud
from etl.sources import s4b_fondes

RAIZ = Path(__file__).resolve().parents[2]
FRAGMENTO = json.loads((RAIZ / "fase0" / "tests" / "fixtures" / "fondes_tablas_fragmento.json").read_text(encoding="utf-8"))
AHORA = datetime(2026, 12, 11, 15, 53, tzinfo=timezone.utc)
ENLACE = "https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/FONDES_relacion_distritos_nov26.zip"
HTML = f'<html><a href="{ENLACE}">FONDES</a></html>'
TABLA = "fact_escenarios_riesgo"


@pytest.fixture(autouse=True)
def _limpiar():
    reiniciar_cache()
    yield
    reiniciar_cache()


def _zip(pdfs: tuple[str, ...] = ("relacion.pdf",)) -> bytes:
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w") as z:
        for nombre in pdfs:
            z.writestr(nombre, b"%PDF-falso")
    return memoria.getvalue()


def _cliente(html: str = HTML, zip_bytes: bytes | None = None, estado_zip: int = 200) -> httpx.Client:
    zip_bytes = _zip() if zip_bytes is None else zip_bytes

    def manejar(req: httpx.Request) -> httpx.Response:
        if str(req.url) == s4b_fondes.BIBLIOTECA:
            return httpx.Response(200, text=html)
        if str(req.url) == ENLACE:
            return httpx.Response(estado_zip, content=zip_bytes)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


@pytest.fixture
def pdf_del_fragmento(monkeypatch):
    """`leer_pdf` devuelve el fragmento real guardado en la Fase 0 (sin abrir un PDF)."""
    texto = {"valor": FRAGMENTO["texto_pagina1"]}
    tablas = [filas for _, filas in sorted(FRAGMENTO["paginas"].items(), key=lambda p: int(p[0]))]
    monkeypatch.setattr(s4b_fondes, "leer_pdf", lambda datos: (texto["valor"], tablas))
    monkeypatch.setattr(s4b_fondes, "MIN_DISTRITOS", 10)  # el fragmento tiene muy pocos distritos
    return texto


def _ctx(cliente: httpx.Client) -> Contexto:
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    return Contexto(cliente=cliente, d1=d1, ahora_utc=AHORA)


def _paso(ctx: Contexto) -> int:
    return run.ejecutar_grupo("semanal", ctx, [("S4b", s4b_fondes.extraer)])


def _corrida(d1) -> dict:
    return d1.consultar("SELECT * FROM etl_runs WHERE fuente = 'S4b' ORDER BY rowid DESC").filas[0]


# ---------------------------------------------------------------- S4b
def test_s4b_esta_en_el_grupo_semanal():
    assert ("S4b", s4b_fondes.extraer) in run.GRUPOS["semanal"]
    assert [f for f, _ in run.GRUPOS["semanal"]][0] == "S11"


def test_la_clave_de_la_tabla_es_ubigeo_y_documento_sustento():
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    columnas = {c["name"]: c["pk"] for c in d1.consultar(f"PRAGMA table_info({TABLA})").filas}
    assert {c for c, pk in columnas.items() if pk} == {"ubigeo", "documento_sustento"}
    assert "fecha_corte" in columnas and "ubigeo_original" not in columnas


def test_extraer_entrega_filas_con_clave_unica_y_ubigeo_de_6_digitos(pdf_del_fragmento):
    lotes = s4b_fondes.extraer(_ctx(_cliente()))
    assert len(lotes) == 1
    lote = lotes[0]
    assert lote.tabla == TABLA and lote.clave == ["ubigeo", "documento_sustento"]
    assert lote.filas
    claves = [(f["ubigeo"], f["documento_sustento"]) for f in lote.filas]
    assert len(claves) == len(set(claves))
    assert all(len(f["ubigeo"]) == 6 and f["ubigeo"].isdigit() for f in lote.filas)
    assert {f["fecha_corte"] for f in lote.filas} == {"2026-11-05"}
    assert lote.fecha_dato_utc == datetime(2026, 11, 5, tzinfo=timezone.utc)
    assert all("ubigeo_original" not in f for f in lote.filas)
    assert any(f["reparada"] == 1 for f in lote.filas)  # el fragmento trae filas reparadas
    codigos = [f["codigo"] for f in lote.filas]
    assert all(len(c) == 40 for c in codigos)  # no hay código de intervención: SHA-1 de los campos
    assert len(codigos) == len(set(codigos))


def test_filas_sin_ubigeo_no_se_escriben_y_se_cuentan_en_el_aviso(monkeypatch, pdf_del_fragmento):
    tablas = [filas for _, filas in sorted(FRAGMENTO["paginas"].items(), key=lambda p: int(p[0]))]
    mala = ["900", "PIURA", "PIURA", "DISTRITO X", "AB12", "Alto", "Oficio N° 1-2026-ANA-J"]
    repetida = next(f for f in tablas[0] if s4b_fondes.normalizar_fila(f))
    monkeypatch.setattr(s4b_fondes, "leer_pdf", lambda datos: (FRAGMENTO["texto_pagina1"], [*tablas, [mala, mala, repetida]]))
    lote = s4b_fondes.extraer(_ctx(_cliente()))[0]
    assert lote.aviso and "2 filas sin ubigeo" in lote.aviso and "1 fila repetida" in lote.aviso
    assert all(f["ubigeo"] for f in lote.filas) and "AB12" not in json.dumps(lote.filas)


def test_corrida_escribe_y_repetirla_escribe_cero_filas(pdf_del_fragmento):
    ctx = _ctx(_cliente())
    assert _paso(ctx) == 0
    primera = _corrida(ctx.d1)
    assert primera["estado"] == "ok" and primera["filas_escritas"] > 0
    n = ctx.d1.consultar(f"SELECT COUNT(*) AS n FROM {TABLA}").filas[0]["n"]
    assert n == primera["filas_escritas"]
    assert _paso(ctx) == 0
    assert _corrida(ctx.d1)["filas_escritas"] == 0
    assert ctx.d1.consultar("SELECT fecha_ultimo_dato_utc FROM source_health WHERE fuente = 'S4b'").filas[0] == {
        "fecha_ultimo_dato_utc": "2026-11-05T00:00:00Z"}


def test_una_nueva_fecha_de_corte_borra_las_filas_de_la_anterior(pdf_del_fragmento):
    ctx = _ctx(_cliente())
    ctx.d1.consultar(f"INSERT INTO {TABLA} (codigo, ubigeo, documento_sustento, nivel, fecha_corte) "
                     "VALUES ('x', '999999', 'Oficio viejo', 'Alto', '2026-10-01')")
    assert _paso(ctx) == 0
    cortes = {f["fecha_corte"] for f in ctx.d1.consultar(f"SELECT fecha_corte FROM {TABLA}").filas}
    assert cortes == {"2026-11-05"}


@pytest.mark.parametrize("caso", ["sin_enlace", "zip_sin_pdf", "pdf_sin_filas", "sin_fecha"])
def test_si_la_fuente_cambia_no_se_escribe_ni_se_borra_nada(caso, monkeypatch, pdf_del_fragmento):
    ctx = _ctx(_cliente())
    assert _paso(ctx) == 0
    antes = ctx.d1.consultar(f"SELECT * FROM {TABLA} ORDER BY ubigeo, documento_sustento").filas
    if caso == "sin_enlace":
        ctx.cliente = _cliente(html="<html>nada</html>")
    elif caso == "zip_sin_pdf":
        ctx.cliente = _cliente(zip_bytes=_zip(("a.txt",)))
    elif caso == "pdf_sin_filas":
        monkeypatch.setattr(s4b_fondes, "leer_pdf", lambda datos: (FRAGMENTO["texto_pagina1"], [[["x", "y"]]]))
    else:
        pdf_del_fragmento["valor"] = "Relación sin fecha de actualización"
    assert _paso(ctx) == 0
    assert _corrida(ctx.d1)["estado"] == "sin_datos" and _corrida(ctx.d1)["error"]
    assert ctx.d1.consultar(f"SELECT * FROM {TABLA} ORDER BY ubigeo, documento_sustento").filas == antes


def test_error_http_del_zip_deja_la_fuente_en_fallo_sin_tocar_datos(pdf_del_fragmento):
    ctx = _ctx(_cliente(estado_zip=500))
    assert _paso(ctx) == 0
    assert _corrida(ctx.d1)["estado"] == "fallo_fuente"
    assert ctx.d1.consultar(f"SELECT COUNT(*) AS n FROM {TABLA}").filas[0]["n"] == 0


# ---------------------------------------------------------------- salud
def _d1_con_salud() -> D1Local:
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    actualizar_salud(d1, "S7", True, AHORA, datetime(2026, 12, 1, tzinfo=timezone.utc))
    actualizar_salud(d1, "S16", False, AHORA, datetime(2026, 11, 1, tzinfo=timezone.utc), "fallo_fuente")
    actualizar_salud(d1, "S15", True, AHORA, datetime(2026, 12, 10, tzinfo=timezone.utc))
    return d1


def test_salud_json_tiene_exactamente_las_claves_y_va_ordenado_por_fuente():
    filas = salud.construir(_d1_con_salud())
    assert [f["fuente"] for f in filas] == ["S15", "S16", "S7"]
    for f in filas:
        assert set(f) == {"fuente", "estado", "ultimo_exito_utc", "ultima_corrida_utc", "desactualizada"}
        assert "error" not in f
        assert isinstance(f["desactualizada"], bool)
    s16 = filas[1]
    assert s16["estado"] == "fallo_fuente" and s16["ultimo_exito_utc"] is None and s16["desactualizada"] is True
    assert s16["ultima_corrida_utc"] == "2026-12-11T15:53:00Z"
    assert filas[0]["ultimo_exito_utc"] == "2026-12-11T15:53:00Z"


def test_main_escribe_json_estable_y_no_cambia_si_los_datos_no_cambian(tmp_path):
    destino = tmp_path / "estado" / "salud.json"
    d1 = _d1_con_salud()
    assert salud.main(["--salida", str(destino)], d1=d1) == 0
    primero = destino.read_text(encoding="utf-8")
    assert primero.endswith("\n") and json.loads(primero)[0]["fuente"] == "S15"
    assert primero == json.dumps(json.loads(primero), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    assert salud.main(["--salida", str(destino)], d1=d1) == 0
    assert destino.read_text(encoding="utf-8") == primero


class _D1Roto:
    def consultar(self, sql, params=None):
        raise ErrorD1("D1 no responde")


def test_si_d1_no_se_puede_leer_sale_con_error_y_no_pisa_el_archivo(tmp_path, capsys):
    destino = tmp_path / "salud.json"
    destino.write_text("[]\n", encoding="utf-8")
    assert salud.main(["--salida", str(destino)], d1=_D1Roto()) == 1
    assert destino.read_text(encoding="utf-8") == "[]\n"
    assert "D1" in capsys.readouterr().err


def test_si_source_health_esta_vacia_no_se_escribe(tmp_path, capsys):
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    destino = tmp_path / "salud.json"
    assert salud.main(["--salida", str(destino)], d1=d1) == 1
    assert not destino.exists() and "source_health" in capsys.readouterr().err


def test_salud_solo_lee_de_d1():
    d1 = _d1_con_salud()
    sentencias = []
    original = d1.consultar
    d1.consultar = lambda sql, params=None: (sentencias.append(sql), original(sql, params))[1]
    salud.construir(d1)
    assert sentencias and all(s.lstrip().upper().startswith("SELECT") for s in sentencias)


# ---------------------------------------------------------------- workflow
def test_workflow_semanal():
    texto = (RAIZ / ".github" / "workflows" / "etl-semanal.yml").read_text(encoding="utf-8")
    assert 'cron: "53 15 * * 1"' in texto and "contents: write" in texto
    assert "python -m etl.run --grupo semanal" in texto
    assert "python -m etl.salud --salida estado/salud.json" in texto
    assert "41898283+github-actions[bot]@users.noreply.github.com" in texto
    assert "git diff --cached --quiet" in texto and "set -x" not in texto
    assert "DATABASE_URL: ${{ secrets.DATABASE_URL }}" in texto
    # La base es PostgreSQL: los secretos de Cloudflare D1 ya no van en el workflow.
    for secreto in ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"):
        assert secreto not in texto


def test_workflow_semanal_guarda_la_salud_solo_si_se_escribio_y_hace_pull_antes_del_push():
    texto = (RAIZ / ".github" / "workflows" / "etl-semanal.yml").read_text(encoding="utf-8")
    pasos = texto.split("      - name: ")
    salud = next(p for p in pasos if p.startswith("Escribir la salud"))
    guardar = next(p for p in pasos if p.startswith("Guardar estado/salud.json"))
    assert "id: salud" in salud
    # Sin `!cancelled()` el paso se saltaría cuando falla una fuente; sin la salida del paso de salud, correría sin archivo.
    assert "if: ${{ !cancelled() && steps.salud.outcome == 'success' }}" in guardar
    assert guardar.index("git pull --rebase") < guardar.index("git push")


# ---------------------------------------------------------------- ronda de corrección 1
def _tablas_fragmento() -> list:
    return [filas for _, filas in sorted(FRAGMENTO["paginas"].items(), key=lambda p: int(p[0]))]


def test_el_minimo_de_distritos_es_el_de_la_fase0():
    from conectores.s4b_fondes import MIN_DISTRITOS
    assert s4b_fondes.MIN_DISTRITOS == MIN_DISTRITOS == 1800


def test_un_pdf_por_debajo_del_minimo_no_escribe_ni_borra_el_corte_anterior(monkeypatch, pdf_del_fragmento):
    ctx = _ctx(_cliente())
    assert _paso(ctx) == 0
    antes = ctx.d1.consultar(f"SELECT * FROM {TABLA} ORDER BY ubigeo, documento_sustento").filas
    monkeypatch.setattr(s4b_fondes, "MIN_DISTRITOS", 1800)  # el mínimo real; el fragmento trae muchos menos
    pdf_del_fragmento["valor"] = FRAGMENTO["texto_pagina1"].replace("05 de noviembre", "20 de diciembre")
    assert _paso(ctx) == 0
    corrida = _corrida(ctx.d1)
    assert corrida["estado"] == "sin_datos" and "mínimo es 1800" in corrida["error"]
    assert ctx.d1.consultar(f"SELECT * FROM {TABLA} ORDER BY ubigeo, documento_sustento").filas == antes


def _cliente_dos_enlaces(a: str, b: str) -> httpx.Client:
    html = "".join(f'<a href="{u}">x</a>' for u in (a, b))

    def manejar(req: httpx.Request) -> httpx.Response:
        if str(req.url) == s4b_fondes.BIBLIOTECA:
            return httpx.Response(200, text=html)
        return httpx.Response(200, content=_zip()) if str(req.url) in (a, b) else httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def test_con_varios_enlaces_gana_la_fecha_mayor_aunque_sea_la_primera_alfabeticamente(monkeypatch, pdf_del_fragmento):
    base = "https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/"
    nov, octu = base + "FONDES_nov26.zip", base + "FONDES_oct26.zip"
    assert sorted([nov, octu])[-1] == octu  # el último alfabético es el más viejo
    texto_oct = FRAGMENTO["texto_pagina1"].replace("05 de noviembre del 2026", "15 de octubre del 2026")
    llamadas = []

    def leer(datos):
        llamadas.append(1)
        return (texto_oct if len(llamadas) == 1 else FRAGMENTO["texto_pagina1"]), _tablas_fragmento()
    monkeypatch.setattr(s4b_fondes, "leer_pdf", leer)  # 1.º enlace en HTML = oct, 2.º = nov
    ctx = _ctx(_cliente_dos_enlaces(nov, octu))
    assert _paso(ctx) == 0
    assert len(llamadas) == 2
    assert {f["fecha_corte"] for f in ctx.d1.consultar(f"SELECT fecha_corte FROM {TABLA}").filas} == {"2026-11-05"}


def test_un_enlace_sin_fecha_se_ignora_si_hay_otro_con_fecha(monkeypatch, pdf_del_fragmento):
    base = "https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/"
    llamadas = []

    def leer(datos):
        llamadas.append(1)
        return ("sin fecha" if len(llamadas) == 1 else FRAGMENTO["texto_pagina1"]), _tablas_fragmento()
    monkeypatch.setattr(s4b_fondes, "leer_pdf", leer)
    lote = s4b_fondes.extraer(_ctx(_cliente_dos_enlaces(base + "a.zip", base + "b.zip")))[0]
    assert lote.filas and {f["fecha_corte"] for f in lote.filas} == {"2026-11-05"}


def test_dos_enlaces_con_la_misma_fecha_y_contenido_distinto_no_escriben(monkeypatch, pdf_del_fragmento):
    base = "https://sigrid.cenepred.gob.pe/sigridv3/storage/fondes/"
    tablas = _tablas_fragmento()
    llamadas = []

    def leer(datos):
        llamadas.append(1)
        return FRAGMENTO["texto_pagina1"], (tablas if len(llamadas) == 1 else tablas[:-1])
    monkeypatch.setattr(s4b_fondes, "leer_pdf", leer)
    lote = s4b_fondes.extraer(_ctx(_cliente_dos_enlaces(base + "a.zip", base + "b.zip")))[0]
    assert not lote.filas and "misma fecha" in lote.aviso


def test_el_umbral_de_s4b_es_el_de_los_datos_mensuales():
    from etl.registro import UMBRAL_DIAS
    assert UMBRAL_DIAS["S4b"] == 45 == UMBRAL_DIAS["S6"]
