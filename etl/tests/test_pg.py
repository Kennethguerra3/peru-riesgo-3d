"""Pruebas de PgBase (PostgreSQL con psycopg2) sin servidor: conexión y cursor falsos."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import httpx
import psycopg2
import pytest

from etl import cargas_unicas, run
from etl.common.errores import ErrorD1
from etl.common.logs import reiniciar_cache
from etl.common.lote import Lote
from etl.load import fabrica
from etl.load.d1 import D1Local, D1Rest, ResultadoD1, aplicar_esquema, upsert
from etl.load.pg import MAX_FILAS_PG, PgBase, traducir_marcadores

DSN = "postgresql://usuario_falso:clave-secreta-99@db.ejemplo-falso.net:15432/base_falsa"


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


class CursorFalso:
    def __init__(self, conexion):
        self._c = conexion
        self.description = None
        self.rowcount = -1
        self._filas: list[tuple] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._c.ejecutadas.append((sql, params))
        if self._c.errores:
            raise self._c.errores.pop(0)
        respuesta = self._c.respuestas.pop(0) if self._c.respuestas else {"rowcount": 0}
        if "columnas" in respuesta:
            self.description = [(c, None, None, None, None, None, None) for c in respuesta["columnas"]]
            self._filas = respuesta["filas"]
            self.rowcount = len(self._filas)
        else:
            self.description = None
            self.rowcount = respuesta["rowcount"]

    def fetchall(self):
        return self._filas


class ConexionFalsa:
    def __init__(self, respuestas=None, errores=None):
        self.respuestas = list(respuestas or [])
        self.errores = list(errores or [])
        self.ejecutadas: list[tuple] = []
        self.closed = 0

    def cursor(self):
        return CursorFalso(self)

    def close(self):
        self.closed = 1


def _base(conexion: ConexionFalsa, esperas: list | None = None) -> tuple[PgBase, list]:
    abiertas: list = []

    def conectar(dsn):
        abiertas.append(dsn)
        return conexion

    return PgBase(DSN, conectar=conectar, espera=(esperas.append if esperas is not None else lambda s: None)), abiertas


# ---- traducción de marcadores

def test_traduce_marcadores_y_duplica_porcentajes():
    assert traducir_marcadores("SELECT * FROM t WHERE a = ? AND b LIKE 'x%'") == "SELECT * FROM t WHERE a = %s AND b LIKE 'x%%'"


def test_no_traduce_interrogaciones_en_literales_identificadores_ni_comentarios():
    sql = "SELECT '¿qué?', 'it''s ?', \"col?\" FROM t -- ¿y esto?\nWHERE a = ? /* ? */ AND b = ?"
    esperado = "SELECT '¿qué?', 'it''s ?', \"col?\" FROM t -- ¿y esto?\nWHERE a = %s /* ? */ AND b = %s"
    assert traducir_marcadores(sql) == esperado


# ---- consultas

def test_select_devuelve_dicts_y_normaliza_decimal():
    con = ConexionFalsa([{"columnas": ["n", "total", "media"], "filas": [(1, Decimal("12"), Decimal("2.5"))]}])
    base, abiertas = _base(con)
    r = base.consultar("SELECT n, SUM(x) AS total, AVG(y) AS media FROM t WHERE a = ?", ["z"])
    assert r == ResultadoD1(filas=[{"n": 1, "total": 12, "media": 2.5}], cambios=0, escrituras=0)
    assert isinstance(r.filas[0]["total"], int)
    assert con.ejecutadas == [("SELECT n, SUM(x) AS total, AVG(y) AS media FROM t WHERE a = %s", ["z"])]
    assert abiertas == [DSN]


def test_escritura_cuenta_rowcount_como_cambios_y_escrituras_y_pasa_booleanos_a_entero():
    con = ConexionFalsa([{"rowcount": 3}, {"rowcount": 2}])
    base, abiertas = _base(con)
    assert base.consultar("INSERT INTO t (a, b) VALUES (?, ?)", [True, None]) == ResultadoD1([], 3, 3)
    assert base.consultar("DELETE FROM t WHERE a < ?", [5]).cambios == 2
    assert con.ejecutadas[0][1] == [1, None]
    assert base.escrituras_d1 == 5
    assert len(abiertas) == 1   # una sola conexión para todas las consultas


def test_sin_parametros_no_traduce_ni_pasa_params():
    con = ConexionFalsa([{"rowcount": -1}])
    base, _ = _base(con)
    assert base.consultar("CREATE TABLE IF NOT EXISTS t (a TEXT) -- 100% ?").cambios == 0
    assert con.ejecutadas == [("CREATE TABLE IF NOT EXISTS t (a TEXT) -- 100% ?", None)]


def test_reintenta_ante_error_de_conexion_y_reconecta():
    con = ConexionFalsa([{"rowcount": 1}], errores=[psycopg2.OperationalError("server closed the connection")])
    esperas: list = []
    base, abiertas = _base(con, esperas)
    assert base.consultar("UPDATE t SET a = ?", [1]).cambios == 1
    assert esperas == [1] and len(abiertas) == 2 and len(con.ejecutadas) == 2


def test_tres_errores_de_conexion_lanzan_error_d1_sin_datos_de_la_conexion():
    mensaje = ('connection to server at "db.ejemplo-falso.net" (203.0.113.9), port 15432 failed: '
               'FATAL: password authentication failed for user "usuario_falso" (clave-secreta-99)')
    con = ConexionFalsa(errores=[psycopg2.OperationalError(mensaje) for _ in range(3)])
    esperas: list = []
    base, _ = _base(con, esperas)
    with pytest.raises(ErrorD1) as e:
        base.consultar("SELECT 1 AS uno WHERE 1 = ?", [1])
    texto = str(e.value)
    assert esperas == [1, 2] and len(con.ejecutadas) == 3
    for dato in ("ejemplo-falso", "203.0.113.9", "15432", "usuario_falso", "clave-secreta-99", "base_falsa"):
        assert dato not in texto
    assert "PostgreSQL" in texto and "OperationalError" in texto


def test_error_de_sql_no_se_reintenta():
    con = ConexionFalsa(errores=[psycopg2.ProgrammingError('relation "t" does not exist')])
    esperas: list = []
    base, _ = _base(con, esperas)
    with pytest.raises(ErrorD1) as e:
        base.consultar("SELECT * FROM t WHERE a = ?", [1])
    assert esperas == [] and len(con.ejecutadas) == 1
    assert 'relation "t" does not exist' in str(e.value)


def test_mensaje_oculta_la_url_completa_del_entorno(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DSN)
    con = ConexionFalsa(errores=[psycopg2.DataError(f"algo con {DSN}")])
    base, _ = _base(con)
    with pytest.raises(ErrorD1) as e:
        base.consultar("SELECT ?", [1])
    assert DSN not in str(e.value) and "clave-secreta-99" not in str(e.value)


def test_cerrar_cierra_la_conexion_abierta():
    con = ConexionFalsa([{"rowcount": 0}])
    base, _ = _base(con)
    base.consultar("SELECT 1")
    base.cerrar()
    assert con.closed == 1
    base.cerrar()   # repetir no falla


# ---- upsert con PgBase

class PgEspia(PgBase):
    def __init__(self):
        super().__init__(DSN, conectar=lambda dsn: None)
        self.llamadas: list[tuple[str, list]] = []

    def consultar(self, sql, params=None):
        self.llamadas.append((sql, params or []))
        return ResultadoD1(filas=[], cambios=sql.count("(?"), escrituras=0)


def test_upsert_con_postgres_usa_trozos_de_1000_filas_e_is_distinct_from():
    espia = PgEspia()
    filas = [{"a": i, "b": i, "c": i} for i in range(2500)]
    assert upsert(espia, Lote("X", "t", ["a"], filas)) == 2500
    assert [len(p) // 3 for _, p in espia.llamadas] == [MAX_FILAS_PG, MAX_FILAS_PG, 500]
    assert "t.b IS DISTINCT FROM excluded.b" in espia.llamadas[0][0]


def test_upsert_con_postgres_respeta_65535_parametros():
    espia = PgEspia()
    fila = {f"c{i:03d}": i for i in range(100)}
    upsert(espia, Lote("X", "t", ["c000"], [{**fila, "c000": n} for n in range(1000)]))
    assert all(len(p) <= 65_535 for _, p in espia.llamadas)
    assert [len(p) // 100 for _, p in espia.llamadas] == [655, 345]


def test_upsert_deja_la_ultima_fila_de_cada_clave():
    d1 = D1Local()
    aplicar_esquema(d1)
    lote = Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"], [
        {"indice": "ICEN", "anio": 2026, "periodo": "10", "valor": 0.1},
        {"indice": "ICEN", "anio": 2026, "periodo": "10", "valor": 0.2},
    ])
    assert upsert(d1, lote) == 1
    assert d1.consultar("SELECT valor FROM fact_clima_enso").filas == [{"valor": 0.2}]
    assert upsert(d1, lote) == 0


# ---- fábrica y cupo

def test_leer_variables_prefiere_database_url_y_no_exige_cloudflare():
    valores, faltan = fabrica.leer_variables({"DATABASE_URL": DSN}.get)
    assert valores == {"DATABASE_URL": DSN} and faltan == []


def test_leer_variables_sin_database_url_exige_las_de_cloudflare():
    valores, faltan = fabrica.leer_variables({"CLOUDFLARE_ACCOUNT_ID": "c"}.get)
    assert faltan == ["D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"]
    assert "DATABASE_URL" in fabrica.mensaje_faltantes(faltan)


def test_abrir_base_elige_el_motor():
    with fabrica.abrir_base({"DATABASE_URL": DSN}, None) as base:
        assert isinstance(base, PgBase)
    cliente = httpx.Client(transport=httpx.MockTransport(lambda r: None))
    with fabrica.abrir_base({"CLOUDFLARE_ACCOUNT_ID": "c", "D1_DATABASE_ID": "d", "CLOUDFLARE_API_TOKEN": "t"},
                            cliente) as base:
        assert isinstance(base, D1Rest)


def test_cupo_del_dia_no_aplica_a_postgres():
    assert cargas_unicas.cupo_del_dia(PgEspia(), datetime(2026, 12, 11, tzinfo=timezone.utc)) is None


def test_cli_con_database_url_usa_postgres_sin_variables_de_cloudflare(monkeypatch):
    creadas = []

    class PgLocal(D1Local):
        con_cupo = False

        def __init__(self, dsn):
            super().__init__()
            creadas.append(self)

        def cerrar(self):
            creadas.append("cerrada")

    monkeypatch.setattr(run, "secreto", {"DATABASE_URL": DSN}.get)
    monkeypatch.setattr(fabrica, "PgBase", PgLocal)
    monkeypatch.setattr(run, "crear_cliente", lambda: httpx.Client(transport=httpx.MockTransport(lambda r: None)))
    monkeypatch.setitem(run.GRUPOS, "prueba_pg", [("S6", lambda c: [Lote("S6", "fact_clima_enso",
        ["indice", "anio", "periodo"], [{"indice": "ICEN", "anio": 2026, "periodo": "10", "valor": 0.1}])])])
    assert run.main(["--grupo", "prueba_pg"]) == 0
    base = creadas[0]
    assert base.consultar("SELECT estado FROM etl_runs").filas == [{"estado": "ok"}]
    assert creadas[-1] == "cerrada"
