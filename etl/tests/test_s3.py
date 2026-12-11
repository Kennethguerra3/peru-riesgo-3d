"""Pruebas del catálogo histórico del IGP (S3) y de las cargas únicas. No salen a la red."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from etl import cargas_unicas, run
from etl.cargas_unicas import CUPO_DIARIO, cupo_del_dia, ejecutar_carga
from etl.common.contexto import Contexto
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import reiniciar_cache
from etl.fase0_puente import dkan
from etl.load.d1 import D1Local, aplicar_esquema
from etl.sources import s3_catalogo, sismos
from etl.sources.s3_catalogo import a_sismo_fuente_catalogo, descargar_catalogo, filas_catalogo

FIXTURES = Path(__file__).resolve().parents[2] / "fase0" / "tests" / "fixtures"
CSV = (FIXTURES / "igp_catalogo_fragmento.csv").read_bytes()
AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
URL_CSV = "https://www.datosabiertos.gob.pe/archivo/catalogo.csv"


@pytest.fixture(autouse=True)
def _limpiar():
    reiniciar_cache()
    dkan._cache_lista.clear()  # package_list guarda su resultado en un caché del módulo
    yield
    reiniciar_cache()
    dkan._cache_lista.clear()


def _cliente(csv: bytes = CSV, peticiones: list | None = None) -> httpx.Client:
    """Cliente con la plataforma de datos abiertos simulada (lista, ficha del dataset y CSV)."""
    def manejar(req: httpx.Request) -> httpx.Response:
        if peticiones is not None:
            peticiones.append(str(req.url))
        ruta = req.url.path
        if ruta.endswith("/package_list"):
            return httpx.Response(200, json={"result": ["otro-dataset", "catalogo-sismico-igp"]})
        if ruta.endswith("/package_show"):
            recursos = [{"id": "r1", "format": "PDF", "url": "https://www.datosabiertos.gob.pe/archivo/nota.pdf"},
                        {"id": "r2", "format": "CSV", "url": URL_CSV}]
            return httpx.Response(200, json={"result": [{"id": "d1", "name": "catalogo-sismico-igp",
                                                          "title": "Catálogo sísmico", "resources": recursos}]})
        if str(req.url) == URL_CSV:
            return httpx.Response(200, content=csv)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


def _ctx(csv: bytes = CSV, ahora: datetime = AHORA) -> Contexto:
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    return Contexto(cliente=_cliente(csv), d1=d1, ahora_utc=ahora)


def _n(d1, tabla: str) -> int:
    return d1.consultar(f"SELECT COUNT(*) AS n FROM {tabla}").filas[0]["n"]


def _corrida(d1, fuente: str) -> dict:
    return d1.consultar("SELECT * FROM etl_runs WHERE grupo = 'carga_unica' AND fuente = ? ORDER BY rowid DESC",
                        [fuente]).filas[0]


# ---------------------------------------------------------------- lectura del CSV
def test_filas_catalogo_claves_unicas_fechas_utc_y_magnitudes_numericas():
    filas = filas_catalogo(CSV)
    assert len(filas) == 7
    codigos = [f["codigo"] for f in filas]
    assert len(set(codigos)) == len(codigos)
    assert all(f["fecha_utc"].endswith("Z") for f in filas)
    assert all(isinstance(f["mag"], float) and isinstance(f["lat"], float) for f in filas)
    assert filas[0] == {"codigo": "0", "fecha_utc": "1960-01-13T15:40:34Z", "lat": -16.145, "lon": -72.144,
                        "prof_km": 60.0, "mag": 7.5, "mag_tipo": None}


def test_filas_catalogo_completa_la_hora_con_ceros_a_la_izquierda():
    por_codigo = {f["codigo"]: f for f in filas_catalogo(CSV)}
    assert por_codigo["1"]["fecha_utc"] == "1960-01-15T09:30:24Z"   # HORA_UTC = 93024
    assert por_codigo["2"]["fecha_utc"] == "1960-01-17T02:57:58Z"   # HORA_UTC = 25758
    assert por_codigo["24287"]["fecha_utc"] == "2025-12-31T01:28:16Z"  # HORA_UTC = 012816


def test_filas_catalogo_descarta_las_filas_ilegibles_y_las_cuenta():
    csv = (b"ID;FECHA_UTC;HORA_UTC;LATITUD;LONGITUD;PROFUNDIDAD;MAGNITUD\n"
           b"1;20200101;000000;-10;-70;30;5.0\n"
           b"2;20209999;000000;-10;-70;30;5.0\n"      # fecha inválida
           b"3;20200102;000000;-10;-70;30;abc\n"      # magnitud inválida
           b"4;20200103;250000;-10;-70;30;5.0\n"      # hora inválida
           b"5;20200104;000000;-10;-70;;4.0\n")       # profundidad vacía: la fila se conserva
    filas, descartadas = s3_catalogo.leer_catalogo(csv)
    assert [f["codigo"] for f in filas] == ["1", "5"]
    assert descartadas == 3
    assert filas[1]["prof_km"] is None  # no se inventa la profundidad


def test_filas_catalogo_con_columnas_cambiadas_o_vacio_no_da_filas():
    assert filas_catalogo(b"") == []
    assert filas_catalogo(b"A;B;C\n1;2;3\n") == []
    assert filas_catalogo(CSV.replace(b"MAGNITUD", b"MAG")) == []


def test_filas_catalogo_acepta_latin1_y_coma_como_separador():
    csv = "ID,FECHA_UTC,HORA_UTC,LATITUD,LONGITUD,PROFUNDIDAD,MAGNITUD,NOTA\n1,20200101,000000,-10,-70,30,5.0,sísmo\n"
    assert len(filas_catalogo(csv.encode("latin-1"))) == 1


def test_a_sismo_fuente_catalogo():
    s = a_sismo_fuente_catalogo(filas_catalogo(CSV)[0])
    assert (s.fuente, s.id, s.mag, s.prof_km, s.url) == ("catalogo", "0", 7.5, 60.0, None)
    assert s.fecha_utc == datetime(1960, 1, 13, 15, 40, 34, tzinfo=timezone.utc)


def test_sismos_usa_la_conversion_de_s3_catalogo():
    assert sismos.a_sismo_fuente_catalogo is a_sismo_fuente_catalogo
    assert not hasattr(sismos, "_catalogo_a_sismo_fuente")


# ---------------------------------------------------------------- descarga
def test_descargar_catalogo_sigue_la_ficha_del_dataset_hasta_el_csv():
    peticiones: list[str] = []
    assert descargar_catalogo(_cliente(peticiones=peticiones)) == CSV
    assert peticiones[-1] == URL_CSV


def test_descargar_catalogo_sin_dataset_o_con_error_no_es_disponible():
    sin_dataset = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"result": ["x"]})))
    with pytest.raises(FuenteNoDisponible):
        descargar_catalogo(sin_dataset)
    dkan._cache_lista.clear()
    caido = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(FuenteNoDisponible):
        descargar_catalogo(caido)


# ---------------------------------------------------------------- carga del catálogo
def _fila_usgs(d1) -> None:
    """Un sismo de USGS que coincide (16 s y unos 1 km) con el primero del catálogo."""
    d1.consultar(
        "INSERT INTO fact_sismos (sismo_id, fecha_utc, lat, lon, prof_km, mag, fuente_oficial, id_usgs, actualizado_utc)"
        " VALUES ('usgs:us1', '1960-01-13T15:40:50Z', -16.15, -72.14, 55, 7.4, 'usgs', 'us1', '2026-01-01T00:00:00Z')")


def test_sismo_del_catalogo_une_el_de_usgs_y_conserva_el_sismo_id():
    ctx = _ctx()
    _fila_usgs(ctx.d1)
    assert ejecutar_carga("catalogo", ctx) == 0
    fila = ctx.d1.consultar("SELECT * FROM fact_sismos WHERE id_catalogo = '0'").filas[0]
    assert fila["sismo_id"] == "usgs:us1" and fila["id_usgs"] == "us1"
    assert fila["fuente_oficial"] == "catalogo" and fila["mag"] == 7.5
    assert fila["fecha_utc"] == "1960-01-13T15:40:34Z" and fila["actualizado_utc"] == "2026-12-11T15:00:00Z"
    assert _n(ctx.d1, "fact_sismos") == 7 and _n(ctx.d1, "stg_sismos_catalogo") == 7


def test_carga_catalogo_deriva_nivel_y_se_registra_como_carga_unica():
    ctx = _ctx()
    assert ejecutar_carga("catalogo", ctx) == 0
    niveles = {f["id_catalogo"]: f["nivel_alerta"] for f in ctx.d1.consultar("SELECT * FROM fact_sismos").filas}
    assert niveles["0"] == "rojo" and niveles["3"] == "amarillo" and niveles["24287"] == "verde"
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["estado"] == "ok" and corrida["filas_leidas"] == 14 and corrida["filas_escritas"] == 14
    assert corrida["error"] is None


def test_repetir_la_carga_del_catalogo_escribe_cero_filas_y_no_duplica():
    ctx = _ctx()
    ejecutar_carga("catalogo", ctx)
    ctx.ahora_utc = AHORA + timedelta(minutes=5)
    assert ejecutar_carga("catalogo", ctx) == 0
    assert _corrida(ctx.d1, "S3")["filas_escritas"] == 0
    assert _n(ctx.d1, "fact_sismos") == 7 and _n(ctx.d1, "stg_sismos_catalogo") == 7


def test_consolida_por_anios_con_existentes_del_rango_del_lote():
    ctx = _ctx()
    (lote_stg, lote_fact_1960, lote_stg_2025, lote_fact_2025) = _lotes(ctx)
    assert (lote_stg.tabla, lote_fact_1960.tabla, lote_stg_2025.tabla, lote_fact_2025.tabla) == (
        "stg_sismos_catalogo", "fact_sismos", "stg_sismos_catalogo", "fact_sismos")
    assert len(lote_fact_1960.filas) == 5 and len(lote_fact_2025.filas) == 2
    assert all(f["actualizado_utc"] == "2026-12-11T15:00:00Z" for f in lote_fact_1960.filas)
    assert lote_fact_2025.fecha_dato_utc == datetime(2025, 12, 31, 20, 34, 41, tzinfo=timezone.utc)


def _lotes(ctx, cupo=None):
    return s3_catalogo.extraer(ctx, cupo)


def test_catalogo_vacio_o_con_columnas_cambiadas_deja_cero_filas_con_aviso_y_sin_datos():
    for csv in (b"", CSV.replace(b"LATITUD", b"LAT")):
        ctx = _ctx(csv)
        assert ejecutar_carga("catalogo", ctx) == 0
        corrida = _corrida(ctx.d1, "S3")
        assert corrida["estado"] == "sin_datos" and corrida["filas_leidas"] == 0 and corrida["error"]
        assert _n(ctx.d1, "fact_sismos") == 0 and _n(ctx.d1, "stg_sismos_catalogo") == 0


def test_filas_descartadas_se_informan_en_el_aviso():
    csv = CSV + b"99;20209999;000000;-10;-70;30;5.0;1\n"
    ctx = _ctx(csv)
    assert ejecutar_carga("catalogo", ctx) == 0
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["estado"] == "ok" and corrida["filas_escritas"] == 14
    assert "1 fila" in corrida["error"] and "descart" in corrida["error"]


def test_fuente_caida_deja_la_carga_en_fallo_de_fuente_sin_escribir():
    ctx = _ctx()
    ctx.cliente = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    assert ejecutar_carga("catalogo", ctx) == 0
    assert _corrida(ctx.d1, "S3")["estado"] == "fallo_fuente"
    assert _n(ctx.d1, "fact_sismos") == 0


# ---------------------------------------------------------------- cupo diario
def _gastar(d1, filas: int, inicio_utc: str, run_id: str) -> None:
    d1.consultar("INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, escrituras_d1) VALUES (?, 'diario', 'S6', ?, ?)",
                 [run_id, inicio_utc, filas])


def test_cupo_del_dia_resta_las_escrituras_de_d1_y_no_las_filas():
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    d1.consultar("INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, filas_escritas, escrituras_d1)"
                 " VALUES ('a', 'diario', 'S6', '2026-12-11T10:00:00Z', 100, 300)")
    assert cupo_del_dia(d1, AHORA) == 90_000 - 300


def test_cupo_del_dia_resta_lo_escrito_hoy_en_utc():
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    assert cupo_del_dia(d1, AHORA) == CUPO_DIARIO == 90_000
    _gastar(d1, 1_000, "2026-12-11T00:00:00Z", "a")
    _gastar(d1, 2_500, "2026-12-11T14:59:59Z", "b")
    _gastar(d1, 77_777, "2026-12-10T23:59:59Z", "ayer")      # otro día UTC: no cuenta
    _gastar(d1, 77_777, "2026-12-12T00:00:00Z", "manana")    # otro día UTC: no cuenta
    assert cupo_del_dia(d1, AHORA) == 86_500
    # 20:00 en Lima del 10 de diciembre ya es el 11 en UTC
    assert cupo_del_dia(d1, datetime(2026, 12, 11, 1, 0, tzinfo=timezone(timedelta(hours=-5)))) == 86_500


def test_cupo_del_dia_nunca_es_negativo():
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    _gastar(d1, 120_000, "2026-12-11T01:00:00Z", "a")
    assert cupo_del_dia(d1, AHORA) == 0


def test_carga_parcial_por_cupo_continua_al_dia_siguiente_sin_duplicar():
    ctx = _ctx()
    _gastar(ctx.d1, 89_995, "2026-12-11T10:00:00Z", "gasto")   # quedan 5 escrituras: 2 filas de staging
    assert ejecutar_carga("catalogo", ctx) == 0
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["filas_escritas"] == 2 and corrida["error"] == "parcial" and corrida["estado"] == "ok"
    assert corrida["escrituras_d1"] == 4 <= 5   # no pasa el cupo en escrituras reales
    assert _n(ctx.d1, "stg_sismos_catalogo") == 2 and _n(ctx.d1, "fact_sismos") == 0

    ctx.ahora_utc = AHORA + timedelta(days=1)
    assert ejecutar_carga("catalogo", ctx) == 0
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["filas_escritas"] == 12 and corrida["error"] is None   # 5 de staging y 7 de hechos
    assert corrida["escrituras_d1"] == 5 * 2 + 7 * 3
    assert _n(ctx.d1, "stg_sismos_catalogo") == 7 and _n(ctx.d1, "fact_sismos") == 7
    assert ctx.d1.consultar("SELECT COUNT(DISTINCT sismo_id) AS n FROM fact_sismos").filas[0]["n"] == 7

    ctx.ahora_utc = AHORA + timedelta(days=2)
    assert ejecutar_carga("catalogo", ctx) == 0
    assert _corrida(ctx.d1, "S3")["filas_escritas"] == 0


def test_sin_cupo_no_escribe_nada_y_avisa_parcial():
    ctx = _ctx()
    _gastar(ctx.d1, 95_000, "2026-12-11T10:00:00Z", "gasto")
    assert ejecutar_carga("catalogo", ctx) == 0
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["filas_escritas"] == 0 and corrida["error"] == "parcial"
    assert _n(ctx.d1, "stg_sismos_catalogo") == 0


def test_extraer_con_cupo_recorta_el_ultimo_lote_y_lo_marca_parcial():
    lotes = _lotes(_ctx(), cupo=19)   # 5 filas de staging (10 escrituras) y solo 3 de hechos (9 de 15)
    assert [l.aviso for l in lotes] == [None, "parcial"]
    assert [l.tabla for l in lotes] == ["stg_sismos_catalogo", "fact_sismos"]
    assert [len(l.filas) for l in lotes] == [5, 3]


def test_extraer_con_cupo_exacto_no_marca_parcial():
    lotes = _lotes(_ctx(), cupo=7 * 2 + 7 * 3)
    assert sum(len(l.filas) for l in lotes) == 14 and all(l.aviso is None for l in lotes)


# ---------------------------------------------------------------- otras cargas y consola
def test_carga_ubigeo_llena_dim_ubigeo_y_se_registra_como_carga_unica():
    ctx = _ctx()
    assert ejecutar_carga("ubigeo", ctx) == 0
    assert _n(ctx.d1, "dim_ubigeo") > 1800
    assert _corrida(ctx.d1, "S11")["estado"] == "ok"


def test_carga_esquema_siembra_las_tablas_de_referencia():
    d1 = D1Local(":memory:")   # sin esquema: la carga lo aplica
    ctx = Contexto(cliente=_cliente(), d1=d1, ahora_utc=AHORA)
    assert ejecutar_carga("esquema", ctx) == 0
    assert _n(d1, "dim_nivel_alerta") == 3 and _n(d1, "dim_fuente") > 10 and _n(d1, "dim_tiempo") > 25_000
    assert _corrida(d1, "ESQUEMA")["estado"] == "ok"
    ctx.ahora_utc = AHORA + timedelta(days=1)
    assert ejecutar_carga("esquema", ctx) == 0
    assert _corrida(d1, "ESQUEMA")["filas_escritas"] == 0


def test_cargas_disponibles_son_solo_las_tres_de_esta_tarea():
    assert sorted(cargas_unicas.CARGAS) == ["catalogo", "esquema", "ubigeo"]


def test_ejecutar_grupo_acepta_pasos_propios_sin_tocar_los_grupos():
    ctx = _ctx()
    antes = {k: list(v) for k, v in run.GRUPOS.items()}
    assert run.ejecutar_grupo("carga_unica", ctx, [("S3", lambda c: s3_catalogo.extraer(c))]) == 0
    assert _corrida(ctx.d1, "S3")["grupo"] == "carga_unica"
    assert run.GRUPOS == antes


def test_main_rechaza_carga_desconocida_y_exige_los_secretos(monkeypatch, capsys):
    with pytest.raises(SystemExit) as salida:
        cargas_unicas.main(["--carga", "dengue_hist"])
    assert salida.value.code == 2
    monkeypatch.setattr(cargas_unicas, "secreto", lambda nombre: None)
    assert cargas_unicas.main(["--carga", "catalogo"]) == 2
    assert "Falta la variable de entorno" in capsys.readouterr().err


def test_carga_con_cupo_que_alcanza_para_menos_filas_en_escrituras_reales_no_lo_pasa():
    ctx = _ctx()
    _gastar(ctx.d1, 89_980, "2026-12-11T10:00:00Z", "gasto")   # quedan 20 escrituras
    antes = ctx.d1.escrituras_d1
    assert ejecutar_carga("catalogo", ctx) == 0
    corrida = _corrida(ctx.d1, "S3")
    assert corrida["error"] == "parcial"
    assert corrida["escrituras_d1"] <= 20 and ctx.d1.escrituras_d1 - antes >= corrida["escrituras_d1"]
    assert corrida["filas_escritas"] == 5 + 3 and corrida["escrituras_d1"] == 5 * 2 + 3 * 3   # 19 de 20


def test_la_salud_de_s3_no_vence_con_un_dato_historico():
    ctx = _ctx()
    assert ejecutar_carga("catalogo", ctx) == 0
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'S3'").filas[0]
    assert salud["fecha_ultimo_dato_utc"] == "2025-12-31T20:34:41Z"
    assert salud["ultimo_exito_utc"] is not None and salud["desactualizada"] == 0
