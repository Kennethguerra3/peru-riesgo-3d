"""Pruebas de la retención de `etl_runs` (paso RETENCION del grupo diario) contra una D1 local."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from etl import registro, run
from etl.common.contexto import Contexto
from etl.load.d1 import D1Local, aplicar_esquema, costo_por_fila

AHORA = datetime(2026, 12, 11, 14, 43, tzinfo=timezone.utc)
FORMATO = "%Y-%m-%dT%H:%M:%SZ"


@pytest.fixture
def ctx():
    d1 = D1Local()
    aplicar_esquema(d1)
    return Contexto(cliente=None, d1=d1, ahora_utc=AHORA)


def _corrida(d1, run_id, inicio):
    d1.consultar("INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, estado) VALUES (?, 'sismos', 'S1', ?, 'ok')",
                 [run_id, inicio.strftime(FORMATO)])


def _ids(d1):
    return sorted(f["run_id"] for f in d1.consultar("SELECT run_id FROM etl_runs").filas)


def test_el_grupo_diario_termina_con_la_retencion():
    assert run.GRUPOS["diario"][-1] == ("RETENCION", registro.purgar_etl_runs)


def test_borra_solo_las_corridas_de_mas_de_30_dias(ctx):
    _corrida(ctx.d1, "viejo", AHORA - timedelta(days=31))
    _corrida(ctx.d1, "justo", AHORA - timedelta(days=30) + timedelta(seconds=1))
    _corrida(ctx.d1, "nuevo", AHORA - timedelta(days=1))
    (lote,) = registro.purgar_etl_runs(ctx)
    assert lote.filas_borradas == 1 and lote.filas == []
    assert _ids(ctx.d1) == ["justo", "nuevo"]


def test_usa_una_sola_sentencia_delete(ctx):
    vistas: list[str] = []
    original = ctx.d1.consultar
    ctx.d1.consultar = lambda sql, params=None: (vistas.append(sql), original(sql, params))[1]
    registro.purgar_etl_runs(ctx)
    assert len(vistas) == 1 and vistas[0].lstrip().upper().startswith("DELETE FROM ETL_RUNS")


def test_el_paso_queda_ok_y_cuenta_las_escrituras(ctx, monkeypatch):
    for i in range(3):
        _corrida(ctx.d1, f"v{i}", AHORA - timedelta(days=40 + i))
    monkeypatch.setitem(run.GRUPOS, "prueba", [("RETENCION", registro.purgar_etl_runs)])
    assert run.ejecutar_grupo("prueba", ctx) == 0
    (fila,) = ctx.d1.consultar("SELECT * FROM etl_runs").filas
    assert (fila["fuente"], fila["estado"], fila["filas_leidas"], fila["filas_escritas"]) == ("RETENCION", "ok", 0, 3)
    assert fila["escrituras_d1"] == 3 * costo_por_fila("etl_runs")


def test_sin_nada_que_borrar_tambien_queda_ok(ctx, monkeypatch):
    _corrida(ctx.d1, "nuevo", AHORA - timedelta(days=1))
    monkeypatch.setitem(run.GRUPOS, "prueba", [("RETENCION", registro.purgar_etl_runs)])
    assert run.ejecutar_grupo("prueba", ctx) == 0
    fila = ctx.d1.consultar("SELECT * FROM etl_runs WHERE fuente = 'RETENCION'").filas[0]
    assert (fila["estado"], fila["filas_escritas"], fila["escrituras_d1"], fila["error"]) == ("ok", 0, 0, None)
