"""Pruebas de las alertas (fuentes que fallan y sismos rojos) contra una D1 local (sin red)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from etl import alertas
from etl.load.d1 import D1Local, aplicar_esquema

AHORA = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)
FORMATO = "%Y-%m-%dT%H:%M:%SZ"


@pytest.fixture
def d1():
    base = D1Local()
    aplicar_esquema(base)
    return base


def _corrida(d1, run_id, fuente, inicio, estado="ok", error=None, grupo="sismos"):
    d1.consultar(
        "INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, fin_utc, filas_leidas, filas_escritas, estado, "
        "error, escrituras_d1) VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, 0)",
        [run_id, grupo, fuente, inicio.strftime(FORMATO), inicio.strftime(FORMATO), estado, error])
    # `source_health` guarda el estado de la última corrida, como hace `etl.run`.
    d1.consultar(
        "INSERT INTO source_health (fuente, ultimo_intento_utc, estado, desactualizada) VALUES (?, ?, ?, 0) "
        "ON CONFLICT (fuente) DO UPDATE SET estado = excluded.estado, ultimo_intento_utc = excluded.ultimo_intento_utc "
        "WHERE excluded.ultimo_intento_utc >= source_health.ultimo_intento_utc",
        [fuente, inicio.strftime(FORMATO), estado])


def _distrito(d1, ubigeo="150101", distrito="Lima", provincia="Lima", departamento="Lima"):
    d1.consultar("INSERT INTO dim_ubigeo (ubigeo, nivel, departamento, provincia, distrito) VALUES (?, 'distrito', ?, ?, ?)",
                 [ubigeo, departamento, provincia, distrito])


def _sismo(d1, sismo_id, fecha, mag=6.4, nivel="rojo", zona=1, en_mar=0, ubigeo="150101", prof=35.0,
           url="https://earthquake.usgs.gov/earthquakes/eventpage/us7000abcd"):
    d1.consultar(
        "INSERT INTO fact_sismos (sismo_id, fecha_utc, lat, lon, prof_km, mag, ubigeo, en_mar, zona_peru, nivel_alerta, "
        "url_fuente) VALUES (?, ?, -12.0, -77.0, ?, ?, ?, ?, ?, ?, ?)",
        [sismo_id, fecha.strftime(FORMATO), prof, mag, ubigeo, en_mar, zona, nivel, url])


def _claves(lista):
    return [a.clave for a in lista]


# --- Fuente fallando -------------------------------------------------------------------------------

def test_tres_fallos_seguidos_dan_alerta(d1):
    for i, estado in enumerate(["error", "fallo_fuente", "fallo_fuente"]):
        _corrida(d1, f"s1-{i}", "S1", AHORA - timedelta(hours=3 - i), estado, "ConnectTimeout: sin respuesta")
    lista = alertas.revisar(d1, AHORA)
    assert _claves(lista) == ["fuente-S1"]
    alerta = lista[0]
    # La más antigua de las tres fue a las 12:00 UTC, 07:00 en Lima.
    assert alerta.titulo == "Fuente S1 falla desde 2026-12-11 07:00"
    assert alerta.cuerpo.count("ConnectTimeout: sin respuesta") == 3
    assert "fallo_fuente" in alerta.cuerpo and "etl/README.md" in alerta.cuerpo
    assert "2026-12-11 09:00" in alerta.cuerpo   # la más reciente, en hora de Lima


def test_dos_fallos_no_dan_alerta(d1):
    _corrida(d1, "a", "S1", AHORA - timedelta(hours=3), "ok")
    _corrida(d1, "b", "S1", AHORA - timedelta(hours=2), "fallo_fuente")
    _corrida(d1, "c", "S1", AHORA - timedelta(hours=1), "fallo_fuente")
    assert alertas.revisar(d1, AHORA) == []


def test_solo_cuentan_las_ultimas_tres_corridas(d1):
    for i in range(4):
        _corrida(d1, f"v-{i}", "S7", AHORA - timedelta(days=10 - i), "error", grupo="diario")
    _corrida(d1, "nuevo", "S7", AHORA - timedelta(hours=1), "ok", grupo="diario")
    assert alertas.revisar(d1, AHORA) == []


def test_fuente_con_menos_de_tres_corridas_no_da_alerta(d1):
    _corrida(d1, "x", "S8", AHORA - timedelta(hours=1), "error", grupo="senamhi_pc")
    assert alertas.revisar(d1, AHORA) == []


def test_fuentes_ok_son_las_que_terminaron_bien_la_ultima_vez(d1):
    _corrida(d1, "a", "S1", AHORA - timedelta(hours=2), "error")
    _corrida(d1, "b", "S1", AHORA - timedelta(hours=1), "ok")
    _corrida(d1, "c", "S2", AHORA - timedelta(hours=1), "fallo_fuente")
    _corrida(d1, "d", "S6", AHORA - timedelta(hours=1), "sin_datos", grupo="diario")
    assert alertas.fuentes_ok(d1) == ["S1"]


def test_el_cuerpo_no_muestra_secretos(d1):
    errores = ["Error 401: Bearer abc123 rechazado", "token cfat_XYZ987 vencido",
               "Falta la variable CLOUDFLARE_API_TOKEN"]
    for i, error in enumerate(errores):
        _corrida(d1, f"t-{i}", "S12", AHORA - timedelta(hours=3 - i), "error", error, grupo="cada6h")
    (alerta,) = alertas.revisar(d1, AHORA)
    for texto in (alerta.cuerpo, alerta.titulo):
        minusculas = texto.lower()
        assert "token" not in minusculas and "bearer" not in minusculas and "cfat_" not in minusculas
    assert "abc123" not in alerta.cuerpo and "XYZ987" not in alerta.cuerpo


def test_la_lectura_de_etl_runs_es_por_fuente_y_acotada(d1):
    """Cada fuente se lee con LIMIT 3 por el índice (fuente, inicio_utc); no se recorre toda la tabla."""
    consultas: list[str] = []
    original = d1.consultar

    def espia(sql, params=None):
        consultas.append(sql)
        return original(sql, params)

    for i in range(3):
        _corrida(d1, f"e-{i}", "S2", AHORA - timedelta(hours=3 - i), "error")
    d1.consultar = espia
    alertas.revisar(d1, AHORA)
    sobre_runs = [s for s in consultas if "etl_runs" in s]
    assert sobre_runs and all("LIMIT 3" in s and "fuente = ?" in s for s in sobre_runs)


# --- Sismo rojo ------------------------------------------------------------------------------------

def test_sismo_rojo_de_hace_5_horas_da_alerta(d1):
    _distrito(d1, "150101", "Lima", "Lima", "Lima")
    _sismo(d1, "igp:2026-0815", AHORA - timedelta(hours=5), mag=6.4, prof=35.4)
    (alerta,) = alertas.revisar(d1, AHORA)
    assert alerta.clave == "sismo-igp:2026-0815"
    assert alerta.titulo == "Sismo de magnitud 6.4 en Lima, Lima, Lima (2026-12-11 05:00)"
    assert "6.4" in alerta.cuerpo and "35 km" in alerta.cuerpo
    assert "https://earthquake.usgs.gov/earthquakes/eventpage/us7000abcd" in alerta.cuerpo
    assert "Información referencial. Consulta al IGP y a INDECI." in alerta.cuerpo
    assert "hora de Lima" in alerta.cuerpo


def test_sismo_rojo_de_hace_7_horas_no_da_alerta(d1):
    _sismo(d1, "igp:viejo", AHORA - timedelta(hours=7))
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_rojo_fuera_de_la_zona_no_da_alerta(d1):
    _sismo(d1, "usgs:chile", AHORA - timedelta(hours=1), zona=0, ubigeo=None)
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_amarillo_no_da_alerta(d1):
    _sismo(d1, "igp:medio", AHORA - timedelta(hours=1), mag=5.0, nivel="amarillo")
    assert alertas.revisar(d1, AHORA) == []


def test_sismo_en_el_mar_dice_frente_a(d1):
    _distrito(d1, "150501", "Chilca", "Cañete", "Lima")
    _sismo(d1, "igp:mar", AHORA - timedelta(hours=2), en_mar=1, ubigeo="150501")
    (alerta,) = alertas.revisar(d1, AHORA)
    assert "en el mar, frente a Chilca, Cañete, Lima" in alerta.titulo
    assert "en el mar, frente a Chilca, Cañete, Lima" in alerta.cuerpo


def test_sismo_sin_distrito_conocido_no_rompe(d1):
    _sismo(d1, "igp:sin", AHORA - timedelta(hours=2), en_mar=1, ubigeo=None, url=None)
    (alerta,) = alertas.revisar(d1, AHORA)
    assert "en el mar, frente al Perú" in alerta.titulo


def test_claves_estables_entre_corridas(d1):
    _sismo(d1, "igp:estable", AHORA - timedelta(hours=2))
    for i in range(3):
        _corrida(d1, f"k-{i}", "S2", AHORA - timedelta(hours=3 - i), "error")
    primera = alertas.revisar(d1, AHORA)
    segunda = alertas.revisar(d1, AHORA + timedelta(minutes=15))
    assert _claves(primera) == _claves(segunda) == ["fuente-S2", "sismo-igp:estable"]
    assert [a.titulo for a in primera] == [a.titulo for a in segunda]


# --- CLI -------------------------------------------------------------------------------------------

def test_main_escribe_el_json(d1, tmp_path):
    _sismo(d1, "igp:json", AHORA - timedelta(hours=1))
    _corrida(d1, "ok-1", "S1", AHORA - timedelta(hours=1), "ok")
    salida = tmp_path / "sub" / "alertas.json"
    assert alertas.main(["--salida", str(salida)], d1=d1, ahora_utc=AHORA) == 0
    datos = json.loads(salida.read_text(encoding="utf-8"))
    assert [a["clave"] for a in datos["alertas"]] == ["sismo-igp:json"]
    assert set(datos["alertas"][0]) == {"clave", "titulo", "cuerpo"}
    assert datos["fuentes_ok"] == ["S1"]


def test_main_sin_variables_sale_con_2(tmp_path, monkeypatch):
    for nombre in ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setattr(alertas, "secreto", lambda nombre: None)
    assert alertas.main(["--salida", str(tmp_path / "a.json")]) == 2
    assert not (tmp_path / "a.json").exists()


def test_main_con_d1_caida_sale_con_1(tmp_path):
    class Caida:
        def consultar(self, sql, params=None):
            raise RuntimeError("D1 no responde")

    assert alertas.main(["--salida", str(tmp_path / "a.json")], d1=Caida(), ahora_utc=AHORA) == 1
    assert not (tmp_path / "a.json").exists()


# --- Registro de pronósticos ---------------------------------------------------------------------------

AHORA_P = datetime(2027, 1, 12, 15, 0, tzinfo=timezone.utc)   # enero de 2027 en Lima; la ventana empezó el 1 a las 05:00 UTC


def _tablas_pron(d1, registrado="2026-12-14T17:00:00Z", rol="referencia"):
    d1.consultar("CREATE TABLE pron_modelos (modelo TEXT NOT NULL, version TEXT NOT NULL, rol TEXT NOT NULL, "
                 "registrado_utc TEXT NOT NULL)")
    if registrado:
        d1.consultar("INSERT INTO pron_modelos (modelo, version, rol, registrado_utc) VALUES (?, ?, ?, ?)",
                     ["poisson_suavizado", "1.0.0", rol, registrado])
    d1.consultar("CREATE TABLE pron_emisiones (emision_id TEXT PRIMARY KEY, plazo TEXT NOT NULL, "
                 "ventana_inicio_utc TEXT NOT NULL, ventana_fin_utc TEXT NOT NULL)")
    d1.consultar("CREATE TABLE pron_evaluaciones (emision_id TEXT NOT NULL, tipo TEXT NOT NULL)")


def _emision(d1, inicio, fin, plazo="mes", emision_id=None):
    d1.consultar("INSERT INTO pron_emisiones (emision_id, plazo, ventana_inicio_utc, ventana_fin_utc) VALUES (?, ?, ?, ?)",
                 [emision_id or f"poisson_suavizado@1.0.0|{plazo}|{inicio}", plazo, inicio, fin])
    return emision_id or f"poisson_suavizado@1.0.0|{plazo}|{inicio}"


def _evaluacion(d1, emision_id, tipo):
    d1.consultar("INSERT INTO pron_evaluaciones (emision_id, tipo) VALUES (?, ?)", [emision_id, tipo])


def test_sin_tablas_de_pronostico_no_hay_alertas_ni_falla(d1):
    assert alertas.alertas_de_pronosticos(d1, AHORA_P) == []
    assert alertas.revisar(d1, AHORA_P) == []


def test_otro_error_de_la_base_no_se_oculta(d1):
    class BaseRota:
        def consultar(self, sql, params=None):
            raise alertas.ErrorD1("Error de conexión con PostgreSQL (OperationalError): timeout")

    with pytest.raises(alertas.ErrorD1):
        alertas.alertas_de_pronosticos(BaseRota(), AHORA_P)


def test_el_mensaje_de_postgres_de_tabla_inexistente_tambien_se_reconoce():
    class BasePg:
        def consultar(self, sql, params=None):
            raise alertas.ErrorD1('PostgreSQL respondió con error (UndefinedTable): relation "pron_emisiones" does not exist')

    assert alertas.alertas_de_pronosticos(BasePg(), AHORA_P) == []


def test_mes_en_curso_sin_emision_da_alerta(d1):
    _tablas_pron(d1)
    _emision(d1, "2026-12-01T05:00:00Z", "2027-01-01T05:00:00Z")      # emisión de diciembre: no cubre enero
    _emision(d1, "2027-01-01T05:00:00Z", "2027-04-01T05:00:00Z", plazo="trimestre")   # otro plazo: tampoco
    lista = alertas.alertas_de_pronosticos(d1, AHORA_P)
    sin = [a for a in lista if a.clave.startswith("pronostico-sin-emision")]
    assert _claves(sin) == ["pronostico-sin-emision-2027-01"]
    assert sin[0].titulo == "Pronóstico de sismos sin emitir para enero de 2027"
    assert "día 25" in sin[0].cuerpo and "Pronóstico de sismos (emisión y evaluación)" in sin[0].cuerpo
    assert "hacia atrás" in sin[0].cuerpo
    assert "pronostico-sin-emision-2027-01" in _claves(alertas.revisar(d1, AHORA_P))


def test_el_mes_en_que_se_crea_el_registro_no_exige_emision(d1):
    # Caso real: el modelo se registró el 14 de diciembre de 2026; la ventana de diciembre ya había empezado el 1.
    _tablas_pron(d1, registrado="2026-12-14T17:00:00Z")
    assert alertas.alertas_de_pronosticos(d1, datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)) == []
    # Enero sí se exige: es la primera ventana del registro (PRIMERA_VENTANA).
    assert _claves(alertas.alertas_de_pronosticos(d1, AHORA_P)) == ["pronostico-sin-emision-2027-01"]


def test_con_todos_los_modelos_retirados_no_se_exige_emision(d1):
    _tablas_pron(d1, rol="retirado")
    assert alertas.alertas_de_pronosticos(d1, AHORA_P) == []


def test_si_la_primera_emision_fallo_y_no_hay_modelo_igual_hay_alerta(d1):
    # emitir.py registra el modelo junto con su primera emisión: si esa emisión falla, pron_modelos queda vacía.
    _tablas_pron(d1, registrado=None)
    assert _claves(alertas.alertas_de_pronosticos(d1, AHORA_P)) == ["pronostico-sin-emision-2027-01"]
    # Antes de la primera ventana del registro no se exige nada.
    assert alertas.alertas_de_pronosticos(d1, datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)) == []


def test_mes_en_curso_con_emision_no_da_alerta(d1):
    _tablas_pron(d1)
    _emision(d1, "2027-01-01T05:00:00Z", "2027-02-01T05:00:00Z")
    assert alertas.alertas_de_pronosticos(d1, AHORA_P) == []


def test_el_mes_de_lima_cambia_a_las_cinco_de_la_manana_utc(d1):
    _tablas_pron(d1)
    # 2027-02-01T04:59Z todavía es enero en Lima; 05:00Z ya es febrero.
    antes = datetime(2027, 2, 1, 4, 59, tzinfo=timezone.utc)
    _emision(d1, "2027-01-01T05:00:00Z", "2027-02-01T05:00:00Z")
    assert alertas.alertas_de_pronosticos(d1, antes) == []
    despues = alertas.alertas_de_pronosticos(d1, datetime(2027, 2, 1, 5, 0, tzinfo=timezone.utc))
    assert _claves(despues) == ["pronostico-sin-emision-2027-02"]
    assert despues[0].titulo == "Pronóstico de sismos sin emitir para febrero de 2027"


def test_evaluacion_preliminar_atrasada(d1):
    _tablas_pron(d1)
    _emision(d1, "2026-12-01T05:00:00Z", "2027-01-01T05:00:00Z", emision_id="m|dic")
    _emision(d1, "2027-01-01T05:00:00Z", "2027-02-01T05:00:00Z")            # mes en curso: no se evalúa todavía
    # Cierre 2027-01-01T05:00Z: a los 10 días justos (11 de enero 05:00Z) toca alertar; antes, no.
    assert [a for a in alertas.alertas_de_pronosticos(d1, datetime(2027, 1, 11, 4, 59, tzinfo=timezone.utc)) if "sin-evaluar" in a.clave] == []
    lista = [a for a in alertas.alertas_de_pronosticos(d1, AHORA_P) if "sin-evaluar" in a.clave]
    assert _claves(lista) == ["pronostico-sin-evaluar-m|dic-preliminar"]
    assert lista[0].titulo == "Evaluación preliminar del pronóstico de diciembre de 2026 atrasada"
    assert "m|dic" in lista[0].cuerpo
    # Con la preliminar registrada deja de alertar (la definitiva aún no toca).
    _evaluacion(d1, "m|dic", "preliminar")
    assert [a for a in alertas.alertas_de_pronosticos(d1, AHORA_P) if "sin-evaluar" in a.clave] == []


def test_evaluacion_definitiva_atrasada(d1):
    _tablas_pron(d1)
    _emision(d1, "2026-12-01T05:00:00Z", "2027-01-01T05:00:00Z", emision_id="m|dic")
    _evaluacion(d1, "m|dic", "preliminar")
    # El cron escribe esta definitiva el 8 de febrero a las 15:17Z (fin + 38,4 días): ese día no hay alerta.
    assert [a for a in alertas.alertas_de_pronosticos(d1, datetime(2027, 2, 8, 15, 0, tzinfo=timezone.utc))
            if "sin-evaluar" in a.clave] == []
    # A los 40 días del cierre (10 de febrero 05:00Z), sí.
    antes = datetime(2027, 2, 10, 4, 59, tzinfo=timezone.utc)
    assert [a for a in alertas.alertas_de_pronosticos(d1, antes) if "sin-evaluar" in a.clave] == []
    _emision(d1, "2027-02-01T05:00:00Z", "2027-03-01T05:00:00Z")            # que febrero no tenga alerta propia
    ahora = datetime(2027, 2, 10, 5, 0, tzinfo=timezone.utc)
    lista = [a for a in alertas.alertas_de_pronosticos(d1, ahora) if "sin-evaluar" in a.clave]
    assert _claves(lista) == ["pronostico-sin-evaluar-m|dic-definitiva"]
    assert "no se cierra solo" in lista[0].cuerpo
    assert lista[0].titulo == "Evaluación definitiva del pronóstico de diciembre de 2026 atrasada"
    _evaluacion(d1, "m|dic", "definitiva")
    assert [a for a in alertas.alertas_de_pronosticos(d1, ahora) if "sin-evaluar" in a.clave] == []


def test_alertas_de_pronosticos_sin_secretos(d1):
    _tablas_pron(d1)
    _emision(d1, "2026-12-01T05:00:00Z", "2027-01-01T05:00:00Z", emision_id="m|dic")
    for a in alertas.alertas_de_pronosticos(d1, AHORA_P):
        assert "token" not in (a.titulo + a.cuerpo).lower() and "cfat_" not in a.cuerpo
