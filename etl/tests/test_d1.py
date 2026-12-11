"""Pruebas del cliente D1, el esquema, la escritura mínima (upsert) y las semillas."""
from __future__ import annotations

import httpx
import pytest

from etl.common.errores import ErrorD1
from etl.common.logs import reiniciar_cache
from etl.common.lote import Lote
from etl.load.d1 import D1Local, D1Rest, ResultadoD1, aplicar_esquema, upsert
from etl.load.semillas import sembrar


@pytest.fixture(autouse=True)
def _sin_cache():
    reiniciar_cache()
    yield
    reiniciar_cache()


@pytest.fixture
def d1():
    base = D1Local()
    aplicar_esquema(base)
    return base


class D1Espia:
    """Registra las consultas y devuelve un cambio por fila insertada."""

    def __init__(self):
        self.llamadas: list[tuple[str, list]] = []

    def consultar(self, sql, params=None):
        params = params or []
        self.llamadas.append((sql, params))
        return ResultadoD1(filas=[], cambios=sql.count("(?") if "VALUES" in sql else 0)


def _lote_enso(valor=0.42):
    return Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"],
                [{"indice": "ICEN", "anio": 2026, "periodo": "10", "mes": 10, "valor": valor, "fuente": "S6"}])


def test_upsert_inserta_y_repetir_no_escribe(d1):
    lote = _lote_enso()
    assert upsert(d1, lote) == 1
    assert upsert(d1, lote) == 0


def test_upsert_actualiza_solo_si_cambia(d1):
    upsert(d1, _lote_enso(0.42))
    assert upsert(d1, _lote_enso(0.55)) == 1
    assert d1.consultar("SELECT valor FROM fact_clima_enso").filas == [{"valor": 0.55}]


def test_upsert_ignora_columnas_sin_comparar(d1):
    fila = {"event_id": "us1", "fecha_utc": "2026-12-10T10:00:00Z", "lat": -12.0, "lon": -77.0,
            "prof_km": 30.0, "mag": 5.1, "mag_tipo": "mww", "lugar": "Lima", "estado": "reviewed",
            "url": "https://x.org/e", "actualizado_utc": "2026-12-10T10:05:00Z"}
    mk = lambda f: Lote("S1", "stg_sismos_usgs", ["event_id"], [f])
    assert upsert(d1, mk(fila)) == 1
    assert upsert(d1, mk({**fila, "actualizado_utc": "2026-12-11T00:00:00Z"})) == 0
    assert upsert(d1, mk({**fila, "mag": 5.3})) == 1


def _actualizado(d1):
    return d1.consultar("SELECT mag, actualizado_utc FROM stg_sismos_usgs").filas[0]


def test_upsert_renueva_columnas_sin_comparar_solo_cuando_la_fila_cambia(d1):
    fila = {"event_id": "us1", "fecha_utc": "2026-12-10T10:00:00Z", "lat": -12.0, "lon": -77.0, "mag": 5.1,
            "actualizado_utc": "2026-12-10T10:05:00Z"}
    mk = lambda f: Lote("S1", "stg_sismos_usgs", ["event_id"], [f])
    upsert(d1, mk(fila))
    # (b) sin cambios y con otro `actualizado_utc`: 0 escritas y se conserva el viejo
    assert upsert(d1, mk({**fila, "actualizado_utc": "2026-12-11T00:00:00Z"})) == 0
    assert _actualizado(d1) == {"mag": 5.1, "actualizado_utc": "2026-12-10T10:05:00Z"}
    # (a) cambia `mag`: recibe el `actualizado_utc` nuevo
    assert upsert(d1, mk({**fila, "mag": 5.3, "actualizado_utc": "2026-12-12T00:00:00Z"})) == 1
    assert _actualizado(d1) == {"mag": 5.3, "actualizado_utc": "2026-12-12T00:00:00Z"}


