"""Pruebas del ejecutor de grupos, el registro de corridas y la CLI."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from etl import run
from etl.common.contexto import Contexto
from etl.common.errores import DescuadreTotales, ErrorD1, FormatoCambiado, FuenteNoDisponible
from etl.common.logs import reiniciar_cache
from etl.common.lote import Lote
from etl.load import fabrica as fabrica_base
from etl.load.d1 import D1Local, ResultadoD1, aplicar_esquema
from etl.registro import actualizar_salud, registrar_corrida

AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)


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


@pytest.fixture
def ctx(d1):
    return Contexto(cliente=None, d1=d1, ahora_utc=AHORA)


@pytest.fixture
def grupo(monkeypatch):
    """Registra un grupo de prueba vacío y devuelve su lista de pasos."""
    pasos: list = []
    monkeypatch.setitem(run.GRUPOS, "prueba", pasos)
    return pasos


def _enso(valor=0.42, anio=2026, periodo="10", fecha=None):
    return Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"],
                [{"indice": "ICEN", "anio": anio, "periodo": periodo, "mes": 10, "valor": valor, "fuente": "S6"}],
                fecha_dato_utc=fecha)


def _corridas(d1):
    return d1.consultar("SELECT * FROM etl_runs ORDER BY inicio_utc, fuente").filas


def _salud(d1, fuente):
    filas = d1.consultar("SELECT * FROM source_health WHERE fuente = ?", [fuente]).filas
    return filas[0] if filas else None


def _n(d1, tabla="fact_clima_enso"):
    return d1.consultar(f"SELECT COUNT(*) AS n FROM {tabla}").filas[0]["n"]


def test_grupos_registrados():
    assert {"sismos", "cada6h", "diario", "semanal", "senamhi_pc"} <= set(run.GRUPOS)


def test_ok_escribe_y_registra(d1, ctx, grupo):
    fecha = AHORA - timedelta(hours=3)
    grupo.append(("S6", lambda c: [_enso(fecha=fecha)]))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _n(d1) == 1
    r = _corridas(d1)[0]
    assert (r["grupo"], r["fuente"], r["estado"], r["filas_leidas"], r["filas_escritas"]) == ("prueba", "S6", "ok", 1, 1)
    assert r["run_id"] and r["inicio_utc"] and r["fin_utc"] and r["error"] is None
    s = _salud(d1, "S6")
    assert s["estado"] == "ok" and s["ultimo_exito_utc"] and s["desactualizada"] == 0
    assert s["fecha_ultimo_dato_utc"] == "2026-12-11T12:00:00Z"


def test_repetir_corrida_no_escribe_filas_de_datos(d1, ctx, grupo):
    grupo.append(("S6", lambda c: [_enso()]))
    run.ejecutar_grupo("prueba", ctx)
    run.ejecutar_grupo("prueba", ctx)
    escritas = [r["filas_escritas"] for r in _corridas(d1)]
    assert sorted(escritas) == [0, 1]


def test_fuente_caida_no_borra_y_sale_0(d1, ctx, grupo):
    from etl.load.d1 import upsert
    upsert(d1, _enso())

    def cae(c):
        raise FuenteNoDisponible("sin respuesta")

    grupo.append(("S6", cae))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _n(d1) == 1
    r = _corridas(d1)[0]
    assert r["estado"] == "fallo_fuente" and r["filas_escritas"] == 0
    assert _salud(d1, "S6")["ultimo_exito_utc"] is None


def test_formato_cambiado_es_fallo_fuente_y_sale_0(d1, ctx, grupo):
    def cambia(c):
        raise FormatoCambiado("columnas distintas")

    grupo.append(("S6", cambia))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _corridas(d1)[0]["estado"] == "fallo_fuente" and _n(d1) == 0


def test_lote_vacio_es_sin_datos(d1, ctx, grupo):
    grupo.append(("S6", lambda c: [Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"], [])]))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _corridas(d1)[0]["estado"] == "sin_datos"
    s = _salud(d1, "S6")
    assert s["ultimo_exito_utc"] is None and s["ultimo_intento_utc"] == "2026-12-11T15:00:00Z"


def test_sin_lotes_es_sin_datos(d1, ctx, grupo):
    grupo.append(("S6", lambda c: []))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _corridas(d1)[0]["estado"] == "sin_datos"


def test_sin_datos_conserva_exito_previo(d1, ctx, grupo):
    grupo.append(("S6", lambda c: [_enso(fecha=AHORA - timedelta(days=1))]))
    run.ejecutar_grupo("prueba", ctx)
    previo = _salud(d1, "S6")["ultimo_exito_utc"]
    grupo[:] = [("S6", lambda c: [])]
    run.ejecutar_grupo("prueba", Contexto(None, d1, AHORA + timedelta(hours=6)))
    s = _salud(d1, "S6")
    assert s["ultimo_exito_utc"] == previo and s["estado"] != "ok"
    assert s["fecha_ultimo_dato_utc"] == "2026-12-10T15:00:00Z"


def test_descuadre_sale_1_y_no_escribe(d1, ctx, grupo):
    def descuadra(c):
        raise DescuadreTotales("totales distintos")

    grupo.append(("S6", descuadra))
    assert run.ejecutar_grupo("prueba", ctx) == 1
    assert _n(d1) == 0
    assert _corridas(d1)[0]["estado"] == "descuadre"
    assert _salud(d1, "S6")["ultimo_exito_utc"] is None


def test_excepcion_no_prevista_es_error_y_sale_1(d1, ctx, grupo):
    def rompe(c):
        raise KeyError("x")

    grupo.append(("S6", rompe))
    assert run.ejecutar_grupo("prueba", ctx) == 1
    assert _corridas(d1)[0]["estado"] == "error"


class D1FallaEnSegundoTrozo:
    """Envuelve una D1 y lanza ErrorD1 en la segunda llamada a la tabla del lote."""

    def __init__(self, base, tabla):
        self._base, self._tabla, self.llamadas = base, tabla, 0

    def consultar(self, sql, params=None):
        if f"INSERT INTO {self._tabla} " in sql:
            self.llamadas += 1
            if self.llamadas == 2:
                raise ErrorD1("D1 respondió con error (HTTP 500)")
        return self._base.consultar(sql, params)


def test_error_d1_a_mitad_sale_1(d1, grupo):
    espia = D1FallaEnSegundoTrozo(d1, "fact_clima_enso")
    # 6 columnas -> 16 filas por trozo; 40 filas obligan a más de un trozo.
    filas = [{"indice": "ICEN", "anio": 2000 + i, "periodo": "10", "mes": 10, "valor": float(i), "fuente": "S6"}
             for i in range(40)]
    grupo.append(("S6", lambda c: [Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"], filas)]))
    assert run.ejecutar_grupo("prueba", Contexto(None, espia, AHORA)) == 1
    assert espia.llamadas == 2
    r = _corridas(d1)[0]
    assert r["estado"] == "error" and r["filas_leidas"] == 40
    assert _salud(d1, "S6")["ultimo_exito_utc"] is None


def test_error_oculta_clave(monkeypatch, d1, ctx, grupo):
    monkeypatch.setenv("WEATHERAPI_KEY", "ABC123")

    def cae(c):
        raise httpx.ConnectError("https://api.weatherapi.com/v1/forecast.json?key=ABC123")

    grupo.append(("S13", cae))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    r = _corridas(d1)[0]
    assert r["estado"] == "fallo_fuente"
    assert "ABC123" not in r["error"] and "key=***" in r["error"]


def test_error_de_red_de_la_fuente_es_fallo_fuente_y_sale_0(d1, ctx, grupo):
    def cae(c):
        raise httpx.ReadTimeout("tiempo agotado")

    grupo.append(("S13", cae))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _corridas(d1)[0]["estado"] == "fallo_fuente"


def test_error_d1_del_extractor_sigue_siendo_error_y_sale_1(d1, ctx, grupo):
    def cae(c):
        raise ErrorD1("D1 caída")

    grupo.append(("S13", cae))
    assert run.ejecutar_grupo("prueba", ctx) == 1
    assert _corridas(d1)[0]["estado"] == "error"


def test_error_se_corta_a_500(d1, ctx, grupo):
    def larga(c):
        raise FuenteNoDisponible("x" * 2000)

    grupo.append(("S6", larga))
    run.ejecutar_grupo("prueba", ctx)
    assert len(_corridas(d1)[0]["error"]) == 500


def test_una_fuente_caida_no_frena_al_grupo(d1, ctx, grupo):
    def cae(c):
        raise FuenteNoDisponible("sin respuesta")

    grupo.append(("S1", cae))
    grupo.append(("S6", lambda c: [_enso()]))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert _n(d1) == 1
    estados = {r["fuente"]: r["estado"] for r in _corridas(d1)}
    assert estados == {"S1": "fallo_fuente", "S6": "ok"}


def test_una_fuente_con_error_tampoco_frena_al_grupo_pero_sale_1(d1, ctx, grupo):
    def descuadra(c):
        raise DescuadreTotales("x")

    grupo.append(("S1", descuadra))
    grupo.append(("S6", lambda c: [_enso()]))
    assert run.ejecutar_grupo("prueba", ctx) == 1
    assert _n(d1) == 1


def test_avisos_se_juntan_en_error_con_estado_ok(d1, ctx, grupo):
    a, b = _enso(), _enso(anio=2025)
    a.aviso, b.aviso = "primer aviso", "segundo aviso"
    grupo.append(("S6", lambda c: [a, b]))
    run.ejecutar_grupo("prueba", ctx)
    r = _corridas(d1)[0]
    assert r["estado"] == "ok" and "primer aviso" in r["error"] and "segundo aviso" in r["error"]


def test_al_escribir_se_llama_tras_escribir_lote_con_filas(d1, ctx, grupo):
    vistas = []
    con_filas = _enso()
    con_filas.al_escribir = lambda base: vistas.append(("con", _n(base)))
    vacio = Lote("S6", "fact_clima_enso", ["indice", "anio", "periodo"], [])
    vacio.al_escribir = lambda base: vistas.append(("vacio", 0))
    grupo.append(("S6", lambda c: [con_filas, vacio]))
    assert run.ejecutar_grupo("prueba", ctx) == 0
    assert vistas == [("con", 1)]


def test_al_escribir_que_falla_es_error_d1(d1, ctx, grupo):
    lote = _enso()

    def falla(base):
        raise RuntimeError("no se pudo")

    lote.al_escribir = falla
    grupo.append(("S6", lambda c: [lote]))
    assert run.ejecutar_grupo("prueba", ctx) == 1
    r = _corridas(d1)[0]
    assert r["estado"] == "error"
    assert _salud(d1, "S6")["ultimo_exito_utc"] is None


def test_fecha_dato_es_la_mas_reciente_de_los_lotes(d1, ctx, grupo):
    viejo = _enso(fecha=AHORA - timedelta(days=5))
    nuevo = _enso(anio=2025, fecha=AHORA - timedelta(days=1))
    sin = _enso(anio=2024)
    grupo.append(("S6", lambda c: [viejo, sin, nuevo]))
    run.ejecutar_grupo("prueba", ctx)
    assert _salud(d1, "S6")["fecha_ultimo_dato_utc"] == "2026-12-10T15:00:00Z"


def test_desactualizada_s16(d1, ctx, grupo):
    grupo.append(("S16", lambda c: [_enso(fecha=AHORA - timedelta(days=10))]))
    run.ejecutar_grupo("prueba", ctx)
    assert _salud(d1, "S16")["desactualizada"] == 1


def test_umbrales_por_fuente(d1):
    hace = AHORA - timedelta(days=8)
    actualizar_salud(d1, "S16", True, AHORA, hace)      # umbral 7 -> desactualizada
    actualizar_salud(d1, "S6", True, AHORA, hace)       # umbral 105 -> vigente
    actualizar_salud(d1, "S1", True, AHORA, hace)       # umbral 14 -> vigente
    actualizar_salud(d1, "S4b", True, AHORA, hace)      # umbral 45 -> vigente
    actualizar_salud(d1, "SX", True, AHORA, AHORA - timedelta(days=1))  # fuente sin umbral: 2 días
    assert [_salud(d1, f)["desactualizada"] for f in ("S16", "S6", "S1", "S4b", "SX")] == [1, 0, 0, 0, 0]
    actualizar_salud(d1, "S1", True, AHORA, AHORA - timedelta(days=15))  # más que el hueco más largo de USGS
    assert _salud(d1, "S1")["desactualizada"] == 1


def test_registrar_corrida_escribe_fila(d1):
    registrar_corrida(d1, {"run_id": "r1", "grupo": "g", "fuente": "S6", "inicio_utc": "a", "fin_utc": "b",
                           "filas_leidas": 2, "filas_escritas": 1, "estado": "ok", "error": None})
    assert _corridas(d1)[0]["run_id"] == "r1"


class D1CaidaEnRegistro:
    """Falla al escribir etl_runs o source_health, pero deja escribir datos."""

    def __init__(self, base, tabla):
        self._base, self._tabla = base, tabla

    def consultar(self, sql, params=None):
        if self._tabla in sql and ("INSERT" in sql):
            raise ErrorD1("D1 caída")
        return self._base.consultar(sql, params)


@pytest.mark.parametrize("tabla", ["etl_runs", "source_health"])
def test_falla_el_registro_sale_1_sin_excepcion(d1, grupo, capsys, tabla):
    grupo.append(("S6", lambda c: [_enso()]))
    assert run.ejecutar_grupo("prueba", Contexto(None, D1CaidaEnRegistro(d1, tabla), AHORA)) == 1
    assert "registro_corrida_fallido" in capsys.readouterr().out


# --- CLI ---

SECRETOS = {"CLOUDFLARE_ACCOUNT_ID": "cuenta-falsa", "D1_DATABASE_ID": "base-falsa", "CLOUDFLARE_API_TOKEN": "tok-XYZ"}


def test_cli_grupo_desconocido_sale_2(monkeypatch, capsys):
    monkeypatch.setattr(run, "secreto", SECRETOS.get)
    assert run.main(["--grupo", "no_existe"]) == 2
    assert "no_existe" in capsys.readouterr().err


@pytest.mark.parametrize("falta", sorted(SECRETOS))
def test_cli_secreto_faltante_sale_2_y_nombra_variable(monkeypatch, capsys, falta):
    monkeypatch.setattr(run, "secreto", {k: v for k, v in SECRETOS.items() if k != falta}.get)
    assert run.main(["--grupo", "sismos"]) == 2
    salida = capsys.readouterr()
    assert falta in salida.err
    assert not any(v in salida.err + salida.out for v in SECRETOS.values())


def test_cli_aplica_esquema_sin_sembrar_y_ejecuta(monkeypatch, grupo):
    vistas = []

    class FalsoD1Rest(D1Local):
        def __init__(self, cuenta, base, token, cliente, **kw):
            super().__init__()
            vistas.append((cuenta, base, token))

    creada = {}

    def fabrica(*a, **kw):
        creada["d1"] = FalsoD1Rest(*a, **kw)
        return creada["d1"]

    monkeypatch.setattr(run, "secreto", SECRETOS.get)
    monkeypatch.setattr(fabrica_base, "D1Rest", fabrica)
    monkeypatch.setattr(run, "crear_cliente", lambda: httpx.Client(transport=httpx.MockTransport(lambda r: None)))
    grupo.append(("S6", lambda c: [_enso()]))
    assert run.main(["--grupo", "prueba"]) == 0
    assert vistas == [("cuenta-falsa", "base-falsa", "tok-XYZ")]
    d1 = creada["d1"]
    assert d1.consultar("SELECT COUNT(*) AS n FROM dim_nivel_alerta").filas == [{"n": 0}]
    assert d1.consultar("SELECT estado FROM etl_runs").filas == [{"estado": "ok"}]


def test_fuentes_de_carga_unica_no_vencen(d1):
    hace = AHORA - timedelta(days=400)
    actualizar_salud(d1, "S3", True, AHORA, hace)
    actualizar_salud(d1, "S1", True, AHORA, hace)
    assert [_salud(d1, f)["desactualizada"] for f in ("S3", "S1")] == [0, 1]
