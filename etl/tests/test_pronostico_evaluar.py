"""Pruebas de la evaluación (pronósticos y sismos SINTÉTICOS, conexión falsa; nunca se conecta a una base)."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from etl.etas import rejilla as rj
from etl.pronostico import comun, evaluar
from etl.tests.test_pronostico_emitir import ConexionFalsa

INICIO, FIN = comun.ventana_mes(2027, 1)
EMISION = {"emision_id": "poisson_suavizado@1.0.0|mes|2027-01-01T05:00:00Z",
           "ventana_inicio_utc": comun.texto_utc(INICIO), "ventana_fin_utc": comun.texto_utc(FIN)}


@pytest.fixture(scope="module")
def asignacion():
    return comun.cargar_asignacion()


@pytest.fixture(scope="module")
def celdas(asignacion):
    """Una celda de Lima ('15') y una celda de la rejilla sin departamento."""
    lima = next(i for i, c in enumerate(asignacion) if c == "15")
    sin_dep = next(i for i, c in enumerate(asignacion) if c is None)
    return lima, sin_dep


def emitidos_sinteticos(asignacion, tasa_celda=0.001) -> list[dict]:
    """Pronóstico sintético: país M5 con tasa 2 y probabilidad 0,5; 25 departamentos con 0,1; celdas con tasa fija."""
    filas = [{"unidad_tipo": "pais", "unidad": "PE", "mag_min": 5.0, "tasa_esperada": 2.0, "probabilidad": 0.5}]
    filas += [{"unidad_tipo": "departamento", "unidad": c, "mag_min": 5.0, "tasa_esperada": 0.1, "probabilidad": 0.1}
              for c in comun.codigos_departamento(asignacion)]
    filas += [{"unidad_tipo": "celda", "unidad": str(i), "mag_min": 5.0, "tasa_esperada": tasa_celda, "probabilidad": tasa_celda}
              for i in range(rj.N_CELDAS)]
    return filas


def catalogo_sintetico(celdas) -> pd.DataFrame:
    """Sismos sintéticos: 3 cuentan (2 en Lima, 1 sin departamento); los demás quedan fuera por fecha, magnitud o lugar."""
    lima, sin_dep = celdas
    lat_l, lon_l = rj.centro_celda(lima)
    lat_s, lon_s = rj.centro_celda(sin_dep)
    t0 = comun.instante_catalogo(INICIO)
    filas = [
        ("a", t0, lat_l, lon_l, 30.0, 5.2),                                # justo en el inicio: cuenta
        ("b", t0 + pd.Timedelta(days=10), lat_l + 0.05, lon_l, 30.0, 5.0),  # misma celda, M5,0 exacto: cuenta
        ("c", t0 + pd.Timedelta(days=20), lat_s, lon_s, 10.0, 6.1),         # sin departamento: cuenta en país y celda
        ("d", t0 + pd.Timedelta(days=5), lat_l, lon_l, 30.0, 4.9),          # magnitud menor
        ("e", t0 - pd.Timedelta(seconds=1), lat_l, lon_l, 30.0, 5.5),       # antes de la ventana
        ("f", comun.instante_catalogo(FIN), lat_l, lon_l, 30.0, 5.5),       # en el fin (exclusivo)
        ("g", t0 + pd.Timedelta(days=3), 10.0, -60.0, 30.0, 5.5),           # fuera de la rejilla
    ]
    return pd.DataFrame(filas, columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])


def test_tipo_pendiente_segun_dias_desde_el_cierre():
    ahora = datetime(2027, 6, 1, tzinfo=timezone.utc)
    assert evaluar.tipo_pendiente(ahora - timedelta(days=3), ahora, set()) is None
    assert evaluar.tipo_pendiente(ahora - timedelta(days=10), ahora, set()) == "preliminar"
    assert evaluar.tipo_pendiente(ahora - timedelta(days=10), ahora, {"preliminar"}) is None
    assert evaluar.tipo_pendiente(ahora - timedelta(days=40), ahora, set()) == "definitiva"
    assert evaluar.tipo_pendiente(ahora - timedelta(days=40), ahora, {"preliminar"}) == "definitiva"
    assert evaluar.tipo_pendiente(ahora - timedelta(days=40), ahora, {"preliminar", "definitiva"}) is None
    assert evaluar.tipo_pendiente(ahora - timedelta(days=7), ahora, set()) == "preliminar"
    assert evaluar.tipo_pendiente(ahora - timedelta(days=35), ahora, set()) == "definitiva"


@pytest.mark.parametrize("mes", range(1, 13))
def test_calendario_del_cron_da_preliminar_y_luego_definitiva(mes):
    # Ventana del mes `mes` de 2027 (Lima): cierra el día 1 del mes siguiente a las 05:00 UTC.
    # El cron de evaluación corre el día 8 a las 15:17 UTC: el primero da la preliminar y el segundo, la definitiva.
    def dia8(anio, m):
        anio, m = anio + (m - 1) // 12, (m - 1) % 12 + 1
        return datetime(anio, m, 8, 15, 17, tzinfo=timezone.utc)

    anio_fin, mes_fin = (2027, mes + 1) if mes < 12 else (2028, 1)
    fin = datetime(anio_fin, mes_fin, 1, 5, tzinfo=timezone.utc)
    assert evaluar.tipo_pendiente(fin, dia8(anio_fin, mes_fin), set()) == "preliminar"
    assert evaluar.tipo_pendiente(fin, dia8(anio_fin, mes_fin + 1), {"preliminar"}) == "definitiva"


def test_observados_filtran_ventana_magnitud_y_rejilla(celdas):
    obs = evaluar.observados(catalogo_sintetico(celdas), INICIO, FIN, 5.0)
    assert list(obs["id"]) == ["a", "b", "c"]
    assert list(obs["celda"]) == [celdas[0], celdas[0], celdas[1]]
    assert list(evaluar.observados(catalogo_sintetico(celdas), INICIO, FIN, 6.0)["id"]) == ["c"]


def test_metricas_calculadas_a_mano(asignacion, celdas):
    ahora = FIN + timedelta(days=10)
    filas = evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), catalogo_sintetico(celdas), "preliminar", ahora, asignacion)
    por_tipo = {f["unidad_tipo"]: f for f in filas}
    assert set(por_tipo) == {"pais", "departamento", "celda"}
    pais, dep, cel = por_tipo["pais"], por_tipo["departamento"], por_tipo["celda"]
    # País: 3 observados, 2 esperados. N: P(X≥3) = 1 − 5e⁻², P(X≤3) = e⁻²·19/3. Brier (0,5 − 1)².
    assert pais["n_observado"] == 3 and pais["n_esperado"] == 2.0
    assert pais["n_delta1"] == pytest.approx(1 - 5 * math.exp(-2), rel=1e-12)
    assert pais["n_delta2"] == pytest.approx(math.exp(-2) * 19 / 3, rel=1e-12)
    assert pais["n_distribucion"] == "poisson"
    assert pais["brier"] == pytest.approx(0.25)
    assert pais["log_verosimilitud"] is None and pais["s_cuantil"] is None
    # Departamentos: 2 sismos en Lima; Brier = (24·0,1² + 0,9²)/25; log-verosimilitud de Poisson conjunta.
    assert dep["n_observado"] == 2 and dep["n_esperado"] == pytest.approx(2.5)
    assert dep["brier"] == pytest.approx((24 * 0.01 + 0.81) / 25)
    assert dep["log_verosimilitud"] == pytest.approx(25 * -0.1 + 2 * math.log(0.1) - math.log(2))
    assert dep["n_delta1"] is None
    # Celdas: tasa fija c; 2 sismos en una celda y 1 en otra.
    c = 0.001
    assert cel["n_observado"] == 3 and cel["n_esperado"] == pytest.approx(rj.N_CELDAS * c)
    assert cel["log_verosimilitud"] == pytest.approx(-rj.N_CELDAS * c + 3 * math.log(c) - math.log(2))
    assert cel["s_cuantil"] is None  # menos de 10 sismos: la S no se decide, pero la cL sí (hay 3 sismos)
    assert 0.0 <= cel["l_cuantil"] <= 1.0 and cel["simulaciones"] == 1000 and cel["semilla"] == 7
    assert 0.0 <= dep["l_cuantil"] <= 1.0 and dep["simulaciones"] == 1000 and dep["semilla"] == 7
    assert pais["l_cuantil"] is None and pais["m_cuantil"] is None and pais["simulaciones"] is None  # sin historia ni 20 sismos
    assert pais["nb_delta1"] is None and pais["nb_delta2"] is None and pais["nb_dispersion"] is None
    # Cabecera común, columnas de la v1 en NULL y la misma huella de observados en los tres niveles.
    for f in filas:
        assert f["tipo"] == "preliminar" and f["evaluado_utc"] == comun.texto_utc(ahora)
        assert f["m_cuantil"] is None and f["ganancia_info_bits"] is None
        assert f["referencia_emision_id"] is None and f["brier_referencia"] is None
        assert set(f) == set(evaluar.COLUMNAS)
    assert pais["catalogo_hash"] == dep["catalogo_hash"] == cel["catalogo_hash"]
    sismos = json.loads(dep["sismos_json"])
    assert [s[0] for s in sismos] == ["a", "b", "c"]
    assert [s[5] for s in sismos] == ["15", "15", None]
    assert sismos[0][1] == "2027-01-01T05:00:00Z"
    assert [s[5] for s in json.loads(cel["sismos_json"])] == [str(celdas[0]), str(celdas[0]), str(celdas[1])]


def test_sin_sismos_y_prueba_s_con_diez_o_mas(asignacion, celdas):
    ahora = FIN + timedelta(days=40)
    vacio = catalogo_sintetico(celdas).iloc[3:].reset_index(drop=True)
    filas = {f["unidad_tipo"]: f for f in evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), vacio, "definitiva", ahora, asignacion)}
    assert filas["pais"]["n_observado"] == 0
    assert filas["pais"]["n_delta1"] == 1.0
    assert filas["pais"]["n_delta2"] == pytest.approx(math.exp(-2))
    assert filas["pais"]["brier"] == pytest.approx(0.25)
    assert filas["departamento"]["brier"] == pytest.approx(0.01)
    assert json.loads(filas["pais"]["sismos_json"]) == []
    # 12 sismos sintéticos: la prueba S se calcula con 1000 simulaciones y semilla 7.
    lat, lon = rj.centro_celda(celdas[0])
    t0 = comun.instante_catalogo(INICIO)
    muchos = pd.DataFrame([(str(k), t0 + pd.Timedelta(hours=k), lat, lon, 20.0, 5.1) for k in range(12)],
                          columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])
    cel = next(f for f in evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), muchos, "definitiva", ahora, asignacion)
               if f["unidad_tipo"] == "celda")
    assert cel["simulaciones"] == 1000 and cel["semilla"] == 7
    assert 0.0 <= cel["s_cuantil"] <= 1.0
    # Sin sismos observados no hay cL ni simulaciones en celda ni en departamento.
    for f in filas.values():
        assert f["l_cuantil"] is None and f["simulaciones"] is None and f["semilla"] is None


def test_huella_de_evaluacion_determinista(asignacion, celdas):
    ahora = FIN + timedelta(days=10)
    a = evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), catalogo_sintetico(celdas), "preliminar", ahora, asignacion)
    b = evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), catalogo_sintetico(celdas).iloc[::-1], "preliminar", ahora, asignacion)
    assert [evaluar.huella_evaluacion(f) for f in a] == [evaluar.huella_evaluacion(f) for f in b]


def _conexion(fin_hace_dias: int, tipos: str, asignacion):
    ahora = datetime(2027, 6, 1, 15, 17, tzinfo=timezone.utc)
    fin = ahora - timedelta(days=fin_hace_dias)
    inicio = fin - timedelta(days=31)
    emision = (EMISION["emision_id"], comun.texto_utc(inicio), comun.texto_utc(fin), tipos)
    emitidos = [(f["unidad_tipo"], f["unidad"], f["mag_min"], f["tasa_esperada"], f["probabilidad"]) for f in emitidos_sinteticos(asignacion)]
    # El SELECT de emisiones ya filtra por fin ≤ ahora − 7 días; aquí se simula ese filtro.
    filas_emision = [emision] if fin_hace_dias >= 7 else []
    return ahora, ConexionFalsa({"SELECT m.emision_id": filas_emision, "SELECT unidad_tipo": emitidos})


def test_principal_segun_dias_desde_el_cierre(asignacion, celdas, tmp_path, capsys):
    # Cerrada hace 3 días: nada (ni siquiera lee el catálogo, que aquí es None).
    ahora, conexion = _conexion(3, "", asignacion)
    assert evaluar.principal([], ahora=ahora, catalogo=None, conectar=lambda: conexion) == 0
    assert not any(s.startswith("INSERT") for s, _ in conexion.cursor_falso.consultas)
    assert "No hay ventanas por evaluar" in capsys.readouterr().out
    # Cerrada hace 10 días: preliminar, 3 filas (país, departamento y celda de M5).
    ahora, conexion = _conexion(10, "", asignacion)
    assert evaluar.principal(["--huellas", str(tmp_path)], ahora=ahora, catalogo=catalogo_sintetico(celdas), conectar=lambda: conexion) == 0
    inserts = [p for s, p in conexion.cursor_falso.consultas if s.startswith("INSERT INTO pron_evaluaciones")]
    assert len(inserts) == 3 and all(p[1] == "preliminar" for p in inserts)
    assert conexion.cerrada
    huellas = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))["evaluaciones"]
    assert len(huellas) == 3 and {h["tipo"] for h in huellas} == {"preliminar"} and all(len(h["huella"]) == 64 for h in huellas)
    # Cerrada hace 40 días con preliminar: definitiva.
    ahora, conexion = _conexion(40, "preliminar", asignacion)
    assert evaluar.principal([], ahora=ahora, catalogo=catalogo_sintetico(celdas), conectar=lambda: conexion) == 0
    inserts = [p for s, p in conexion.cursor_falso.consultas if s.startswith("INSERT INTO pron_evaluaciones")]
    assert len(inserts) == 3 and all(p[1] == "definitiva" for p in inserts)
    # Modo seco: calcula pero no inserta.
    ahora, conexion = _conexion(40, "", asignacion)
    assert evaluar.principal(["--seco"], ahora=ahora, catalogo=catalogo_sintetico(celdas), conectar=lambda: conexion) == 0
    assert not any(s.startswith("INSERT") for s, _ in conexion.cursor_falso.consultas)


# --- Binomial negativa, M y cL en la fila --------------------------------------------------------------

def historia_alterna(lima) -> pd.DataFrame:
    """10 años (2017-01 a 2026-12) con 4 sismos M5 en los meses pares y ninguno en los impares, en la celda de Lima."""
    lat, lon = rj.centro_celda(lima)
    filas = []
    for k in range(120):
        if k % 2 == 0:
            anio, mes = 2017 + k // 12, k % 12 + 1
            filas += [(f"h{k}-{d}", pd.Timestamp(datetime(anio, mes, d, 17)), lat, lon, 30.0, 5.0) for d in (3, 9, 15, 21)]
    return pd.DataFrame(filas, columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])


def test_pais_lleva_la_binomial_negativa_con_la_dispersion_previa(asignacion, celdas):
    from etl.pronostico import pruebas

    cat = pd.concat([historia_alterna(celdas[0]), catalogo_sintetico(celdas)], ignore_index=True)
    ahora = FIN + timedelta(days=10)
    pais = next(f for f in evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), cat, "preliminar", ahora, asignacion)
                if f["unidad_tipo"] == "pais")
    # El sismo "e" del catálogo sintético (1 s antes de la ventana, M5,5) cae en diciembre de 2026 y cuenta en la historia.
    previa = cat.loc[pd.to_datetime(cat["time"]) < comun.instante_catalogo(INICIO)]
    dispersion = pruebas.indice_dispersion(previa, INICIO, 5.0)
    assert dispersion == pruebas.indice_dispersion(cat, INICIO, 5.0) and dispersion != (120 * 4 / 119) / 2.0
    nb = pruebas.prueba_n_binomial_negativa(2.0, 3, dispersion)
    assert pais["nb_dispersion"] == pytest.approx(dispersion, rel=1e-12)
    assert pais["nb_delta1"] == pytest.approx(nb["delta1"]) and pais["nb_delta2"] == pytest.approx(nb["delta2"])
    assert pais["n_distribucion"] == "poisson" and pais["n_delta1"] == pytest.approx(1 - 5 * math.exp(-2), rel=1e-12)
    # La dispersión no usa los sismos de la ventana: sin la historia previa (menos de 24 meses) las tres columnas van en NULL.
    sin = next(f for f in evaluar.evaluar_emision(EMISION, emitidos_sinteticos(asignacion), catalogo_sintetico(celdas), "preliminar", ahora,
                                                  asignacion) if f["unidad_tipo"] == "pais")
    assert sin["nb_delta1"] is None and sin["nb_delta2"] is None and sin["nb_dispersion"] is None


def test_m_cuantil_solo_en_pais_de_4_5_con_todas_las_magnitudes_emitidas(asignacion, celdas):
    lat, lon = rj.centro_celda(celdas[0])
    t0 = comun.instante_catalogo(INICIO)
    # 25 sismos M ≥ 7 en la ventana: muy por encima de lo esperado en las clases altas.
    cat = pd.DataFrame([(str(k), t0 + pd.Timedelta(hours=k), lat, lon, 20.0, 7.2) for k in range(25)],
                       columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])
    emitidos = emitidos_sinteticos(asignacion)
    emitidos += [{"unidad_tipo": "pais", "unidad": "PE", "mag_min": m, "tasa_esperada": t, "probabilidad": 1 - math.exp(-t)}
                 for m, t in ((4.5, 12.3), (6.0, 0.4), (7.0, 0.05))]
    filas = evaluar.evaluar_emision(EMISION, emitidos, cat, "definitiva", FIN + timedelta(days=40), asignacion)
    paises = {f["mag_min"]: f for f in filas if f["unidad_tipo"] == "pais"}
    assert set(paises) == {4.5, 5.0, 6.0, 7.0}
    assert paises[4.5]["m_cuantil"] < 0.05 and paises[4.5]["simulaciones"] == 1000 and paises[4.5]["semilla"] == 7
    for m in (5.0, 6.0, 7.0):
        assert paises[m]["m_cuantil"] is None and paises[m]["simulaciones"] is None
    assert all(f["m_cuantil"] is None for f in filas if f["unidad_tipo"] != "pais")
    # Con solo 19 sismos la prueba M no se decide.
    pocos = evaluar.evaluar_emision(EMISION, emitidos, cat.iloc[:19], "definitiva", FIN + timedelta(days=40), asignacion)
    assert next(f for f in pocos if f["unidad_tipo"] == "pais" and f["mag_min"] == 4.5)["m_cuantil"] is None


def test_l_cuantil_en_celda_y_departamento_distingue_lo_esperado_de_lo_inesperado(asignacion, celdas):
    lima, sin_dep = celdas
    t0 = comun.instante_catalogo(INICIO)

    def correr(celda):
        lat, lon = rj.centro_celda(celda)
        cat = pd.DataFrame([(str(k), t0 + pd.Timedelta(hours=k), lat, lon, 20.0, 5.1) for k in range(8)],
                           columns=["id", "time", "latitude", "longitude", "depth", "magnitude"])
        # Tasas desiguales: la celda de Lima y el departamento "15" concentran casi todo lo esperado.
        emitidos = [f for f in emitidos_sinteticos(asignacion, tasa_celda=1e-9) if f["unidad_tipo"] != "departamento"]
        emitidos += [{"unidad_tipo": "departamento", "unidad": c, "mag_min": 5.0, "tasa_esperada": 5.0 if c == "15" else 1e-6,
                      "probabilidad": 0.5} for c in comun.codigos_departamento(asignacion)]
        for f in emitidos:
            if f["unidad_tipo"] == "celda" and f["unidad"] == str(lima):
                f["tasa_esperada"] = 5.0
        por_tipo = {f["unidad_tipo"]: f for f in evaluar.evaluar_emision(EMISION, emitidos, cat, "preliminar", FIN + timedelta(days=10), asignacion)}
        return por_tipo

    esperado = correr(lima)
    assert esperado["celda"]["l_cuantil"] > 0.5 and esperado["departamento"]["l_cuantil"] > 0.5
    inesperado = correr(sin_dep)   # celda sin departamento y de tasa casi nula
    assert inesperado["celda"]["l_cuantil"] < 0.05
    assert inesperado["departamento"]["l_cuantil"] is None   # ningún sismo cae en un departamento: N = 0


# --- Catálogo desde la base ---------------------------------------------------------------------------

def _cursor_con(filas):
    from etl.tests.test_pronostico_emitir import CursorFalso

    return CursorFalso({"SELECT sismo_id": filas})


def test_catalogo_de_base_usa_el_sismo_id_y_redondea_como_la_api():
    cur = _cursor_con([
        ("us7000a", "2027-01-05T10:00:00", -12.04449, -77.12351, 10.5, 4.45),    # M4,45 → 4,5; prof. 10,5 → 11 (round de Python daría 10)
        ("ig-2", "2027-01-06T10:00:00", -12.0, -77.0, 33.4, 4.44),                # M4,44 → 4,4
        ("us7000c", "2027-01-07T10:00:00", -12.0, -77.0, None, 5.0),              # sin profundidad: se conserva como vacío
    ])
    cat = evaluar.catalogo_de_base(cur, INICIO, FIN)
    assert list(cat.columns) == ["id", "time", "latitude", "longitude", "depth", "magnitude"]
    assert list(cat["id"]) == ["us7000a", "ig-2", "us7000c"]
    assert list(cat["magnitude"]) == [4.5, 4.4, 5.0]
    assert cat["depth"].iloc[0] == 11.0 and pd.isna(cat["depth"].iloc[2])
    assert cat["latitude"].iloc[0] == -12.044 and cat["longitude"].iloc[0] == -77.124
    assert cat["time"].iloc[0] == pd.Timestamp("2027-01-05T15:00:00")      # hora de Lima + 5 h
    # Ventana de lectura: un día antes del inicio y un día después del fin, como texto UTC.
    sql, params = cur.consultas[0]
    assert params == ("2026-12-31T05:00:00Z", "2027-02-02T05:00:00Z")
    assert "fecha_lima IS NOT NULL" in sql and "lat IS NOT NULL" in sql and "lon IS NOT NULL" in sql
    # El 4,45 cuenta para M ≥ 4,5 y el 4,44 no.
    assert list(evaluar.observados(cat, INICIO, FIN, 4.5)["id"]) == ["us7000a", "us7000c"]


def test_catalogo_de_base_vacio_devuelve_tabla_vacia_con_las_columnas():
    cat = evaluar.catalogo_de_base(_cursor_con([]), INICIO, FIN)
    assert cat.empty and list(cat.columns) == ["id", "time", "latitude", "longitude", "depth", "magnitude"]


def test_inicio_de_lectura_son_121_meses_antes():
    assert comun.texto_utc(evaluar.inicio_de_lectura(INICIO)) == "2016-12-01T05:00:00Z"


def test_principal_sin_catalogo_lee_los_sismos_de_la_base(asignacion, celdas):
    from etl.tests.test_pronostico_emitir import ConexionFalsa

    ahora = datetime(2027, 2, 12, 15, 17, tzinfo=timezone.utc)
    emision = (EMISION["emision_id"], EMISION["ventana_inicio_utc"], EMISION["ventana_fin_utc"], "")
    emitidos = [(f["unidad_tipo"], f["unidad"], f["mag_min"], f["tasa_esperada"], f["probabilidad"]) for f in emitidos_sinteticos(asignacion)]
    lat, lon = rj.centro_celda(celdas[0])
    sismos = [("us7000a", "2027-01-05T10:00:00", lat, lon, 20.0, 5.2), ("ig-2", "2027-01-06T10:00:00", lat, lon, 20.0, 4.8)]
    conexion = ConexionFalsa({"SELECT m.emision_id": [emision], "SELECT unidad_tipo": emitidos, "SELECT sismo_id": sismos,
                              "SELECT MAX(fecha_utc)": ("2027-02-12T09:30:00Z",)})
    assert evaluar.principal([], ahora=ahora, catalogo=None, conectar=lambda: conexion) == 0
    consultas = conexion.cursor_falso.consultas
    lectura = next(p for s, p in consultas if s.startswith("SELECT sismo_id"))
    assert lectura == ("2016-11-30T05:00:00Z", "2027-02-02T05:00:00Z")      # 121 meses antes (menos 1 día) hasta el fin (más 1 día)
    inserts = [p for s, p in consultas if s.startswith("INSERT INTO pron_evaluaciones")]
    assert len(inserts) == 3
    for p in inserts:
        assert p[evaluar.COLUMNAS.index("catalogo_hasta_utc")] == "2027-02-12T09:30:00Z"   # MAX de la base, no el de la ventana
    pais = next(p for p in inserts if p[evaluar.COLUMNAS.index("unidad_tipo")] == "pais")
    assert [x[0] for x in json.loads(pais[evaluar.COLUMNAS.index("sismos_json")])] == ["us7000a"]


def test_redondeado_descarta_valores_no_finitos_como_la_api():
    from etl.pronostico.evaluar import _redondeado
    assert _redondeado(float("nan"), 1) is None
    assert _redondeado(float("inf"), 3) is None
    assert _redondeado(None, 0) is None
    assert _redondeado(10.5, 0) == 11.0