def test_upsert_parte_en_trozos_de_100_parametros():
    espia = D1Espia()
    filas = [{"a": i, "b": i, "c": i, "d": i, "e": i, "f": i} for i in range(300)]
    lote = Lote("X", "t", ["a"], filas)
    assert upsert(espia, lote) == 300
    assert all(len(p) <= 100 for _, p in espia.llamadas)
    assert len(espia.llamadas) == 300 // (100 // 6) + (1 if 300 % (100 // 6) else 0)


def test_upsert_con_muchas_columnas_usa_al_menos_una_fila():
    espia = D1Espia()
    fila = {f"c{i}": i for i in range(120)}
    assert upsert(espia, Lote("X", "t", ["c0"], [fila])) == 1
    assert len(espia.llamadas) == 1


def test_upsert_lote_vacio_no_llama():
    espia = D1Espia()
    assert upsert(espia, Lote("X", "t", ["a"], [])) == 0
    assert espia.llamadas == []


def test_upsert_clave_compuesta_y_columnas_union():
    espia = D1Espia()
    lote = Lote("X", "t", ["a", "b"], [{"a": 1, "b": 2, "z": 3}, {"a": 4, "b": 5, "m": 6}])
    upsert(espia, lote)
    sql, params = espia.llamadas[0]
    assert "(a, b, m, z)" in sql and "ON CONFLICT (a, b)" in sql
    assert params == [1, 2, None, 3, 4, 5, 6, None]
    assert "t.m IS DISTINCT FROM excluded.m" in sql   # válido en PostgreSQL y en SQLite 3.39+


def test_upsert_todo_clave_o_sin_comparar_usa_do_nothing():
    espia = D1Espia()
    lote = Lote("X", "t", ["a"], [{"a": 1, "actualizado_utc": "x"}])
    upsert(espia, lote)
    assert "DO NOTHING" in espia.llamadas[0][0]


def test_d1local_cambios_cuentan_filas(d1):
    r = d1.consultar("INSERT INTO dim_fuente (fuente, nombre) VALUES (?, ?), (?, ?)", ["A", "a", "B", "b"])
    assert r.cambios == 2
    assert d1.consultar("SELECT fuente FROM dim_fuente ORDER BY fuente").filas == [{"fuente": "A"}, {"fuente": "B"}]


def test_aplicar_esquema_no_escribe_filas_y_es_repetible(d1):
    aplicar_esquema(d1)
    for tabla in ("dim_nivel_alerta", "dim_fuente", "dim_tiempo", "fact_sismos"):
        assert d1.consultar(f"SELECT COUNT(*) AS n FROM {tabla}").filas == [{"n": 0}]


def _rest(handler):
    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    return D1Rest("cuenta-falsa", "base-falsa", "tok-XYZ", cliente)


