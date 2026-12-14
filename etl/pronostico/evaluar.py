"""Evalúa las emisiones con ventana cerrada contra los sismos observados y guarda el resultado en PostgreSQL.

Uso: python -m etl.pronostico.evaluar [--huellas estado/pronosticos] [--seco]

Para cada emisión: `preliminar` cuando ahora ≥ fin + 7 días y `definitiva` cuando ahora ≥ fin + 35 días, si
todavía no tiene una de ese tipo. Los observados son todos los sismos del catálogo (sin desagrupar) con
instante en [inicio, fin), magnitud ≥ mag_min y celda de la rejilla. `--seco` lee la base pero no escribe.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import gammaln

from etl.etas import rejilla as rj
from etl.etas.catalogo import URL_HISTORIA, cargar_historia
from etl.etas.pruebas_csep import MINIMO_S, PISO_TASA, prueba_n, prueba_s
from etl.pronostico import comun

DIAS_PRELIMINAR = 7
# 35 y no 38: el cron corre el día 8 a las 15:17 UTC y, si el mes que sigue al cierre tiene 28 días, el
# segundo día 8 llega a fin + 35,4 días. Con 38 la definitiva se atrasaría un mes en 5 de cada 12 ventanas.
DIAS_DEFINITIVA = 35
SIMULACIONES = 1000
SEMILLA = 7
TOLERANCIA_MAG = 1e-9

COLUMNAS = (
    "emision_id", "tipo", "evaluado_utc", "catalogo_hasta_utc", "catalogo_hash", "mag_min", "unidad_tipo",
    "n_observado", "n_esperado", "n_delta1", "n_delta2", "n_distribucion", "log_verosimilitud", "l_cuantil",
    "s_cuantil", "m_cuantil", "simulaciones", "semilla", "brier", "referencia_emision_id", "ganancia_info_bits",
    "brier_referencia", "sismos_json",
)


def tipo_pendiente(ventana_fin: datetime, ahora: datetime, existentes: set[str]) -> str | None:
    """Tipo de evaluación que toca ahora, o None. Pasados DIAS_DEFINITIVA días solo se hace la definitiva."""
    if ahora >= ventana_fin + timedelta(days=DIAS_DEFINITIVA):
        return None if "definitiva" in existentes else "definitiva"
    if ahora >= ventana_fin + timedelta(days=DIAS_PRELIMINAR):
        return None if "preliminar" in existentes else "preliminar"
    return None


def observados(catalogo: pd.DataFrame, inicio: datetime, fin: datetime, mag_min: float) -> pd.DataFrame:
    """Sismos con instante en [inicio, fin), magnitud ≥ mag_min y celda de la rejilla; añade la columna `celda`."""
    if catalogo.empty:
        return catalogo.assign(celda=pd.Series(dtype="int64"))
    t = pd.to_datetime(catalogo["time"])
    ini, fi = comun.instante_catalogo(inicio), comun.instante_catalogo(fin)
    sel = (t >= ini) & (t < fi) & (catalogo["magnitude"].to_numpy(dtype=float) >= mag_min - TOLERANCIA_MAG)
    obs = catalogo.loc[sel].copy()
    obs["celda"] = rj.indices_celda(obs["latitude"].to_numpy(dtype=float), obs["longitude"].to_numpy(dtype=float))
    return obs.loc[obs["celda"] >= 0].sort_values(["time", "latitude", "longitude"], kind="stable").reset_index(drop=True)


def log_verosimilitud(esperados, conteos) -> float:
    """Log-verosimilitud conjunta de Poisson: Σ [−λ + n ln λ − ln n!], con piso de tasa 1e-12."""
    lam = np.maximum(np.asarray(esperados, dtype=float), PISO_TASA)
    n = np.asarray(conteos, dtype=float)
    return float(np.sum(-lam + n * np.log(lam) - gammaln(n + 1)))


def _sismos_json(obs: pd.DataFrame, unidades: list) -> str:
    filas = [
        [str(i), comun.texto_tiempo(t), float(la), float(lo), float(m), u]
        for i, t, la, lo, m, u in zip(obs["id"], obs["time"], obs["latitude"], obs["longitude"], obs["magnitude"], unidades)
    ]
    return comun.json_canonico(filas)


def evaluar_magnitud(emitidos: list[dict], obs: pd.DataFrame, mag_min: float, asignacion: list[str | None]) -> dict[str, dict]:
    """Métricas por unidad_tipo para una magnitud (solo los tipos con filas emitidas). Sin columnas de cabecera."""
    del_m = [f for f in emitidos if float(f["mag_min"]) == float(mag_min)]
    por_tipo: dict[str, list[dict]] = {}
    for f in del_m:
        por_tipo.setdefault(f["unidad_tipo"], []).append(f)
    celdas = obs["celda"].to_numpy(dtype=np.int64)
    codigos = [asignacion[c] for c in celdas]
    huella_obs = comun.hash_catalogo(obs)
    salida: dict[str, dict] = {}
    vacio = dict.fromkeys(("n_delta1", "n_delta2", "n_distribucion", "log_verosimilitud", "l_cuantil", "s_cuantil", "m_cuantil",
                           "simulaciones", "semilla", "brier", "referencia_emision_id", "ganancia_info_bits", "brier_referencia"))
    if "pais" in por_tipo:
        fila = por_tipo["pais"][0]
        n_obs = int(len(obs))
        n = prueba_n(float(fila["tasa_esperada"]), n_obs)
        salida["pais"] = {**vacio, "catalogo_hash": huella_obs, "mag_min": float(mag_min), "unidad_tipo": "pais",
                          "n_observado": n_obs, "n_esperado": float(fila["tasa_esperada"]),
                          "n_delta1": n["delta1"], "n_delta2": n["delta2"], "n_distribucion": "poisson",
                          "brier": (float(fila["probabilidad"]) - (1.0 if n_obs > 0 else 0.0)) ** 2,
                          "sismos_json": _sismos_json(obs, ["PE"] * n_obs)}
    if "departamento" in por_tipo:
        filas = sorted(por_tipo["departamento"], key=lambda f: f["unidad"])
        conteo = {f["unidad"]: 0 for f in filas}
        for c in codigos:
            if c in conteo:
                conteo[c] += 1
        esperados = [float(f["tasa_esperada"]) for f in filas]
        n_dep = [conteo[f["unidad"]] for f in filas]
        brier = float(np.mean([(float(f["probabilidad"]) - (1.0 if conteo[f["unidad"]] > 0 else 0.0)) ** 2 for f in filas]))
        salida["departamento"] = {**vacio, "catalogo_hash": huella_obs, "mag_min": float(mag_min), "unidad_tipo": "departamento",
                                  "n_observado": int(sum(n_dep)), "n_esperado": float(sum(esperados)),
                                  "log_verosimilitud": log_verosimilitud(esperados, n_dep), "brier": brier,
                                  "sismos_json": _sismos_json(obs, codigos)}
    if "celda" in por_tipo:
        esperado = np.zeros(rj.N_CELDAS)
        for f in por_tipo["celda"]:
            esperado[int(f["unidad"])] = float(f["tasa_esperada"])
        conteos = np.bincount(celdas, minlength=rj.N_CELDAS)
        s = prueba_s(esperado, celdas, n_sim=SIMULACIONES, semilla=SEMILLA) if len(celdas) >= MINIMO_S else None
        salida["celda"] = {**vacio, "catalogo_hash": huella_obs, "mag_min": float(mag_min), "unidad_tipo": "celda",
                           "n_observado": int(len(celdas)), "n_esperado": float(esperado.sum()),
                           "log_verosimilitud": log_verosimilitud(esperado, conteos),
                           "s_cuantil": s["cuantil"] if s else None,
                           "simulaciones": SIMULACIONES if s else None, "semilla": SEMILLA if s else None,
                           "sismos_json": _sismos_json(obs, [str(int(c)) for c in celdas])}
    return salida


def evaluar_emision(emision: dict, emitidos: list[dict], catalogo: pd.DataFrame, tipo: str, ahora: datetime,
                    asignacion: list[str | None]) -> list[dict]:
    """Filas de `pron_evaluaciones` de una emisión: una por mag_min y unidad_tipo emitidos."""
    inicio = comun.fecha_utc(emision["ventana_inicio_utc"])
    fin = comun.fecha_utc(emision["ventana_fin_utc"])
    hasta = comun.texto_utc(pd.Timestamp(catalogo["time"].max()).to_pydatetime()) if not catalogo.empty else comun.texto_utc(ahora)
    filas: list[dict] = []
    for m in sorted({float(f["mag_min"]) for f in emitidos}):
        obs = observados(catalogo, inicio, fin, m)
        for unidad_tipo, metricas in sorted(evaluar_magnitud(emitidos, obs, m, asignacion).items()):
            fila = {"emision_id": emision["emision_id"], "tipo": tipo, "evaluado_utc": comun.texto_utc(ahora),
                    "catalogo_hasta_utc": hasta, **metricas}
            filas.append({c: fila.get(c) for c in COLUMNAS})
    return filas


def huella_evaluacion(fila: dict) -> str:
    """SHA-256 del JSON canónico de la fila de evaluación."""
    return comun.sha256_texto(comun.json_canonico(fila))


def emisiones_cerradas(cur, ahora: datetime) -> list[dict]:
    """Emisiones cuya ventana cerró hace al menos 7 días, con los tipos de evaluación que ya tienen."""
    limite = comun.texto_utc(ahora - timedelta(days=DIAS_PRELIMINAR))
    cur.execute(
        "SELECT m.emision_id, m.ventana_inicio_utc, m.ventana_fin_utc,"
        " COALESCE(string_agg(DISTINCT e.tipo, ','), '') AS tipos"
        " FROM pron_emisiones m LEFT JOIN pron_evaluaciones e ON e.emision_id = m.emision_id"
        " WHERE m.ventana_fin_utc <= %s GROUP BY m.emision_id, m.ventana_inicio_utc, m.ventana_fin_utc"
        " ORDER BY m.ventana_inicio_utc, m.emision_id",
        (limite,),
    )
    return [{"emision_id": r[0], "ventana_inicio_utc": r[1], "ventana_fin_utc": r[2], "tipos": {t for t in r[3].split(",") if t}}
            for r in cur.fetchall()]


def leer_emitidos(cur, emision_id: str) -> list[dict]:
    cur.execute("SELECT unidad_tipo, unidad, mag_min, tasa_esperada, probabilidad FROM pron_emitidos WHERE emision_id = %s", (emision_id,))
    return [{"unidad_tipo": r[0], "unidad": r[1], "mag_min": float(r[2]), "tasa_esperada": float(r[3]), "probabilidad": float(r[4])}
            for r in cur.fetchall()]


def insertar(cur, filas: list[dict]) -> int:
    """Inserta las evaluaciones; la clave única las hace idempotentes. Devuelve cuántas se escribieron."""
    escritas = 0
    marcadores = ", ".join(["%s"] * len(COLUMNAS))
    for f in filas:
        cur.execute(
            f"INSERT INTO pron_evaluaciones ({', '.join(COLUMNAS)}) VALUES ({marcadores})"
            " ON CONFLICT (emision_id, tipo, mag_min, unidad_tipo, catalogo_hash) DO NOTHING",
            tuple(f[c] for c in COLUMNAS),
        )
        escritas += max(cur.rowcount or 0, 0)
    return escritas


def principal(argv: list[str] | None = None, ahora: datetime | None = None, catalogo: pd.DataFrame | None = None, conectar=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.pronostico.evaluar", description="Evalúa los pronósticos de sismos con ventana cerrada.")
    parser.add_argument("--huellas", type=Path, help="carpeta de huellas (p. ej. estado/pronosticos)")
    parser.add_argument("--seco", action="store_true", help="lee la base y calcula, sin escribir")
    args = parser.parse_args(argv)
    ahora = (ahora or comun.ahora_utc()).replace(microsecond=0)
    try:
        asignacion = comun.cargar_asignacion()
        conexion = (conectar or comun.conectar)()
        try:
            with conexion:
                with conexion.cursor() as cur:
                    pendientes = [(e, tipo_pendiente(comun.fecha_utc(e["ventana_fin_utc"]), ahora, e["tipos"])) for e in emisiones_cerradas(cur, ahora)]
            pendientes = [(e, t) for e, t in pendientes if t]
            if not pendientes:
                print("No hay ventanas por evaluar.")
                return 0
            datos = catalogo if catalogo is not None else cargar_historia(URL_HISTORIA)
            for emision, tipo in pendientes:
                with conexion:
                    with conexion.cursor() as cur:
                        filas = evaluar_emision(emision, leer_emitidos(cur, emision["emision_id"]), datos, tipo, ahora, asignacion)
                        for f in filas:
                            print(f"{emision['emision_id']} {tipo} M≥{f['mag_min']} {f['unidad_tipo']}: observados {f['n_observado']},"
                                  f" esperados {f['n_esperado']:.3f}")
                        escritas = 0 if args.seco else insertar(cur, filas)
                print(f"{emision['emision_id']}: {len(filas)} evaluaciones {tipo}" + (" (modo seco, sin escribir)" if args.seco else f", {escritas} nuevas"))
                if args.huellas and not args.seco:
                    for f in filas:
                        entrada = {"emision_id": f["emision_id"], "tipo": tipo, "mag_min": f["mag_min"], "unidad_tipo": f["unidad_tipo"],
                                   "catalogo_hash": f["catalogo_hash"], "evaluado_utc": f["evaluado_utc"], "huella": huella_evaluacion(f)}
                        comun.escribir_huella(args.huellas, comun.fecha_utc(emision["ventana_inicio_utc"]), "evaluaciones", entrada,
                                              ("emision_id", "tipo", "mag_min", "unidad_tipo", "catalogo_hash"))
        finally:
            conexion.close()
        return 0
    except comun.ErrorPronostico as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 (errores de psycopg2 sin datos de conexión)
        if type(exc).__module__.startswith("psycopg2"):
            print(f"Error: {comun.mensaje_pg(exc)}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(principal())
