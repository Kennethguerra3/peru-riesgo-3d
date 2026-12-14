"""Pruebas de la emisión mensual (catálogo SINTÉTICO y conexión falsa; nunca se conecta a una base)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from etl.pronostico import comun, emitir, modelo
from etl.tests.test_pronostico_modelo import sintetico_completo

EMITIDO = datetime(2026, 12, 14, 15, 17, tzinfo=timezone.utc)


class CursorFalso:
    """Cursor simulado: guarda cada consulta y responde a los SELECT con lo que diga `respuestas`."""

    def __init__(self, respuestas: dict):
        self.respuestas = respuestas
        self.consultas: list[tuple[str, tuple]] = []
        self._ultima = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.consultas.append((sql, params))
        self._ultima = next((v for k, v in self.respuestas.items() if sql.startswith(k)), None)
        self.rowcount = 1

    def fetchone(self):
        return self._ultima

    def fetchall(self):
        return self._ultima or []


class ConexionFalsa:
    def __init__(self, respuestas: dict):
        self.cursor_falso = CursorFalso(respuestas)
        self.commits = 0
        self.rollbacks = 0
        self.cerrada = False

    def __enter__(self):
        return self

    def __exit__(self, tipo, *exc):
        if tipo is None:
            self.commits += 1
        else:
            self.rollbacks += 1
        return False

    def cursor(self):
        return self.cursor_falso

    def close(self):
        self.cerrada = True


@pytest.fixture(scope="module")
def emision():
    inicio, fin = emitir.ventana_por_omision(EMITIDO)
    return emitir.preparar(sintetico_completo(), EMITIDO, (inicio, fin), comun.cargar_asignacion())


@pytest.fixture
def valores_insertados(monkeypatch):
    insertados: list = []
    monkeypatch.setattr(emitir, "execute_values", lambda cur, sql, valores, page_size=100: insertados.append((sql, valores)))
    return insertados


def test_ventana_por_omision_es_el_mes_siguiente_de_lima():
    inicio, fin = emitir.ventana_por_omision(datetime(2026, 12, 14, tzinfo=timezone.utc))
    assert comun.texto_utc(inicio) == "2027-01-01T05:00:00Z"
    assert comun.texto_utc(fin) == "2027-02-01T05:00:00Z"
    # El 31/12 a las 23:00 de Lima (04:00 UTC del 1/1) todavía es diciembre en Lima.
    inicio, _ = emitir.ventana_por_omision(datetime(2027, 1, 1, 4, tzinfo=timezone.utc))
    assert comun.texto_utc(inicio) == "2027-01-01T05:00:00Z"
    inicio, fin = emitir.ventana_de_texto("2027-03")
    assert (comun.texto_utc(inicio), comun.texto_utc(fin)) == ("2027-03-01T05:00:00Z", "2027-04-01T05:00:00Z")
    with pytest.raises(comun.ErrorPronostico):
        emitir.ventana_de_texto("2027-13")


def test_emitir_una_ventana_que_ya_empezo_falla():
    with pytest.raises(comun.ErrorPronostico):
        emitir.preparar(sintetico_completo(), EMITIDO, emitir.ventana_de_texto("2026-12"), comun.cargar_asignacion())
    # Por la línea de órdenes: código distinto de 0 y sin leer el catálogo ni conectarse.
    def no_conectar():
        raise AssertionError("no debe conectarse")
    assert emitir.principal(["--ventana", "2026-12"], ahora=EMITIDO, catalogo=None, conectar=no_conectar) != 0
    # Justo en el inicio también se niega.
    inicio, _ = emitir.ventana_de_texto("2027-01")
    assert emitir.principal(["--ventana", "2027-01", "--seco"], ahora=inicio, conectar=no_conectar) != 0


def test_preparar_fija_fechas_id_y_catalogo(emision):
    assert emision.emision_id == "poisson_suavizado@1.0.0|mes|2027-01-01T05:00:00Z"
    assert emision.emitido_utc == "2026-12-14T15:17:00Z"
    assert emision.ventana_fin_utc == "2027-02-01T05:00:00Z"
    assert emision.catalogo_hasta_utc <= emision.emitido_utc < emision.ventana_inicio_utc
    assert emision.catalogo_n == len(sintetico_completo())
    assert len(emision.filas) == 11_984
    assert emision.hash_parametros == modelo.hash_parametros()


def test_hashes_deterministas(emision):
    cat = sintetico_completo()
    otra = emitir.preparar(cat.sample(frac=1.0, random_state=3).reset_index(drop=True), EMITIDO, emitir.ventana_por_omision(EMITIDO), comun.cargar_asignacion())
    assert otra.catalogo_hash == emision.catalogo_hash
    assert otra.hash_contenido == emision.hash_contenido
    assert otra.hash_parametros == emision.hash_parametros
    # Un sismo más antes de la emisión cambia la huella del catálogo.
    menos = emitir.preparar(cat.iloc[1:].reset_index(drop=True), EMITIDO, emitir.ventana_por_omision(EMITIDO), comun.cargar_asignacion())
    assert menos.catalogo_hash != emision.catalogo_hash


def test_sismos_posteriores_a_la_emision_no_cuentan(emision):
    cat = sintetico_completo()
    futuro = cat.iloc[[0]].copy()
    futuro["time"] = comun.instante_catalogo(EMITIDO)  # en el instante de emisión: ya no cuenta
    con_futuro = pd.concat([cat, futuro], ignore_index=True)
    otra = emitir.preparar(con_futuro, EMITIDO, emitir.ventana_por_omision(EMITIDO), comun.cargar_asignacion())
    assert otra.catalogo_hash == emision.catalogo_hash
    assert otra.hash_contenido == emision.hash_contenido


def test_guardar_registra_modelo_emision_y_filas(emision, valores_insertados):
    conexion = ConexionFalsa({"SELECT hash_parametros FROM pron_modelos": None, "SELECT emision_id": None, "SELECT hash_contenido": ("abc",)})
    escrita, huella = emitir.guardar(conexion, emision)
    assert escrita is True
    assert conexion.commits == 1 and conexion.rollbacks == 0
    sqls = [s for s, _ in conexion.cursor_falso.consultas]
    assert any(s.startswith("INSERT INTO pron_modelos") for s in sqls)
    ins = next(p for s, p in conexion.cursor_falso.consultas if s.startswith("INSERT INTO pron_emisiones"))
    assert ins[0] == emision.emision_id and ins[11] == 11_984 and ins[12] == emision.hash_contenido and ins[13] == "abc"
    modelo_ins = next(p for s, p in conexion.cursor_falso.consultas if s.startswith("INSERT INTO pron_modelos"))
    assert modelo_ins[2] == modelo.hash_parametros() and modelo_ins[4] == "referencia"
    assert json.loads(modelo_ins[3]) == modelo.PARAMETROS
    assert len(valores_insertados) == 1 and len(valores_insertados[0][1]) == 11_984
    assert valores_insertados[0][1][0][:2] == (emision.emision_id, emision.emitido_utc)
    assert huella == emision.huella()


def test_guardar_es_idempotente(emision, valores_insertados):
    previa = (emision.emision_id, "hp", "hc", "ch", 10, "2026-12-01T00:00:00Z")
    conexion = ConexionFalsa({"SELECT hash_parametros FROM pron_modelos": (modelo.hash_parametros(),), "SELECT emision_id": previa})
    escrita, huella = emitir.guardar(conexion, emision)
    assert escrita is False
    assert huella["hash_contenido"] == "hc" and huella["catalogo_n"] == 10
    assert not any(s.startswith("INSERT") for s, _ in conexion.cursor_falso.consultas)
    assert valores_insertados == []


def test_guardar_falla_si_el_modelo_tiene_otros_parametros(emision, valores_insertados):
    conexion = ConexionFalsa({"SELECT hash_parametros FROM pron_modelos": ("otro",)})
    with pytest.raises(comun.ErrorPronostico):
        emitir.guardar(conexion, emision)
    assert conexion.rollbacks == 1
    assert valores_insertados == []


def test_principal_escribe_la_huella(tmp_path, valores_insertados, capsys):
    conexion = ConexionFalsa({"SELECT hash_parametros FROM pron_modelos": None, "SELECT emision_id": None, "SELECT hash_contenido": None})
    codigo = emitir.principal(["--huellas", str(tmp_path)], ahora=EMITIDO, catalogo=sintetico_completo(), conectar=lambda: conexion)
    assert codigo == 0
    assert conexion.cerrada
    datos = json.loads((tmp_path / "2027-01.json").read_text(encoding="utf-8"))
    assert datos["ventana"] == "2027-01"
    (h,) = datos["emisiones"]
    assert set(h) == {"emision_id", "hash_parametros", "hash_contenido", "catalogo_hash", "catalogo_n", "emitido_utc"}
    assert h["emision_id"] == "poisson_suavizado@1.0.0|mes|2027-01-01T05:00:00Z"
    # Repetir actualiza la misma entrada, no la duplica.
    assert emitir.principal(["--huellas", str(tmp_path)], ahora=EMITIDO, catalogo=sintetico_completo(), conectar=lambda: conexion) == 0
    assert len(json.loads((tmp_path / "2027-01.json").read_text(encoding="utf-8"))["emisiones"]) == 1


def test_seco_no_se_conecta(capsys):
    def no_conectar():
        raise AssertionError("no debe conectarse")
    assert emitir.principal(["--seco"], ahora=EMITIDO, catalogo=sintetico_completo(), conectar=no_conectar) == 0
    salida = capsys.readouterr().out
    assert "filas              11984" in salida and "Modo seco" in salida
