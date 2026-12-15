"""Pruebas de las fuentes de sismos S1 (USGS), S2 (IGP) y del paso SISMOS. No salen a la red."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from etl import run
from etl.common.contexto import Contexto
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import reiniciar_cache
from etl.load.d1 import D1Local, aplicar_esquema
from etl.registro import texto_utc
from etl.sources import s1_usgs, s2_igp, sismos

FIXTURES = Path(__file__).resolve().parents[2] / "fase0" / "tests" / "fixtures"
USGS = json.loads((FIXTURES / "usgs_query_fragmento.json").read_text(encoding="utf-8"))
IGP = json.loads((FIXTURES / "igp_ajaxb_fragmento.json").read_text(encoding="utf-8"))["datos"]
AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


def _cliente(usgs=None, igp=None, peticiones=None):
    """Cliente con descarga simulada: `usgs` e `igp` son (status, contenido) o None para el fixture."""
    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(req)
        if req.url.host == "earthquake.usgs.gov":
            status, cuerpo = usgs if usgs is not None else (200, json.dumps(USGS))
        elif req.url.host == "ultimosismo.igp.gob.pe":
            status, cuerpo = igp if igp is not None else (200, json.dumps(IGP))
        else:
            return httpx.Response(404)
        return httpx.Response(status, content=cuerpo)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def _ctx(cliente, ahora=AHORA):
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    return Contexto(cliente=cliente, d1=d1, ahora_utc=ahora)


def test_filas_usgs_claves_unicas_y_utc():
    filas = s1_usgs.filas_usgs(USGS)
    assert len(filas) == 3
    ids = [f["event_id"] for f in filas]
    assert len(set(ids)) == len(ids)
    assert all(f["fecha_utc"].endswith("Z") for f in filas)
    assert filas[0]["fecha_utc"] == "2026-12-10T13:16:31Z"
    assert (filas[0]["lat"], filas[0]["lon"], filas[0]["prof_km"]) == (-3.3682, -77.5909, 10)


def test_filas_igp_convertidas_a_utc():
    filas = s2_igp.filas_igp(IGP)
    assert len(filas) == 5
    # Primera fila: fecha local 2026-01-01 + hora local 05:20:25 + 5 h = 10:20:25 UTC.
    assert filas[0]["fecha_utc"] == "2026-01-01T10:20:25Z"
    assert filas[0]["codigo"] == "2026-0001"
    assert (filas[0]["lat"], filas[0]["lon"], filas[0]["mag"]) == (-15.26, -76.0, 4.4)


def test_formato_inesperado_da_cero_filas():
    assert s1_usgs.filas_usgs({}) == []
    assert s1_usgs.filas_usgs({"type": "otra cosa"}) == []
    assert s2_igp.filas_igp([]) == []
    assert s2_igp.filas_igp({"error": "x"}) == []
    assert s2_igp.filas_igp([{"codigo": "x"}]) == []


def test_extraer_respuesta_vacia_no_escribe_nada():
    ctx = _ctx(_cliente(usgs=(200, ""), igp=(200, "")))
    for modulo in (s1_usgs, s2_igp):
        (lote,) = modulo.extraer(ctx)
        assert lote.filas == []
        assert lote.aviso


def test_extraer_error_http_llega_como_excepcion():
    ctx = _ctx(_cliente(usgs=(503, "x")))
    with pytest.raises(FuenteNoDisponible):
        s1_usgs.extraer(ctx)


def test_usgs_pide_caja_y_tres_dias():
    peticiones = []
    ctx = _ctx(_cliente(peticiones=peticiones))
    s1_usgs.extraer(ctx)
    p = peticiones[0].url.params
    assert peticiones[0].url.path == "/fdsnws/event/1/query"
    assert p["format"] == "geojson" and p["orderby"] == "time"
    assert p["starttime"] == "2026-12-08T15:00:00"
    assert (p["minlatitude"], p["maxlatitude"], p["minlongitude"], p["maxlongitude"]) == ("-18.5", "0", "-82", "-68")


def test_igp_anio_en_curso_y_en_enero_tambien_el_anterior():
    peticiones = []
    s2_igp.extraer(_ctx(_cliente(peticiones=peticiones)))
    assert [r.url.path for r in peticiones] == ["/api/ultimo-sismo/ajaxb/2026"]

    peticiones = []
    # 2027-01-01 03:00 UTC es 2026-12-31 22:00 en Lima: sigue siendo diciembre.
    s2_igp.extraer(_ctx(_cliente(peticiones=peticiones), datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc)))
    assert [r.url.path for r in peticiones] == ["/api/ultimo-sismo/ajaxb/2026"]

    peticiones = []
    s2_igp.extraer(_ctx(_cliente(peticiones=peticiones), datetime(2027, 1, 10, 15, 0, tzinfo=timezone.utc)))
    assert [r.url.path for r in peticiones] == ["/api/ultimo-sismo/ajaxb/2027", "/api/ultimo-sismo/ajaxb/2026"]


def _corridas(d1):
    return {f["fuente"]: f for f in d1.consultar("SELECT * FROM etl_runs").filas}


def test_extraer_dos_veces_escribe_cero():
    ctx = _ctx(_cliente())
    assert run.ejecutar_grupo("sismos", ctx) == 0
    primera = _corridas(ctx.d1)
    assert {k: v["estado"] for k, v in primera.items()} == {"S1": "ok", "S2": "ok", "SISMOS": "ok"}
    assert primera["S1"]["filas_escritas"] == 3 and primera["S2"]["filas_escritas"] == 5
    # Con AHORA llegan a fact_sismos los 2 sismos de USGS y los 2 del IGP de los últimos 4 días.
    assert primera["SISMOS"]["filas_escritas"] == 4

    ctx.d1.consultar("DELETE FROM etl_runs")
    ctx.ahora_utc = AHORA + timedelta(minutes=15)  # el reloj avanza: `actualizado_utc` no cuenta como cambio
    assert run.ejecutar_grupo("sismos", ctx) == 0
    segunda = _corridas(ctx.d1)
    assert segunda["S1"]["filas_escritas"] == 0
    assert segunda["S2"]["filas_escritas"] == 0
    assert segunda["SISMOS"]["filas_escritas"] == 0


USGS_SIN_SISMOS = json.dumps({"type": "FeatureCollection", "metadata": {"count": 0}, "features": []})


def _salud(d1, fuente):
    return d1.consultar("SELECT * FROM source_health WHERE fuente = ?", [fuente]).filas[0]


def test_usgs_sin_sismos_nuevos_queda_ok_y_conserva_la_fecha_del_ultimo():
    # En el último año USGS pasó 32 veces más de 3 días sin sismos en el recuadro: no es una falla.
    ctx = _ctx(_cliente())
    run.ejecutar_grupo("sismos", ctx)
    fecha_previa = _salud(ctx.d1, "S1")["fecha_ultimo_dato_utc"]
    ctx.d1.consultar("DELETE FROM etl_runs")
    ctx.cliente = _cliente(usgs=(200, USGS_SIN_SISMOS))
    ctx.ahora_utc = AHORA + timedelta(days=9)
    assert run.ejecutar_grupo("sismos", ctx) == 0
    corrida = _corridas(ctx.d1)["S1"]
    assert (corrida["estado"], corrida["filas_leidas"], corrida["error"]) == ("ok", 0, None)
    salud = _salud(ctx.d1, "S1")
    assert salud["estado"] == "ok" and salud["ultimo_exito_utc"] == texto_utc(ctx.ahora_utc)
    assert salud["fecha_ultimo_dato_utc"] == fecha_previa
    assert salud["desactualizada"] == 0


def test_usgs_vacio_o_ilegible_sigue_siendo_sin_datos():
    for cuerpo in ("", "{}", json.dumps({"type": "FeatureCollection"})):
        ctx = _ctx(_cliente(usgs=(200, cuerpo)))
        run.ejecutar_grupo("sismos", ctx)
        corrida = _corridas(ctx.d1)["S1"]
        assert corrida["estado"] == "sin_datos" and corrida["error"], cuerpo


def test_s2_caido_s1_sigue():
    ctx = _ctx(_cliente(igp=(503, "caído")))
    assert run.ejecutar_grupo("sismos", ctx) == 0
    corridas = _corridas(ctx.d1)
    assert corridas["S2"]["estado"] == "fallo_fuente"
    assert corridas["S1"]["estado"] == "ok"
    ids = {f["id_usgs"] for f in ctx.d1.consultar("SELECT id_usgs FROM fact_sismos").filas}
    assert ids == {"us6000uhgr", "us6000ugwf"}
    assert ctx.d1.consultar("SELECT COUNT(*) AS n FROM stg_sismos_igp").filas[0]["n"] == 0
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'S2'").filas[0]
    assert salud["ultimo_exito_utc"] is None


def test_mismo_sismo_de_usgs_e_igp_se_une_y_usa_formato_z():
    """El IGP reporta en hora local y USGS en UTC; el paso SISMOS los une en una sola fila."""
    ctx = _ctx(_cliente(), AHORA)
    s1_usgs_fila = s1_usgs.filas_usgs(USGS)[0]
    ctx.d1.consultar(
        "INSERT INTO stg_sismos_igp (codigo, fecha_utc, lat, lon, prof_km, mag, referencia, intensidad, url, actualizado_utc)"
        " VALUES (?, ?, ?, ?, ?, ?, 'ref', NULL, NULL, ?)",
        ["2026-9999", s1_usgs_fila["fecha_utc"], s1_usgs_fila["lat"], s1_usgs_fila["lon"], 12.0, 5.0, texto_utc(AHORA)])
    assert run.ejecutar_grupo("sismos", ctx) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_sismos WHERE id_igp = '2026-9999'").filas
    assert len(filas) == 1 and filas[0]["id_usgs"] == "us6000uhgr" and filas[0]["fuente_oficial"] == "igp"
    assert filas[0]["fecha_utc"].endswith("Z") and filas[0]["actualizado_utc"] == "2026-12-11T15:00:00Z"
    assert ctx.d1.consultar("SELECT COUNT(*) AS n FROM fact_sismos").filas[0]["n"] == 4  # 2 de USGS (una unida al IGP) y 2 del IGP


def test_paso_sismos_lee_umbrales_de_dim_nivel_alerta():
    ctx = _ctx(_cliente(igp=(503, "x")))
    ctx.d1.consultar("INSERT INTO dim_nivel_alerta (nivel, mag_min) VALUES ('bajo', 0), ('alto', 4.8)")
    assert run.ejecutar_grupo("sismos", ctx) == 0
    niveles = {f["id_usgs"]: f["nivel_alerta"] for f in ctx.d1.consultar("SELECT id_usgs, nivel_alerta FROM fact_sismos").filas}
    assert niveles == {"us6000uhgr": "alto", "us6000ugwf": "bajo"}


def test_paso_sismos_ignora_filas_fuera_de_ventana():
    ctx = _ctx(_cliente(), AHORA + timedelta(days=30))
    (lote,) = sismos.extraer(ctx)
    assert lote.filas == []


def test_segunda_corrida_sismos_ok_y_con_exito_en_salud():
    ctx = _ctx(_cliente())
    assert run.ejecutar_grupo("sismos", ctx) == 0
    ctx.d1.consultar("DELETE FROM etl_runs")
    ctx.d1.consultar("DELETE FROM source_health")
    assert run.ejecutar_grupo("sismos", ctx) == 0
    paso = _corridas(ctx.d1)["SISMOS"]
    assert paso["estado"] == "ok" and paso["filas_leidas"] == 4 and paso["filas_escritas"] == 0
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'SISMOS'").filas[0]
    assert salud["ultimo_exito_utc"] is not None
    assert salud["fecha_ultimo_dato_utc"].startswith("2026-12-10T23:49:55")


def test_filas_sin_cambio_conservan_actualizado_utc():
    ctx = _ctx(_cliente())
    run.ejecutar_grupo("sismos", ctx)
    ctx.ahora_utc = AHORA + timedelta(minutes=15)
    run.ejecutar_grupo("sismos", ctx)
    fechas = {f["actualizado_utc"] for f in ctx.d1.consultar("SELECT actualizado_utc FROM fact_sismos").filas}
    assert fechas == {"2026-12-11T15:00:00Z"}


def test_fila_unida_fuera_de_la_ventana_de_staging_no_se_duplica():
    """La fila unida (fecha del IGP, 30 s antes que USGS) queda justo antes del corte de staging."""
    ahora = datetime(2026, 12, 14, 13, 16, 1, tzinfo=timezone.utc)  # corte de staging: 2026-12-10T13:16:01Z
    ctx = _ctx(_cliente(igp=(200, "[]")), ahora)
    ctx.d1.consultar(
        "INSERT INTO fact_sismos (sismo_id, fecha_utc, fecha_lima, lat, lon, prof_km, mag, fuente_oficial,"
        " id_usgs, id_igp, actualizado_utc) VALUES ('igp:2026-7777', '2026-12-10T13:16:00Z',"
        " '2026-12-10T08:16:00-05:00', -3.3682, -77.5909, 10, 4.9, 'igp', 'us6000uhgr', '2026-7777',"
        " '2026-12-10T13:30:00Z')")
    assert run.ejecutar_grupo("sismos", ctx) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_sismos WHERE id_usgs = 'us6000uhgr' OR id_igp = '2026-7777'").filas
    assert len(filas) == 1
    assert filas[0]["sismo_id"] == "igp:2026-7777" and filas[0]["id_igp"] == "2026-7777"
    assert filas[0]["fuente_oficial"] == "igp"


def test_union_punta_a_punta_igp_en_hora_de_lima_y_usgs_en_ms_utc():
    """Fixtures crudos: el IGP reporta 08:16:25 hora de Lima y USGS 13:16:31 UTC (ms de época)."""
    usgs = {**USGS, "features": USGS["features"][:1]}  # us6000uhgr, 2026-12-10T13:16:31.602Z
    igp = dict(IGP[0], codigo="2026-0900", fecha_local="2026-12-10T00:00:00.000Z",
               hora_local="1970-01-01T08:16:25.000Z", fecha_utc="2026-12-10T00:00:00.000Z",
               hora_utc="1970-01-01T13:16:25.000Z", latitud="-3.40", longitud="-77.60", magnitud="4.8")
    ctx = _ctx(_cliente(usgs=(200, json.dumps(usgs)), igp=(200, json.dumps([igp]))))
    assert run.ejecutar_grupo("sismos", ctx) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_sismos").filas
    assert len(filas) == 1
    assert filas[0]["id_usgs"] == "us6000uhgr" and filas[0]["id_igp"] == "2026-0900"
    assert filas[0]["fecha_utc"] == "2026-12-10T13:16:25Z"
