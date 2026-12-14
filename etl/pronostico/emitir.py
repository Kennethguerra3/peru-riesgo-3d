"""Emite el pronóstico mensual de sismos y lo guarda en PostgreSQL (registro de solo inserción).

Uso: python -m etl.pronostico.emitir [--ventana AAAA-MM] [--huellas estado/pronosticos] [--seco]

Por omisión la ventana es el mes calendario siguiente en hora de Lima. Se niega (código 2) si la ventana ya
empezó. Si la emisión ya existe, avisa y sale con 0 sin escribir. `--seco` calcula e imprime un resumen sin
tocar la base. La URL de la base se lee de `DATABASE_URL` y nunca se imprime.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from etl.etas.catalogo import URL_HISTORIA, cargar_historia
from etl.pronostico import comun, modelo

PLAZO = "mes"
_VENTANA = re.compile(r"^(\d{4})-(\d{2})$")

try:
    from psycopg2.extras import execute_values
except ImportError:  # pragma: no cover (psycopg2 está en requirements.txt)
    execute_values = None


@dataclass
class Emision:
    """Cabecera y filas de una emisión, listas para escribir."""

    emision_id: str
    emitido_utc: str
    ventana_inicio_utc: str
    ventana_fin_utc: str
    catalogo_hasta_utc: str
    catalogo_n: int
    catalogo_hash: str
    hash_parametros: str
    hash_contenido: str
    filas: list[dict]
    ajuste: modelo.Ajuste

    def huella(self) -> dict:
        return {
            "emision_id": self.emision_id,
            "hash_parametros": self.hash_parametros,
            "hash_contenido": self.hash_contenido,
            "catalogo_hash": self.catalogo_hash,
            "catalogo_n": self.catalogo_n,
            "emitido_utc": self.emitido_utc,
        }


def ventana_por_omision(emitido: datetime) -> tuple[datetime, datetime]:
    """Mes calendario de Lima siguiente al de `emitido`."""
    return comun.ventana_mes(*comun.mes_siguiente(*comun.mes_lima(emitido)))


def ventana_de_texto(texto: str) -> tuple[datetime, datetime]:
    m = _VENTANA.match(texto or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise comun.ErrorPronostico(f"--ventana debe ser AAAA-MM (se recibió {texto!r})")
    return comun.ventana_mes(int(m.group(1)), int(m.group(2)))


def id_emision(ventana_inicio_utc: str) -> str:
    return f"{modelo.modelo_version()}|{PLAZO}|{ventana_inicio_utc}"


def preparar(catalogo: pd.DataFrame, emitido: datetime, ventana: tuple[datetime, datetime], asignacion: list[str | None]) -> Emision:
    """Calcula la emisión de `ventana` con los sismos anteriores a `emitido`. Falla si la ventana ya empezó."""
    emitido = emitido.replace(microsecond=0)
    inicio, fin = ventana
    if not emitido < inicio:
        raise comun.ErrorPronostico(
            f"La ventana {comun.texto_utc(inicio)} ya empezó (emisión {comun.texto_utc(emitido)}): no se emite hacia atrás"
        )
    if comun.hash_asignacion(asignacion) != modelo.PARAMETROS["asignacion_departamentos"]["sha256_json_canonico"]:
        raise comun.ErrorPronostico("asignacion_celdas.json no coincide con la huella de los parámetros del modelo")
    previos = comun.ordenar_catalogo(comun.anteriores_a(catalogo, emitido))
    if previos.empty:
        raise comun.ErrorPronostico("El catálogo no tiene sismos anteriores a la emisión")
    ajuste = modelo.ajustar(previos)
    filas = modelo.filas_de_ajuste(ajuste, (fin - inicio).total_seconds() / 86_400.0, asignacion)
    inicio_txt = comun.texto_utc(inicio)
    return Emision(
        emision_id=id_emision(inicio_txt),
        emitido_utc=comun.texto_utc(emitido),
        ventana_inicio_utc=inicio_txt,
        ventana_fin_utc=comun.texto_utc(fin),
        catalogo_hasta_utc=comun.texto_utc(pd.Timestamp(previos["time"].max()).to_pydatetime()),
        catalogo_n=int(len(previos)),
        catalogo_hash=comun.hash_catalogo(previos),
        hash_parametros=modelo.hash_parametros(),
        hash_contenido=modelo.hash_contenido(filas),
        filas=filas,
        ajuste=ajuste,
    )


def resumen(e: Emision) -> str:
    """Resumen legible de la emisión (sin datos de conexión)."""
    a = e.ajuste
    lineas = [
        f"Emisión {e.emision_id}",
        f"  emitido_utc        {e.emitido_utc}",
        f"  ventana            {e.ventana_inicio_utc} a {e.ventana_fin_utc} (exclusivo)",
        f"  catálogo           {e.catalogo_n} sismos hasta {e.catalogo_hasta_utc}; {a.n_principales} principales",
        f"  catalogo_hash      {e.catalogo_hash}",
        f"  hash_parametros    {e.hash_parametros}",
        f"  hash_contenido     {e.hash_contenido}",
        f"  filas              {len(e.filas)}",
        f"  tasa M≥4,5 y M≥5   {'escala de hoy' if a.recalibrada else 'respaldo 1965-2018'} ({a.periodos[5.0][0]}-{a.periodos[5.0][1]})",
        "  País (PE):  M≥   tasa_total/año  tasa_principal/año  tasa_esperada  probabilidad",
    ]
    pais = {f["mag_min"]: f for f in e.filas if f["unidad_tipo"] == "pais"}
    for m in modelo.MAGNITUDES:
        f = pais[m]
        lineas.append(
            f"              {m:<4} {a.tasa_total[m]:>15.3f} {a.tasa_principal[m]:>19.3f} {f['tasa_esperada']:>14.3f} {f['probabilidad']:>13.4f}"
        )
    return "\n".join(lineas)


def insertar_filas(cursor, e: Emision) -> None:
    """Inserta las filas de la emisión con `execute_values`."""
    valores = [
        (e.emision_id, e.emitido_utc, modelo.modelo_version(), e.hash_parametros, e.ventana_inicio_utc, e.ventana_fin_utc,
         f["unidad_tipo"], f["unidad"], f["mag_min"], f["tasa_esperada"], f["probabilidad"])
        for f in e.filas
    ]
    execute_values(
        cursor,
        "INSERT INTO pron_emitidos (emision_id, emitido_utc, modelo_version, hash_parametros, ventana_inicio_utc,"
        " ventana_fin_utc, unidad_tipo, unidad, mag_min, tasa_esperada, probabilidad) VALUES %s",
        valores,
        page_size=1000,
    )


def guardar(conexion, e: Emision) -> tuple[bool, dict]:
    """Escribe la emisión en una sola transacción. Devuelve (escrita, huella); si ya existía, (False, huella guardada)."""
    with conexion:
        with conexion.cursor() as cur:
            cur.execute("SELECT hash_parametros FROM pron_modelos WHERE modelo = %s AND version = %s", (modelo.MODELO, modelo.VERSION))
            registrado = cur.fetchone()
            if registrado is not None and registrado[0] != e.hash_parametros:
                raise comun.ErrorPronostico(
                    f"{modelo.modelo_version()} ya está registrado con otros parámetros: cambiar la versión del modelo"
                )
            cur.execute(
                "SELECT emision_id, hash_parametros, hash_contenido, catalogo_hash, catalogo_n, emitido_utc"
                " FROM pron_emisiones WHERE emision_id = %s",
                (e.emision_id,),
            )
            previa = cur.fetchone()
            if previa is not None:
                claves = ("emision_id", "hash_parametros", "hash_contenido", "catalogo_hash", "catalogo_n", "emitido_utc")
                return False, dict(zip(claves, previa))
            if registrado is None:
                cur.execute(
                    "INSERT INTO pron_modelos (modelo, version, hash_parametros, parametros_json, rol, registrado_utc, commit_git, nota)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (modelo.MODELO, modelo.VERSION, e.hash_parametros, modelo.parametros_json(), modelo.ROL, e.emitido_utc,
                     os.environ.get("GITHUB_SHA") or None, "Referencia y campeón inicial (registro prospectivo v1)"),
                )
            cur.execute(
                "SELECT hash_contenido FROM pron_emisiones WHERE modelo = %s AND version = %s AND plazo = %s AND ventana_inicio_utc < %s"
                " ORDER BY ventana_inicio_utc DESC LIMIT 1",
                (modelo.MODELO, modelo.VERSION, PLAZO, e.ventana_inicio_utc),
            )
            anterior = cur.fetchone()
            cur.execute(
                "INSERT INTO pron_emisiones (emision_id, modelo, version, hash_parametros, emitido_utc, plazo, ventana_inicio_utc,"
                " ventana_fin_utc, catalogo_hasta_utc, catalogo_n, catalogo_hash, filas, hash_contenido, hash_anterior, run_id)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (e.emision_id, modelo.MODELO, modelo.VERSION, e.hash_parametros, e.emitido_utc, PLAZO, e.ventana_inicio_utc,
                 e.ventana_fin_utc, e.catalogo_hasta_utc, e.catalogo_n, e.catalogo_hash, len(e.filas), e.hash_contenido,
                 anterior[0] if anterior else None, None),
            )
            insertar_filas(cur, e)
    return True, e.huella()


def principal(argv: list[str] | None = None, ahora: datetime | None = None, catalogo: pd.DataFrame | None = None, conectar=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.pronostico.emitir", description="Emite el pronóstico mensual de sismos.")
    parser.add_argument("--ventana", help="mes de la ventana, AAAA-MM (por omisión, el mes siguiente de Lima)")
    parser.add_argument("--huellas", type=Path, help="carpeta de huellas (p. ej. estado/pronosticos)")
    parser.add_argument("--seco", action="store_true", help="calcula e imprime un resumen sin escribir en la base")
    args = parser.parse_args(argv)
    try:
        emitido = (ahora or comun.ahora_utc()).replace(microsecond=0)
        ventana = ventana_de_texto(args.ventana) if args.ventana else ventana_por_omision(emitido)
        if not emitido < ventana[0]:
            raise comun.ErrorPronostico(f"La ventana {comun.texto_utc(ventana[0])} ya empezó: no se emite hacia atrás")
        datos = catalogo if catalogo is not None else cargar_historia(URL_HISTORIA)
        e = preparar(datos, emitido, ventana, comun.cargar_asignacion())
        print(resumen(e))
        if args.seco:
            print("Modo seco: no se escribió en la base ni en las huellas.")
            return 0
        conexion = (conectar or comun.conectar)()
        try:
            escrita, huella = guardar(conexion, e)
        finally:
            conexion.close()
        if escrita:
            print(f"Emisión guardada: {len(e.filas)} filas.")
        else:
            print(f"Aviso: la emisión {e.emision_id} ya existe; no se escribió nada.")
        if args.huellas:
            ruta = comun.escribir_huella(args.huellas, ventana[0], "emisiones", huella, ("emision_id",))
            print(f"Huella en {ruta.as_posix()}")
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
