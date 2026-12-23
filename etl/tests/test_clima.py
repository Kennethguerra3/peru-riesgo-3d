"""Pruebas de S13 (avisos de SENAMHI), S12 (WeatherAPI) y S14 (OpenWeather). No salen a la red."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from etl import run
from etl.common.contexto import Contexto
from etl.common.logs import reiniciar_cache
from etl.fase0_puente import PUNTOS_PRONOSTICO
from etl.load.d1 import D1Local, aplicar_esquema, costo_por_fila
from etl.load.semillas import FUENTES
from etl.sources import pronostico, s13_senamhi

FIXTURES = Path(__file__).resolve().parents[2] / "fase0" / "tests" / "fixtures"
RAIZ = Path(__file__).resolve().parents[2]
# Respuesta real de la API de avisos de SENAMHI del 22/12/2026 (3 avisos vigentes y 4 emitidos).
AVISOS = json.loads((FIXTURES / "senamhi_avisos_api.json").read_text(encoding="utf-8"))
ZONA = json.loads((FIXTURES / "senamhi_wfs_zona.json").read_text(encoding="utf-8"))
WEATHERAPI = json.loads((FIXTURES / "weatherapi_forecast_fragmento.json").read_text(encoding="utf-8"))
OPENWEATHER = json.loads((FIXTURES / "openweather_forecast5_fragmento.json").read_text(encoding="utf-8"))

AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
CLAVE_FALSA = "clave-falsa-de-prueba-0123"
RESPONS = "usuario.de.prueba"
# El fixture de la Fase 0 ya no trae `respons`; aquí se le agrega para probar que el ETL lo descarta.
ZONA_CON_RESPONS = {**ZONA, "features": [{**f, "properties": {**f["properties"], "respons": RESPONS}}
                                         for f in ZONA["features"]]}
ZONA_VACIA = {"type": "FeatureCollection", "features": []}


def _lista(avisos=None) -> str:
    """Respuesta de la API de avisos con la lista indicada (por defecto, la del fixture)."""
    return json.dumps({**AVISOS, "data": AVISOS["data"] if avisos is None else avisos})


def _aviso(numero: int, **cambios) -> dict:
    return {**next(a for a in AVISOS["data"] if a["number"] == numero), **cambios}


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


@pytest.fixture(autouse=True)
def _claves(monkeypatch):
    """Claves falsas solo para las pruebas: ninguna prueba lee las del entorno real."""
    monkeypatch.setattr(pronostico, "secreto", lambda nombre: CLAVE_FALSA)


def _cliente(lista=None, wfs=None, weatherapi=None, openweather=None, peticiones=None):
    """Cliente con descarga simulada. Cada fuente es (status, cuerpo), una función (req) -> respuesta o None (fixture)."""
    def respuesta(valor, req):
        if callable(valor):
            return valor(req)
        status, cuerpo = valor
        return httpx.Response(status, content=cuerpo if isinstance(cuerpo, (str, bytes)) else json.dumps(cuerpo))

    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(req)
        host = req.url.host
        if host == "servicios.senamhi.gob.pe":
            return respuesta(lista if lista is not None else (200, _lista()), req)
        if host == "idesep.senamhi.gob.pe":
            if wfs is not None:
                return respuesta(wfs, req)
            mapa = req.url.params["viewparams"].split("_")[1]  # qry:<nro>_<mapa>_<anio>
            return httpx.Response(200, content=json.dumps(ZONA_CON_RESPONS if mapa == "1" else ZONA_VACIA))
        if host == "api.weatherapi.com":
            return respuesta(weatherapi if weatherapi is not None else (200, WEATHERAPI), req)
        if host == "api.openweathermap.org":
            return respuesta(openweather if openweather is not None else (200, OPENWEATHER), req)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def _ctx(cliente, ahora=AHORA, d1=None):
    if d1 is None:
        d1 = D1Local(":memory:")
        aplicar_esquema(d1)
    return Contexto(cliente=cliente, d1=d1, ahora_utc=ahora)


def _paso(ctx, fuente, extractor):
    return run.ejecutar_grupo("cada6h", ctx, pasos=[(fuente, extractor)])


def _corrida(d1, fuente):
    return d1.consultar("SELECT * FROM etl_runs WHERE fuente = ?", [fuente]).filas[-1]


def _filas(d1, tabla="fact_pronostico_lluvia", donde=""):
    return d1.consultar(f"SELECT * FROM {tabla} {donde} ORDER BY 1, 2, 3").filas


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _con_horas_desplazadas(data: dict, segundos: int) -> dict:
    nuevo = json.loads(json.dumps(data))
    for dia in nuevo["forecast"]["forecastday"]:
        for h in dia["hour"]:
            h["time_epoch"] += segundos
            h["precip_mm"] += 1.0
    return nuevo


def _sembrar(d1, fuente, punto, hora, extraido: datetime):
    d1.consultar("INSERT INTO fact_pronostico_lluvia (fuente, punto, fecha_hora_utc, precip_mm, prob_lluvia, extraido_utc) "
                 "VALUES (?, ?, ?, 1.0, 50.0, ?)", [fuente, punto, hora, extraido.strftime("%Y-%m-%dT%H:%M:%SZ")])


# ---------------------------------------------------------------- S13 · avisos de SENAMHI
def test_avisos_sin_respons():
    ctx = _ctx(_cliente())
    lotes = s13_senamhi.extraer(ctx)
    assert "respons" not in json.dumps(lotes[0].filas) and RESPONS not in json.dumps(lotes[0].filas)
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    volcado = json.dumps({t: _filas(ctx.d1, t) for t in ("fact_avisos_senamhi", "etl_runs")})
    assert "respons" not in volcado and RESPONS not in volcado


def test_zona_wfs_da_ubigeos():
    (lote,) = s13_senamhi.extraer(_ctx(_cliente()))
    assert lote.tabla == "fact_avisos_senamhi" and lote.clave == ["anio", "nro_aviso"]
    assert lote.filas
    for fila in lote.filas:
        ubigeos = json.loads(fila["ubigeos_json"])
        assert ubigeos and ubigeos == sorted(set(ubigeos))
        assert all(len(u) == 6 and u.isdigit() for u in ubigeos)


def test_la_zona_de_nivel_1_no_asigna_el_aviso_a_todo_el_pais():
    # El WFS real trae en cada mapa una zona "Nivel 1" (sin aviso) que cubre el resto del Perú.
    peru = {"type": "Polygon", "coordinates": [[[-82, -19], [-68, -19], [-68, 0.5], [-82, 0.5], [-82, -19]]]}
    nivel_1 = {"type": "Feature", "geometry": peru, "properties": {"nivel": "Nivel 1", "nro_mapa": 1}}
    con_nivel_1 = {**ZONA_CON_RESPONS, "features": [nivel_1, *ZONA_CON_RESPONS["features"]]}

    def wfs(req):
        mapa = req.url.params["viewparams"].split("_")[1]
        return httpx.Response(200, content=json.dumps(con_nivel_1 if mapa == "1" else ZONA_VACIA))

    (solo_aviso,) = s13_senamhi.extraer(_ctx(_cliente()))
    (con_resto,) = s13_senamhi.extraer(_ctx(_cliente(wfs=wfs)))
    esperado = {f["nro_aviso"]: f["ubigeos_json"] for f in solo_aviso.filas}
    assert {f["nro_aviso"]: f["ubigeos_json"] for f in con_resto.filas} == esperado
    assert all(len(json.loads(u)) < 1891 for u in esperado.values())


def test_un_mapa_con_solo_nivel_1_no_corta_los_mapas_siguientes():
    peru = {"type": "Polygon", "coordinates": [[[-82, -19], [-68, -19], [-68, 0.5], [-82, 0.5], [-82, -19]]]}
    solo_resto = {"type": "FeatureCollection",
                  "features": [{"type": "Feature", "geometry": peru, "properties": {"nivel": "Nivel 1"}}]}
    peticiones = []

    def wfs(req):
        peticiones.append(req)
        mapa = req.url.params["viewparams"].split("_")[1]
        cuerpo = {"1": solo_resto, "2": ZONA_CON_RESPONS}.get(mapa, ZONA_VACIA)
        return httpx.Response(200, content=json.dumps(cuerpo))

    (lote,) = s13_senamhi.extraer(_ctx(_cliente(wfs=wfs)))
    (referencia,) = s13_senamhi.extraer(_ctx(_cliente()))
    assert [f["ubigeos_json"] for f in lote.filas] == [f["ubigeos_json"] for f in referencia.filas]


def test_avisos_vigentes_y_emitidos_con_fechas_en_utc_y_nivel():
    (lote,) = s13_senamhi.extraer(_ctx(_cliente()))
    # Los "Emitido" ya están publicados y empiezan después: se guardan también, con su fecha de inicio.
    assert sorted(f["nro_aviso"] for f in lote.filas) == [525, 526, 529, 530, 531, 532, 533]
    fila = next(f for f in lote.filas if f["nro_aviso"] == 529)
    assert fila["anio"] == 2026 and fila["titulo"] == "PRECIPITACIONES EN LA COSTA NORTE Y SIERRA"
    assert fila["nivel"] == "NARANJA"  # misma etiqueta que daba la página antigua para el nivel 3
    # Las horas de la API son de Lima; la vigencia termina al cerrar el minuto 23:59.
    assert (fila["inicio_utc"], fila["fin_utc"]) == ("2026-12-21T05:00:00Z", "2026-12-24T04:59:59Z")
    assert {f["nivel"] for f in lote.filas if f["nro_aviso"] != 529} == {"ROJO"}
    assert {f["url"] for f in lote.filas} == {s13_senamhi.PAGINA_AVISOS}
    # Emisión más reciente: aviso 533, 22/12/2026 16:08 de Lima.
    assert lote.fecha_dato_utc == datetime(2026, 12, 22, 21, 8, tzinfo=timezone.utc)
    assert lote.columnas_sin_comparar == ("actualizado_utc",)


def test_avisos_cancelados_o_finalizados_no_se_guardan():
    lista = [_aviso(529), _aviso(533, cancelled=True), _aviso(532, status="Finalizado")]
    (lote,) = s13_senamhi.extraer(_ctx(_cliente(lista=(200, _lista(lista)))))
    assert [f["nro_aviso"] for f in lote.filas] == [529]


def test_nivel_desconocido_usa_el_nombre_de_la_api():
    lista = [_aviso(529, level={"code": 9, "name": "Nuevo"})]
    (lote,) = s13_senamhi.extraer(_ctx(_cliente(lista=(200, _lista(lista)))))
    assert lote.filas[0]["nivel"] == "Nuevo"


def test_pide_las_zonas_de_cada_mapa_hasta_el_primero_vacio():
    peticiones = []
    s13_senamhi.extraer(_ctx(_cliente(peticiones=peticiones)))
    consultas = sorted(p.url.params["viewparams"] for p in peticiones if p.url.host == "idesep.senamhi.gob.pe")
    assert consultas == sorted(f"qry:{n}_{m}_2026" for n in (525, 526, 529, 530, 531, 532, 533) for m in (1, 2))


def test_repetir_la_corrida_escribe_cero_filas():
    ctx = _ctx(_cliente())
    primera = run._ejecutar_paso("S13", s13_senamhi.extraer, ctx)
    segunda = run._ejecutar_paso("S13", s13_senamhi.extraer, _ctx(_cliente(), d1=ctx.d1))
    assert primera["escritas"] == 7 and primera["estado"] == "ok"
    assert segunda["escritas"] == 0 and segunda["escrituras_d1"] == 0 and segunda["estado"] == "ok"


def test_si_el_wfs_falla_se_conservan_las_zonas_anteriores():
    ctx = _ctx(_cliente())
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    antes = _filas(ctx.d1, "fact_avisos_senamhi")
    fallido = _ctx(_cliente(wfs=(503, "x")), d1=ctx.d1)
    res = run._ejecutar_paso("S13", s13_senamhi.extraer, fallido)
    assert res["estado"] == "ok" and res["escritas"] == 0 and "WFS" in res["error"]
    assert _filas(ctx.d1, "fact_avisos_senamhi") == antes


def test_si_el_wfs_falla_el_aviso_nuevo_se_guarda_sin_zonas():
    ctx = _ctx(_cliente(wfs=(503, "x")))
    res = run._ejecutar_paso("S13", s13_senamhi.extraer, ctx)
    assert res["estado"] == "ok" and res["escritas"] == 7
    assert {f["ubigeos_json"] for f in _filas(ctx.d1, "fact_avisos_senamhi")} == {None}


@pytest.mark.parametrize("cuerpo", [
    "", "<html>cambió</html>", json.dumps({"data": "x"}), json.dumps({**AVISOS, "status": False}),
    json.dumps([]), _lista([{k: v for k, v in _aviso(529).items() if k != "level"}]),
    _lista([_aviso(529, startDate="2026-12-21")]), _lista([_aviso(529, number="529")]),
    _lista([_aviso(529, emissionDate=None)]),
])
def test_lista_vacia_o_con_formato_cambiado_no_borra_nada(cuerpo):
    ctx = _ctx(_cliente())
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    antes = _filas(ctx.d1, "fact_avisos_senamhi")
    cambiado = _ctx(_cliente(lista=(200, cuerpo)), d1=ctx.d1)
    assert _paso(cambiado, "S13", s13_senamhi.extraer) == 0
    assert _corrida(ctx.d1, "S13")["estado"] == "sin_datos"
    assert _filas(ctx.d1, "fact_avisos_senamhi") == antes


@pytest.mark.parametrize("avisos", [[], [_aviso(529, cancelled=True)]])
def test_sin_avisos_vigentes_es_sin_datos(avisos):
    ctx = _ctx(_cliente(lista=(200, _lista(avisos))))
    (lote,) = s13_senamhi.extraer(ctx)
    assert lote.filas == [] and "vigentes" in lote.aviso
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    assert _corrida(ctx.d1, "S13")["estado"] == "sin_datos"


def test_lista_con_error_http_es_fallo_de_la_fuente():
    ctx = _ctx(_cliente(lista=(503, "x")))
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    assert _corrida(ctx.d1, "S13")["estado"] == "fallo_fuente"


# ---------------------------------------------------------------- S12 y S14 · pronóstico
def test_weatherapi_filas_por_hora_y_punto():
    lotes = pronostico.extraer_weatherapi(_ctx(_cliente()))
    assert len(lotes) == len(PUNTOS_PRONOSTICO) == 4
    assert {l.filas[0]["punto"] for l in lotes} == set(PUNTOS_PRONOSTICO)
    for lote in lotes:
        assert lote.fuente == "S12" and lote.tabla == "fact_pronostico_lluvia"
        assert lote.clave == ["fuente", "punto", "fecha_hora_utc"]
        assert lote.columnas_sin_comparar == ("actualizado_utc", "extraido_utc")
        assert lote.fecha_dato_utc == AHORA and lote.al_escribir is not None
    lluvia = next(l for l in lotes if l.filas[0]["punto"] == "Piura")
    assert lluvia.filas[0] == {"fuente": "S12", "punto": "Piura", "fecha_hora_utc": _iso(1796965200),
                               "precip_mm": 3.18, "prob_lluvia": 83.0, "extraido_utc": "2026-12-11T15:00:00Z"}
    assert len(lluvia.filas) == 3


def test_openweather_filas_con_probabilidad_en_porcentaje():
    lotes = pronostico.extraer_openweather(_ctx(_cliente()))
    assert len(lotes) == 4 and all(l.fuente == "S14" for l in lotes)
    piura = next(l for l in lotes if l.filas[0]["punto"] == "Piura")
    assert [f["fecha_hora_utc"] for f in piura.filas[:2]] == [_iso(1797001200), _iso(1797012000)]
    assert piura.filas[0]["precip_mm"] == 0.13 and piura.filas[0]["prob_lluvia"] == 20.0
    assert piura.filas[1]["precip_mm"] == 0.0 and piura.filas[1]["prob_lluvia"] == 0.0
    assert len(piura.filas) == 4 and all(f["extraido_utc"] == "2026-12-11T15:00:00Z" for f in piura.filas)


def test_cada_fuente_pide_los_cuatro_puntos_con_la_clave_en_la_consulta():
    peticiones = []
    ctx = _ctx(_cliente(peticiones=peticiones))
    pronostico.extraer_weatherapi(ctx)
    pronostico.extraer_openweather(ctx)
    wa = [p for p in peticiones if p.url.host == "api.weatherapi.com"]
    ow = [p for p in peticiones if p.url.host == "api.openweathermap.org"]
    assert {p.url.params["q"] for p in wa} == {f"{lat},{lon}" for lat, lon in PUNTOS_PRONOSTICO.values()}
    assert {(p.url.params["lat"], p.url.params["lon"]) for p in ow} == {(str(lat), str(lon)) for lat, lon in PUNTOS_PRONOSTICO.values()}
    assert all(p.url.params["key"] == CLAVE_FALSA for p in wa) and all(p.url.params["appid"] == CLAVE_FALSA for p in ow)


@pytest.mark.parametrize("fuente,extractor,variable", [
    ("S12", pronostico.extraer_weatherapi, "weatherapi"), ("S14", pronostico.extraer_openweather, "openweather"),
])
def test_pronostico_reemplaza_vigente(fuente, extractor, variable):
    ctx = _ctx(_cliente())
    assert _paso(ctx, fuente, extractor) == 0
    primera = {(f["punto"], f["fecha_hora_utc"]) for f in _filas(ctx.d1)}
    if fuente == "S12":
        nuevo = _con_horas_desplazadas(WEATHERAPI, 3600 * 2)
    else:
        nuevo = json.loads(json.dumps(OPENWEATHER))
        nuevo["list"] = nuevo["list"][2:]  # la segunda corrida ya no trae los dos primeros pasos
    segunda = _ctx(_cliente(**{variable: (200, nuevo)}), ahora=AHORA + timedelta(hours=6), d1=ctx.d1)
    assert _paso(segunda, fuente, extractor) == 0
    filas = _filas(ctx.d1)
    esperadas = {(l.filas[i]["punto"], l.filas[i]["fecha_hora_utc"])
                 for l in extractor(_ctx(_cliente(**{variable: (200, nuevo)}), ahora=AHORA + timedelta(hours=6)))
                 for i in range(len(l.filas))}
    assert {(f["punto"], f["fecha_hora_utc"]) for f in filas} == esperadas
    assert esperadas != primera and (primera - esperadas)
    assert {f["fuente"] for f in filas} == {fuente}


def test_pronostico_reemplaza_vigente_actualiza_los_valores_de_las_horas_repetidas():
    ctx = _ctx(_cliente())
    _paso(ctx, "S12", pronostico.extraer_weatherapi)
    nuevo = _con_horas_desplazadas(WEATHERAPI, 0)  # mismas horas, un mm más de lluvia
    segunda = _ctx(_cliente(weatherapi=(200, nuevo)), ahora=AHORA + timedelta(hours=6), d1=ctx.d1)
    _paso(segunda, "S12", pronostico.extraer_weatherapi)
    assert {round(f["precip_mm"], 2) for f in _filas(ctx.d1, donde="WHERE punto = 'Piura'")} == {4.18, 5.09, 4.48}


@pytest.mark.parametrize("fuente,extractor,variable,cuerpo", [
    ("S12", pronostico.extraer_weatherapi, "weatherapi", (200, "")),
    ("S12", pronostico.extraer_weatherapi, "weatherapi", (200, "{}")),
    ("S12", pronostico.extraer_weatherapi, "weatherapi", (200, {"forecast": {"forecastday": []}})),
    ("S12", pronostico.extraer_weatherapi, "weatherapi", (200, "<html>cambió</html>")),
    ("S14", pronostico.extraer_openweather, "openweather", (200, "")),
    ("S14", pronostico.extraer_openweather, "openweather", (200, {"list": [{"otra": 1}]})),
    ("S14", pronostico.extraer_openweather, "openweather", (200, "[]")),
])
def test_pronostico_vacio_no_borra(fuente, extractor, variable, cuerpo):
    ctx = _ctx(_cliente())
    assert _paso(ctx, fuente, extractor) == 0
    antes = _filas(ctx.d1)
    assert antes
    segunda = _ctx(_cliente(**{variable: cuerpo}), ahora=AHORA + timedelta(hours=6), d1=ctx.d1)
    assert _paso(segunda, fuente, extractor) == 0
    assert _corrida(ctx.d1, fuente)["estado"] == "sin_datos"
    assert _filas(ctx.d1) == antes


@pytest.mark.parametrize("fuente,extractor,variable", [
    ("S12", pronostico.extraer_weatherapi, "weatherapi"), ("S14", pronostico.extraer_openweather, "openweather"),
])
def test_pronostico_con_error_http_es_fallo_y_no_borra_lo_reciente(fuente, extractor, variable):
    ctx = _ctx(_cliente())
    assert _paso(ctx, fuente, extractor) == 0
    antes = _filas(ctx.d1)
    segunda = _ctx(_cliente(**{variable: (503, "x")}), ahora=AHORA + timedelta(hours=6), d1=ctx.d1)
    assert _paso(segunda, fuente, extractor) == 0
    assert _corrida(ctx.d1, fuente)["estado"] == "fallo_fuente"
    assert _filas(ctx.d1) == antes


def test_un_punto_caido_no_bloquea_a_los_demas():
    def manejar(req):
        if req.url.params["q"] == "-5.1945,-80.6328":
            return httpx.Response(500, content="x")
        return httpx.Response(200, content=json.dumps(WEATHERAPI))
    ctx = _ctx(_cliente(weatherapi=manejar))
    res = run._ejecutar_paso("S12", pronostico.extraer_weatherapi, ctx)
    assert res["estado"] == "ok" and res["escritas"] == 9 and "Piura" in res["error"]
    assert {f["punto"] for f in _filas(ctx.d1)} == set(PUNTOS_PRONOSTICO) - {"Piura"}


def test_repetir_la_corrida_escribe_y_borra_cero_filas():
    ctx = _ctx(_cliente())
    for fuente, extractor, filas in (("S12", pronostico.extraer_weatherapi, 12), ("S14", pronostico.extraer_openweather, 16)):
        primera = run._ejecutar_paso(fuente, extractor, ctx)
        segunda = run._ejecutar_paso(fuente, extractor, _ctx(_cliente(), d1=ctx.d1))
        assert primera["escritas"] == filas and primera["estado"] == "ok"
        assert segunda["escritas"] == 0 and segunda["escrituras_d1"] == 0 and segunda["estado"] == "ok"


# ---- límite de caché de WeatherAPI: el pronóstico de S12 no se conserva más de 24 horas
def _sembrar_mixto(d1):
    hace = lambda h: AHORA - timedelta(hours=h)  # noqa: E731
    _sembrar(d1, "S12", "Piura", "2026-12-10T10:00:00Z", hace(25))
    _sembrar(d1, "S12", "Lima", "2026-12-10T11:00:00Z", hace(30))
    _sembrar(d1, "S12", "Piura", "2026-12-11T20:00:00Z", hace(2))
    _sembrar(d1, "S14", "Piura", "2026-12-10T10:00:00Z", hace(25))


@pytest.mark.parametrize("cliente", [
    _cliente(weatherapi=(503, "x")),
    _cliente(weatherapi=(200, "{}")),
    _cliente(weatherapi=(200, {"forecast": {"forecastday": []}})),
])
def test_s12_borra_lo_de_mas_de_24_horas_aunque_la_descarga_falle(cliente):
    ctx = _ctx(cliente)
    _sembrar_mixto(ctx.d1)
    assert _paso(ctx, "S12", pronostico.extraer_weatherapi) == 0
    quedan = {(f["fuente"], f["punto"], f["fecha_hora_utc"]) for f in _filas(ctx.d1)}
    assert quedan == {("S12", "Piura", "2026-12-11T20:00:00Z"), ("S14", "Piura", "2026-12-10T10:00:00Z")}


def test_s12_cuenta_lo_que_borra_en_las_escrituras_de_d1():
    ctx = _ctx(_cliente(weatherapi=(503, "x")))
    _sembrar_mixto(ctx.d1)
    _paso(ctx, "S12", pronostico.extraer_weatherapi)
    assert _corrida(ctx.d1, "S12")["escrituras_d1"] == 2 * costo_por_fila("fact_pronostico_lluvia")


def test_s12_borra_lo_vencido_aunque_falte_la_clave(monkeypatch):
    monkeypatch.setattr(pronostico, "secreto", lambda nombre: None)
    ctx = _ctx(_cliente())
    _sembrar_mixto(ctx.d1)
    assert _paso(ctx, "S12", pronostico.extraer_weatherapi) == 0
    assert _corrida(ctx.d1, "S12")["estado"] == "fallo_fuente"
    assert len(_filas(ctx.d1, donde="WHERE fuente = 'S12'")) == 1


def test_s14_no_borra_por_antiguedad():
    ctx = _ctx(_cliente(openweather=(503, "x")))
    _sembrar_mixto(ctx.d1)
    assert _paso(ctx, "S14", pronostico.extraer_openweather) == 0
    assert len(_filas(ctx.d1)) == 4


def test_s12_con_descarga_buena_no_conserva_filas_de_mas_de_24_horas():
    ctx = _ctx(_cliente())
    _sembrar_mixto(ctx.d1)
    assert _paso(ctx, "S12", pronostico.extraer_weatherapi) == 0
    s12 = _filas(ctx.d1, donde="WHERE fuente = 'S12'")
    assert all(f["extraido_utc"] >= "2026-12-10T15:00:00Z" for f in s12) and len(s12) == 12


# ---- secretos
@pytest.mark.parametrize("fuente,extractor,variable,parametro", [
    ("S12", pronostico.extraer_weatherapi, "weatherapi", "key"),
    ("S14", pronostico.extraer_openweather, "openweather", "appid"),
])
@pytest.mark.parametrize("modo", ["red", "http"])
def test_error_de_la_fuente_llega_a_etl_runs_sin_la_clave(fuente, extractor, variable, parametro, modo, capsys):
    def manejar(req):
        if modo == "red":
            raise httpx.ConnectError(f"No se pudo conectar con {req.url}", request=req)
        return httpx.Response(401, content="x")
    ctx = _ctx(_cliente(**{variable: manejar}))
    assert _paso(ctx, fuente, extractor) == 0
    corrida = _corrida(ctx.d1, fuente)
    assert corrida["estado"] == "fallo_fuente"
    assert CLAVE_FALSA not in corrida["error"] and f"{parametro}=***" in corrida["error"]
    assert CLAVE_FALSA not in capsys.readouterr().out
    assert CLAVE_FALSA not in json.dumps({t: _filas(ctx.d1, t) for t in ("etl_runs", "source_health")})


# ---- grupo, salud, flujo de trabajo y semillas
def test_grupo_cada6h_corre_s12_y_s14_en_ese_orden():
    assert [n for n, _ in run.GRUPOS["cada6h"]] == ["S12", "S14"]
    ctx = _ctx(_cliente())
    assert run.ejecutar_grupo("cada6h", ctx) == 0
    estados = {f["fuente"]: f["estado"] for f in _filas(ctx.d1, "etl_runs")}
    assert estados == {"S12": "ok", "S14": "ok"}
    salud = {f["fuente"]: f for f in _filas(ctx.d1, "source_health")}
    assert all(s["estado"] == "ok" and s["desactualizada"] == 0 for s in salud.values())
    assert salud["S12"]["fecha_ultimo_dato_utc"] == "2026-12-11T15:00:00Z"


def test_s13_solo_corre_en_el_grupo_de_la_pc():
    """GitHub no llega a SENAMHI: S13 y S8 (que lee el PDF de SENAMHI) van en `senamhi_pc` y en ningún
    grupo de GitHub Actions."""
    assert [n for n, _ in run.GRUPOS["senamhi_pc"]] == ["S13", "S8"]
    for fuente in ("S13", "S8"):
        assert all(fuente not in [n for n, _ in pasos] for g, pasos in run.GRUPOS.items() if g != "senamhi_pc")
    ctx = _ctx(_cliente())
    # S8 se prueba en test_enso.py: este cliente simulado no tiene la API de ENFEN ni el PDF.
    assert run.ejecutar_grupo("senamhi_pc", ctx, pasos=run.GRUPOS["senamhi_pc"][:1]) == 0
    corrida = _corrida(ctx.d1, "S13")
    assert corrida["estado"] == "ok" and corrida["grupo"] == "senamhi_pc"
    for yml in (RAIZ / ".github" / "workflows").glob("*.yml"):
        assert "senamhi_pc" not in yml.read_text(encoding="utf-8")


def test_script_de_la_pc_corre_el_grupo_sin_claves_en_el_texto():
    texto = (RAIZ / "scripts" / "senamhi-pc.ps1").read_text(encoding="utf-8")
    assert "-m etl.run --grupo senamhi_pc" in texto
    # Solo el nombre: el valor vive en las variables de usuario de Windows.
    assert "GetEnvironmentVariable('PERU_RIESGO_PG_URL', 'User')" in texto
    # La base D1 se borró: sin PERU_RIESGO_PG_URL el script se detiene en vez de escribir en D1.
    assert "Falta la variable de usuario PERU_RIESGO_PG_URL; no se corre." in texto
    for secreto in ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"):
        assert secreto not in texto
    assert "cfat_" not in texto and "Bearer" not in texto and "postgresql://" not in texto


def test_workflow_cada6h():
    texto = (RAIZ / ".github" / "workflows" / "etl-cada6h.yml").read_text(encoding="utf-8")
    assert 'cron: "17 */6 * * *"' in texto and "python -m etl.run --grupo cada6h" in texto
    for secreto in ("DATABASE_URL", "WEATHERAPI_KEY", "OPENWEATHER_KEY"):
        assert f"{secreto}: ${{{{ secrets.{secreto} }}}}" in texto
    # La base es PostgreSQL: los secretos de Cloudflare D1 ya no van en el workflow.
    for secreto in ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"):
        assert secreto not in texto


def test_licencias_de_s12_y_s14_dicen_lo_que_exigen_los_terminos():
    por_fuente = {f["fuente"]: f["licencia"] for f in FUENTES}
    s12 = por_fuente["S12"]
    assert "nombre o logo" in s12 and "disclaimer" in s12 and "24 horas" in s12
    assert por_fuente["S14"] == ('ODbL (datos) y CC BY-SA 4.0 (servicios); atribución obligatoria: '
                                 '"Weather data provided by OpenWeather", enlace a https://openweathermap.org y logo')


# ---------------------------------------------------------------- formatos raros no ponen el paso en rojo
def _zona_con(geometria) -> tuple:
    return 200, {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": geometria, "properties": {}}]}


@pytest.mark.parametrize("geometria", [
    {"type": "TipoInexistente", "coordinates": [0, 0]},                                      # GeometryTypeError
    {"type": "Polygon"},                                                                      # KeyError
    {"type": "Polygon", "coordinates": "abc"},                                                # ValueError
    {"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]},                                   # ValueError (anillo corto)
    {"type": "Polygon", "coordinates": [1, 2, 3]},                                            # TypeError
    {"type": "Polygon", "coordinates": [[[0, 0], [float("nan"), 1], [1, 1], [0, 0]]]},        # GEOSException
    "texto",                                                                                  # AttributeError
])
@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_geometria_rara_del_wfs_no_pone_el_paso_en_rojo(geometria):
    ctx = _ctx(_cliente(wfs=_zona_con(geometria)))
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    corrida = _corrida(ctx.d1, "S13")
    assert corrida["estado"] == "ok" and "el WFS falló" in corrida["error"]
    assert all(f["ubigeos_json"] is None for f in _filas(ctx.d1, "fact_avisos_senamhi"))


def _weatherapi_con(cambio) -> dict:
    data = json.loads(json.dumps(WEATHERAPI))
    cambio(data["forecast"]["forecastday"])
    return data


@pytest.mark.parametrize("cambio", [
    lambda dias: dias[0]["hour"].__setitem__(0, "no soy una hora"),
    lambda dias: dias[0]["hour"][0].__setitem__("time_epoch", 10 ** 30),
    lambda dias: dias.__setitem__(0, "no soy un día"),
    lambda dias: dias[0].__setitem__("hour", 7),
])
def test_weatherapi_con_formato_raro_no_pone_el_paso_en_rojo(cambio):
    ctx = _ctx(_cliente(weatherapi=(200, _weatherapi_con(cambio))))
    assert _paso(ctx, "S12", pronostico.extraer_weatherapi) == 0
    assert _corrida(ctx.d1, "S12")["estado"] in ("ok", "sin_datos")


@pytest.mark.parametrize("cambio", [
    lambda d: d["list"].__setitem__(0, "no soy un paso"),
    lambda d: d["list"][0].__setitem__("dt", 10 ** 30),
    lambda d: d["list"][0].__setitem__("rain", ["lluvia"]),
    lambda d: d.__setitem__("list", 5),
])
def test_openweather_con_formato_raro_no_pone_el_paso_en_rojo(cambio):
    data = json.loads(json.dumps(OPENWEATHER))
    cambio(data)
    ctx = _ctx(_cliente(openweather=(200, data)))
    assert _paso(ctx, "S14", pronostico.extraer_openweather) == 0
    assert _corrida(ctx.d1, "S14")["estado"] in ("ok", "sin_datos")


# ---------------------------------------------------------------- una red caída no se insiste punto por punto (spec: no pasarse del timeout del job)
def _sin_red(peticiones):
    def manejar(req):
        peticiones.append(req)
        raise httpx.ConnectError("sin red")
    return manejar


def test_s13_con_el_wfs_caido_pide_un_solo_aviso_y_degrada_los_demas():
    peticiones = []
    ctx = _ctx(_cliente(wfs=_sin_red(peticiones)))
    assert len(s13_senamhi.extraer(_ctx(_cliente()))[0].filas) >= 2   # hay varios avisos vigentes
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    assert len({str(p.url) for p in peticiones}) == 1   # un solo mapa de un solo aviso (con sus reintentos)
    corrida = _corrida(ctx.d1, "S13")
    assert corrida["estado"] == "ok" and corrida["error"].count("queda sin zonas") >= 2
    assert all(f["ubigeos_json"] is None for f in _filas(ctx.d1, "fact_avisos_senamhi"))


def test_s13_un_http_de_error_del_wfs_si_sigue_con_los_demas_avisos():
    peticiones = []
    ctx = _ctx(_cliente(wfs=lambda req: (peticiones.append(req), httpx.Response(404))[1]))
    assert _paso(ctx, "S13", s13_senamhi.extraer) == 0
    assert len({str(p.url) for p in peticiones}) >= 2


@pytest.mark.parametrize("fuente,extractor,clave", [("S12", pronostico.extraer_weatherapi, "weatherapi"),
                                                    ("S14", pronostico.extraer_openweather, "openweather")])
def test_pronostico_con_la_red_caida_pide_un_solo_punto(fuente, extractor, clave):
    peticiones = []
    ctx = _ctx(_cliente(**{clave: _sin_red(peticiones)}))
    assert len(PUNTOS_PRONOSTICO) >= 2
    assert _paso(ctx, fuente, extractor) == 0
    assert len({str(p.url) for p in peticiones}) == 1
    assert _corrida(ctx.d1, fuente)["estado"] == "fallo_fuente"