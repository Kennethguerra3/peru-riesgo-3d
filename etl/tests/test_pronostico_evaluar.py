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
    assert cel["s_cuantil"] is None and cel["simulaciones"] is None and cel["semilla"] is None  # menos de 10 sismos
    # Cabecera común, columnas de la v1 en NULL y la misma huella de observados en los tres niveles.
    for f in filas:
        assert f["tipo"] == "preliminar" and f["evaluado_utc"] == comun.texto_utc(ahora)
        assert f["l_cuantil"] is None and f["m_cuantil"] is None and f["ganancia_info_bits"] is None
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
