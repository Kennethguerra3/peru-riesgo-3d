"""Pruebas de la carga única `igp_anio` (S2 por año) y de la hora UTC calculada desde la hora local. No salen a la red."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from etl import cargas_unicas
from etl.cargas_unicas import ejecutar_carga
from etl.common.contexto import Contexto
from etl.common.logs import reiniciar_cache
from etl.load.d1 import D1Local, aplicar_esquema
from etl.sources import s2_igp

FIXTURES = Path(__file__).resolve().parents[2] / "fase0" / "tests" / "fixtures"
BASE = json.loads((FIXTURES / "igp_ajaxb_fragmento.json").read_text(encoding="utf-8"))["datos"][0]
AHORA = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


def _registro(codigo: str, fecha_local: str | None, hora_local: str | None,
              fecha_utc: str | None = None, hora_utc: str | None = None, **extra) -> dict:
    """Registro del IGP con el formato de `ajaxb`: fecha a medianoche y hora sobre 1970-01-01, ambas con `Z`."""
    return dict(BASE, codigo=codigo,
                fecha_local=f"{fecha_local}T00:00:00.000Z" if fecha_local else fecha_local,
                hora_local=f"1970-01-01T{hora_local}.000Z" if hora_local else hora_local,
                fecha_utc=f"{fecha_utc}T00:00:00.000Z" if fecha_utc else None,
                hora_utc=f"1970-01-01T{hora_utc}.000Z" if hora_utc else None, **extra)


def _cliente(datos, peticiones=None):
    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(req)
        if req.url.host == "ultimosismo.igp.gob.pe":
            return httpx.Response(200, content=json.dumps(datos))
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def _ctx(datos, peticiones=None):
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    return Contexto(cliente=_cliente(datos, peticiones), d1=d1, ahora_utc=AHORA)


def _utc_de(registro: dict) -> str:
    filas, _ = s2_igp.leer_igp([registro], usar_hora_local=True)
    assert len(filas) == 1
    return filas[0]["fecha_utc"]


def test_hora_local_de_la_manana_suma_cinco_horas_el_mismo_dia():
    assert _utc_de(_registro("2024-0100", "2024-05-20", "10:15:00")) == "2024-05-20T15:15:00Z"


def test_hora_local_de_la_noche_pasa_al_dia_siguiente():
    assert _utc_de(_registro("2024-0101", "2024-03-14", "21:30:00")) == "2024-03-15T02:30:00Z"


def test_noche_del_31_de_diciembre_pasa_a_2025_y_entra_igual():
    registro = _registro("2024-0798", "2024-12-31", "22:00:00")
    assert _utc_de(registro) == "2025-01-01T03:00:00Z"
    ctx = _ctx([registro])
    assert ejecutar_carga("igp_anio", ctx, 2024) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_sismos").filas
    assert [(f["sismo_id"], f["fecha_utc"], f["fuente_oficial"]) for f in filas] == [
        ("igp:2024-0798", "2025-01-01T03:00:00Z", "igp")]
    assert filas[0]["fecha_lima"] == "2024-12-31T22:00:00-05:00"


def test_con_utc_y_local_manda_la_utc_original():
    # La local no cuadra a propósito: si se usara, saldría 15:00 UTC.
    registro = _registro("2024-0600", "2024-09-01", "10:00:00", fecha_utc="2024-09-01", hora_utc="12:34:56")
    filas, conteo = s2_igp.leer_igp([registro], usar_hora_local=True)
    assert filas[0]["fecha_utc"] == "2024-09-01T12:34:56Z"
    assert conteo == {s2_igp.UTC_ORIGINAL: 1}


@pytest.mark.parametrize("hora_local", [None, "", "no-es-hora"])
def test_sin_hora_local_valida_se_descarta_y_se_cuenta(hora_local):
    registro = dict(_registro("2024-0002", "2024-01-01", None), hora_local=hora_local)
    filas, conteo = s2_igp.leer_igp([registro, _registro("2024-0003", "2024-01-02", "08:00:00")], usar_hora_local=True)
    assert [f["codigo"] for f in filas] == ["2024-0003"]
    assert conteo == {s2_igp.SIN_HORA_LOCAL: 1, s2_igp.UTC_DESDE_LOCAL: 1}


def test_sin_fecha_local_tambien_se_descarta():
    filas, conteo = s2_igp.leer_igp([_registro("2024-0004", None, "08:00:00")], usar_hora_local=True)
    assert filas == [] and conteo == {s2_igp.SIN_HORA_LOCAL: 1}


def test_el_feed_en_vivo_sigue_descartando_registros_sin_utc():
    registro = _registro("2026-0001", "2026-01-01", "05:20:25")
    assert s2_igp.filas_igp([registro]) == []
    assert s2_igp.leer_igp([registro])[1] == {s2_igp.NO_CUMPLE_MODELO: 1}


def test_anio_a_eleccion_pide_ajaxb_de_ese_anio():
    peticiones = []
    ctx = _ctx([_registro("2024-0001", "2024-01-01", "02:06:07")], peticiones)
    (lote,) = s2_igp.extraer_anio(ctx, 2024)
    assert [r.url.path for r in peticiones] == ["/api/ultimo-sismo/ajaxb/2024"]
    assert lote.fuente == "S2_anio" and lote.tabla == "fact_sismos" and lote.clave == ["sismo_id"]
    assert [f["fecha_utc"] for f in lote.filas] == ["2024-01-01T07:06:07Z"]


def test_repetir_la_carga_no_duplica_ni_reescribe():
    datos = [_registro("2024-0001", "2024-01-01", "02:06:07"),
             _registro("2024-0535", "2024-08-15", "12:29:24", fecha_utc="2024-08-15", hora_utc="17:29:24")]
    ctx = _ctx(datos)
    assert ejecutar_carga("igp_anio", ctx, 2024) == 0
    assert ejecutar_carga("igp_anio", ctx, 2024) == 0
    assert ctx.d1.consultar("SELECT COUNT(*) AS n FROM fact_sismos").filas[0]["n"] == 2
    corridas = ctx.d1.consultar("SELECT filas_escritas, estado FROM etl_runs WHERE fuente = 'S2_anio' ORDER BY inicio_utc").filas
    assert [c["filas_escritas"] for c in corridas] == [2, 0]


def test_se_une_a_una_fila_existente_del_borde_sin_cambiar_su_fuente():
    """Un sismo del catálogo a 20 s y a pocos km: la fila existente gana `id_igp` y conserva los datos del catálogo."""
    ctx = _ctx([dict(_registro("2024-0798", "2024-12-31", "22:00:00"), latitud="-15.26", longitud="-76.00")])
    ctx.d1.consultar(
        "INSERT INTO fact_sismos (sismo_id, fecha_utc, fecha_lima, lat, lon, prof_km, mag, fuente_oficial, id_catalogo,"
        " actualizado_utc) VALUES ('catalogo:9', '2025-01-01T03:00:20Z', '2024-12-31T22:00:20-05:00', -15.27, -76.01,"
        " 30, 4.1, 'catalogo', '9', '2026-12-11T00:00:00Z')")
    assert ejecutar_carga("igp_anio", ctx, 2024) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_sismos").filas
    assert len(filas) == 1
    assert filas[0]["sismo_id"] == "catalogo:9" and filas[0]["id_igp"] == "2024-0798"
    assert filas[0]["fuente_oficial"] == "catalogo" and filas[0]["fecha_utc"] == "2025-01-01T03:00:20Z"


def test_respuesta_vacia_no_escribe_y_avisa():
    ctx = _ctx([])
    (lote,) = s2_igp.extraer_anio(ctx, 2024)
    assert lote.filas == [] and lote.aviso


def test_main_exige_anio_y_lo_rechaza_en_otras_cargas(monkeypatch):
    for argv in (["--carga", "igp_anio"], ["--carga", "catalogo", "--anio", "2024"],
                 ["--carga", "igp_anio", "--anio", "1900"], ["--carga", "igp_anio", "--anio", "abc"]):
        with pytest.raises(SystemExit) as salida:
            cargas_unicas.main(argv)
        assert salida.value.code == 2
    monkeypatch.setattr(cargas_unicas, "secreto", lambda nombre: None)
    assert cargas_unicas.main(["--carga", "igp_anio", "--anio", "2024"]) == 2   # faltan las variables: no corre
