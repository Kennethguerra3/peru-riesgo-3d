"""Verificación de salida del ETL: `python -m etl.verificar`.

Solo lee D1 (no escribe) e imprime un JSON con tres comprobaciones:
- `pares_sismos_duplicados`: pares de `fact_sismos` de los últimos 30 días que cumplen la regla de unión de
  la consolidación (60 s y 50 km) y no comparten fuente (dos ids de una misma fuente, como las réplicas del
  IGP, no se unen nunca y no cuentan). Se espera 0.
- `claves_duplicadas`: por tabla, cuántas claves aparecen más de una vez (la clave sale del esquema). Se espera 0.
- `ultimas_corridas`: las últimas 3 corridas de cada fuente de cada grupo de `etl_runs`, con su estado.

Sale con código 0 si no hay pares ni claves duplicadas, y con 1 si hay alguno o si D1 no se puede leer.
En el flujo manual se corre con `python -m etl.cargas_unicas --carga verificar`.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from etl.common.config import secreto
from etl.common.logs import limpiar_texto
from etl.fase0_puente import crear_cliente
from etl.load.d1 import BaseD1, D1Rest, _sentencias_esquema
from etl.registro import texto_utc
from etl.run import GRUPOS, SECRETOS_CLOUDFLARE
from etl.transform.sismos import VENTANA_SEGUNDOS, SismoFuente, _costo_union, _leer_fecha

DIAS_VENTANA = 30
CORRIDAS_POR_FUENTE = 3
MAX_EJEMPLOS = 10


def _claves_por_tabla() -> dict[str, list[str]]:
    """Columnas de la clave primaria de cada tabla, leídas del esquema sobre una SQLite en memoria."""
    conn = sqlite3.connect(":memory:")
    for sentencia in _sentencias_esquema():
        conn.execute(sentencia)
    tablas = [f[0] for f in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    claves = {}
    for tabla in tablas:
        columnas = sorted((f for f in conn.execute(f"PRAGMA table_info({tabla})") if f[5]), key=lambda f: f[5])
        if columnas:
            claves[tabla] = [f[1] for f in columnas]
    return claves


def _fuentes(fila: dict) -> set[str]:
    """Fuentes que aportan a la fila: las de sus columnas `id_*` y la del prefijo de `sismo_id`."""
    fuentes = {f for f in ("usgs", "igp", "catalogo") if fila.get(f"id_{f}") is not None}
    prefijo = str(fila["sismo_id"]).split(":", 1)[0]
    if prefijo in ("usgs", "igp", "catalogo"):
        fuentes.add(prefijo)
    return fuentes


def pares_sismos_duplicados(d1: BaseD1, ahora_utc: datetime) -> dict:
    """Pares de `fact_sismos` de los últimos 30 días que la consolidación habría unido en una sola fila."""
    desde = texto_utc(ahora_utc - timedelta(days=DIAS_VENTANA))
    filas = d1.consultar("SELECT sismo_id, fecha_utc, lat, lon, id_usgs, id_igp, id_catalogo FROM fact_sismos WHERE fecha_utc >= ? "
                         "AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY fecha_utc, sismo_id", [desde]).filas
    pares: list[list[str]] = []
    for i, a in enumerate(filas):
        hora_a = _leer_fecha(a["fecha_utc"])
        for b in filas[i + 1:]:
            hora_b = _leer_fecha(b["fecha_utc"])
            if (hora_b - hora_a).total_seconds() > VENTANA_SEGUNDOS + 1:   # ordenadas por fecha: más allá ya no hay candidatos
                break
            if _fuentes(a) & _fuentes(b):   # la consolidación nunca une dos ids de una misma fuente (réplicas)
                continue
            registro = SismoFuente("usgs", b["sismo_id"], hora_b, b["lat"], b["lon"], None, None, None)
            if _costo_union(a, registro) is not None:
                pares.append([a["sismo_id"], b["sismo_id"]])
    return {"cantidad": len(pares), "ejemplos": pares[:MAX_EJEMPLOS]}


def claves_duplicadas(d1: BaseD1) -> dict[str, int]:
    """Por tabla, cuántas claves se repiten."""
    resultado = {}
    for tabla, columnas in _claves_por_tabla().items():
        lista = ", ".join(columnas)
        filas = d1.consultar(f"SELECT {lista} FROM {tabla} GROUP BY {lista} HAVING COUNT(*) > 1").filas
        resultado[tabla] = len(filas)
    return resultado


def ultimas_corridas(d1: BaseD1) -> dict[str, dict[str, list[dict]]]:
    """Las últimas 3 corridas de cada fuente de cada grupo, de la más reciente a la más antigua."""
    filas = d1.consultar(
        "SELECT grupo, fuente, inicio_utc, estado, filas_leidas, filas_escritas, error FROM ("
        "SELECT *, ROW_NUMBER() OVER (PARTITION BY grupo, fuente ORDER BY inicio_utc DESC) AS orden FROM etl_runs"
        ") WHERE orden <= ? ORDER BY grupo, fuente, inicio_utc DESC", [CORRIDAS_POR_FUENTE]).filas
    resultado: dict[str, dict[str, list[dict]]] = {grupo: {} for grupo in GRUPOS}
    for f in filas:
        resultado.setdefault(f["grupo"], {}).setdefault(f["fuente"], []).append(
            {c: f[c] for c in ("inicio_utc", "estado", "filas_leidas", "filas_escritas", "error")})
    return resultado


def construir(d1: BaseD1, ahora_utc: datetime) -> dict:
    return {
        "pares_sismos_duplicados": pares_sismos_duplicados(d1, ahora_utc),
        "claves_duplicadas": claves_duplicadas(d1),
        "ultimas_corridas": ultimas_corridas(d1),
    }


def _hay_problemas(informe: dict) -> bool:
    return informe["pares_sismos_duplicados"]["cantidad"] > 0 or any(informe["claves_duplicadas"].values())


def ejecutar(d1: BaseD1, ahora_utc: datetime | None = None) -> int:
    """Imprime el informe en JSON y devuelve el código de salida (0 limpio, 1 con duplicados o error de lectura)."""
    try:
        informe = construir(d1, ahora_utc or datetime.now(timezone.utc))
    except Exception as exc:  # ErrorD1 o red: no hay informe que mostrar
        print(limpiar_texto(f"No se pudo leer D1: {type(exc).__name__}: {exc}"), file=sys.stderr)
        return 1
    print(json.dumps(informe, ensure_ascii=False, indent=2, sort_keys=True))
    return 1 if _hay_problemas(informe) else 0


def main(argv: list[str] | None = None, d1: BaseD1 | None = None, ahora_utc: datetime | None = None) -> int:
    argparse.ArgumentParser(prog="python -m etl.verificar",
                            description="Verifica duplicados y las últimas corridas del ETL en D1.").parse_args(argv)
    if d1 is not None:
        return ejecutar(d1, ahora_utc)
    valores = {nombre: secreto(nombre) for nombre in SECRETOS_CLOUDFLARE}
    faltan = [nombre for nombre, valor in valores.items() if not valor]
    if faltan:
        print(f"Falta la variable de entorno: {', '.join(faltan)}", file=sys.stderr)
        return 2
    with crear_cliente() as cliente:
        return ejecutar(D1Rest(valores["CLOUDFLARE_ACCOUNT_ID"], valores["D1_DATABASE_ID"],
                               valores["CLOUDFLARE_API_TOKEN"], cliente), ahora_utc)


if __name__ == "__main__":
    sys.exit(main())