def test_d1rest_error_lanza_y_oculta_token(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-XYZ")

    def handler(request):
        return httpx.Response(200, json={"success": False, "result": [], "messages": [],
                                         "errors": [{"code": 7500, "message": "token tok-XYZ inválido"}]})

    with pytest.raises(ErrorD1) as e:
        _rest(handler).consultar("SELECT 1")
    assert "tok-XYZ" not in str(e.value)


def test_d1rest_http_no_2xx_lanza_error(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-XYZ")

    def handler(request):
        return httpx.Response(400, json={"success": False, "errors": [{"message": "bad tok-XYZ"}]})

    with pytest.raises(ErrorD1) as e:
        _rest(handler).consultar("SELEC 1")
    assert "tok-XYZ" not in str(e.value)


def test_d1rest_envia_peticion_y_lee_resultado():
    vistas = []

    def handler(request):
        vistas.append(request)
        return httpx.Response(200, json={"success": True, "errors": [], "messages": [], "result": [
            {"success": True, "meta": {"changes": 3}, "results": [{"x": 1}]}]})

    r = _rest(handler).consultar("SELECT ?", [1])
    assert r == ResultadoD1(filas=[{"x": 1}], cambios=3, escrituras=3)
    p = vistas[0]
    assert p.method == "POST"
    assert str(p.url) == "https://api.cloudflare.com/client/v4/accounts/cuenta-falsa/d1/database/base-falsa/query"
    assert p.headers["Authorization"] == "Bearer tok-XYZ"
    import json
    assert json.loads(p.content) == {"sql": "SELECT ?", "params": [1]}


def test_d1rest_error_de_red_oculta_token(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-XYZ")

    def handler(request):
        raise httpx.ConnectError("fallo con tok-XYZ")

    with pytest.raises(ErrorD1) as e:
        _rest(handler).consultar("SELECT 1")
    assert "tok-XYZ" not in str(e.value)


def test_sembrar_niveles_alerta(d1):
    sembrar(d1)
    filas = {f["nivel"]: f for f in d1.consultar("SELECT * FROM dim_nivel_alerta").filas}
    assert filas["verde"]["mag_min"] == 0 and filas["verde"]["mag_max"] == 4.5
    assert filas["amarillo"]["mag_min"] == 4.5 and filas["amarillo"]["mag_max"] == 6.0
    assert filas["rojo"]["mag_min"] == 6.0 and filas["rojo"]["mag_max"] is None
    assert all(f["nota"] == "referencial, no oficial del IGP" for f in filas.values())


def test_sembrar_dim_fuente_y_tiempo(d1):
    sembrar(d1)
    fuentes = {f["fuente"] for f in d1.consultar("SELECT fuente FROM dim_fuente").filas}
    assert {"S1", "S2", "S3", "S6", "S7", "S8", "S12", "S13", "S14", "S15", "S16"} <= fuentes
    t = d1.consultar("SELECT MIN(fecha) AS a, MAX(fecha) AS b, COUNT(*) AS n FROM dim_tiempo").filas[0]
    assert t == {"a": "1960-01-01", "b": "2030-12-31", "n": 25933}
    assert d1.consultar("SELECT semana_iso, dia_semana FROM dim_tiempo WHERE fecha = '2026-12-11'").filas == [
        {"semana_iso": 50, "dia_semana": 5}]
    assert d1.consultar("SELECT COUNT(*) AS n FROM dim_nivel_riesgo").filas == [{"n": 0}]


def test_sembrar_repetido_escribe_cero_filas(d1):
    sembrar(d1)
    antes = d1._conn.total_changes
    sembrar(d1)
    assert d1._conn.total_changes == antes


def test_sembrar_no_expone_secretos_ni_rutas(d1):
    sembrar(d1)
    texto = str(d1.consultar("SELECT * FROM dim_fuente").filas)
    assert "key=" not in texto and "C:\\" not in texto


def _rest_con_espera(handler, esperas):
    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    return D1Rest("cuenta-falsa", "base-falsa", "tok-XYZ", cliente, espera=esperas.append)


_OK = {"success": True, "errors": [], "messages": [], "result": [
    {"success": True, "meta": {"changes": 1}, "results": []}]}


def test_d1rest_reintenta_ante_429_y_luego_funciona():
    llamadas, esperas = [], []

    def handler(request):
        llamadas.append(1)
        if len(llamadas) == 1:
            return httpx.Response(429, json={"success": False, "errors": [{"message": "demasiadas"}]})
        return httpx.Response(200, json=_OK)

    r = _rest_con_espera(handler, esperas).consultar("SELECT 1")
    assert r.cambios == 1 and len(llamadas) == 2 and esperas == [1]


def test_d1rest_reintenta_ante_5xx_y_codigo_7429():
    llamadas, esperas = [], []

    def handler(request):
        llamadas.append(1)
        if len(llamadas) == 1:
            return httpx.Response(503, text="no disponible")
        if len(llamadas) == 2:
            return httpx.Response(200, json={"success": False, "errors": [{"code": 7429, "message": "límite"}]})
        return httpx.Response(200, json=_OK)

    assert _rest_con_espera(handler, esperas).consultar("SELECT 1").cambios == 1
    assert len(llamadas) == 3 and esperas == [1, 2]


def test_d1rest_tres_fallos_seguidos_lanzan_error_sin_token(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok-XYZ")
    llamadas, esperas = [], []

    def handler(request):
        llamadas.append(1)
        raise httpx.ConnectError("fallo con tok-XYZ")

    with pytest.raises(ErrorD1) as e:
        _rest_con_espera(handler, esperas).consultar("SELECT 1")
    assert len(llamadas) == 3 and esperas == [1, 2]
    assert "tok-XYZ" not in str(e.value)


def test_d1rest_tres_429_seguidos_lanzan_error():
    llamadas, esperas = [], []

    def handler(request):
        llamadas.append(1)
        return httpx.Response(429, json={"success": False, "errors": [{"message": "demasiadas"}]})

    with pytest.raises(ErrorD1):
        _rest_con_espera(handler, esperas).consultar("SELECT 1")
    assert len(llamadas) == 3


def test_d1rest_400_no_se_reintenta():
    llamadas, esperas = [], []

    def handler(request):
        llamadas.append(1)
        return httpx.Response(400, json={"success": False, "errors": [{"message": "sql malo"}]})

    with pytest.raises(ErrorD1):
        _rest_con_espera(handler, esperas).consultar("SELEC 1")
    assert len(llamadas) == 1 and esperas == []


def _filas_sismo(n: int, tabla: str) -> Lote:
    if tabla == "fact_sismos":
        return Lote("t", tabla, ["sismo_id"], [{"sismo_id": f"s{i}", "mag": 5.0} for i in range(n)])
    return Lote("t", tabla, ["codigo"], [{"codigo": f"c{i}", "mag": 5.0} for i in range(n)])


def test_d1local_informa_las_escrituras_reales_con_los_indices(d1):
    resultado = d1.consultar("INSERT INTO fact_sismos (sismo_id, mag) VALUES (?, ?), (?, ?)", ["a", 1.0, "b", 2.0])
    assert (resultado.cambios, resultado.escrituras) == (2, 6)   # fila + autoíndice de la clave + idx de fecha
    assert d1.escrituras_d1 == 6
    resultado = d1.consultar("INSERT INTO stg_sismos_catalogo (codigo, mag) VALUES (?, ?)", ["a", 1.0])
    assert (resultado.cambios, resultado.escrituras) == (1, 2)   # fila + autoíndice de la clave
    assert d1.escrituras_d1 == 8
    assert d1.consultar("SELECT 1").escrituras == 0


@pytest.mark.parametrize("tabla,por_fila", [("fact_sismos", 3), ("stg_sismos_catalogo", 2)])
def test_upsert_de_n_filas_nuevas_cuesta_n_por_escrituras_por_fila(d1, tabla, por_fila):
    n = 12
    assert upsert(d1, _filas_sismo(n, tabla)) == n   # upsert sigue devolviendo los cambios
    assert d1.escrituras_d1 == n * por_fila
    assert upsert(d1, _filas_sismo(n, tabla)) == 0
    assert d1.escrituras_d1 == n * por_fila          # repetir no escribe


def test_costo_por_fila_cuenta_el_autoindice_de_la_clave_pero_no_el_rowid():
    from etl.load.d1 import costo_por_fila
    assert (costo_por_fila("fact_sismos"), costo_por_fila("stg_sismos_catalogo"), costo_por_fila("fact_clima_enso")) == (3, 2, 2)
    assert costo_por_fila("no_existe") == 1


def test_d1rest_usa_rows_written_de_la_respuesta_y_si_falta_estima_con_los_indices():
    def con(meta):
        def handler(request):
            return httpx.Response(200, json={"success": True, "errors": [], "messages": [], "result": [
                {"success": True, "meta": meta, "results": []}]})
        return handler

    sql = "INSERT INTO fact_sismos (sismo_id) VALUES (?), (?)"
    d1rest = _rest(con({"changes": 2, "rows_written": 11}))
    assert d1rest.consultar(sql, ["a", "b"]).escrituras == 11 and d1rest.escrituras_d1 == 11
    sin_dato = _rest(con({"changes": 2}))
    assert sin_dato.consultar(sql, ["a", "b"]).escrituras == 6   # estimación: 2 x 3, no solo los cambios
