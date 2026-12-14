"""Piezas comunes de la emisión y la evaluación: fechas, huellas SHA-256, asignación de celdas y conexión."""
from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from etl.etas import rejilla as rj

LIMA = timedelta(hours=5)
FORMATO_UTC = "%Y-%m-%dT%H:%M:%SZ"
RUTA_ASIGNACION = Path(__file__).with_name("asignacion_celdas.json")
VARIABLE_BASE = "DATABASE_URL"


class ErrorPronostico(Exception):
    """Error que se informa en una línea y termina el programa con código distinto de 0."""


def texto_utc(fecha: datetime) -> str:
    """Instante a texto `AAAA-MM-DDTHH:MM:SSZ` (sin zona = UTC; se truncan los segundos fraccionarios)."""
    if fecha.tzinfo is not None:
        fecha = fecha.astimezone(timezone.utc).replace(tzinfo=None)
    return fecha.strftime(FORMATO_UTC)


def fecha_utc(texto: str) -> datetime:
    """Texto `AAAA-MM-DDTHH:MM:SSZ` a datetime UTC con zona."""
    return datetime.strptime(texto, FORMATO_UTC).replace(tzinfo=timezone.utc)


def ahora_utc() -> datetime:
    """Instante actual en UTC, truncado al segundo."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def inicio_mes_lima(anio: int, mes: int) -> datetime:
    """Día 1 a las 00:00 de Lima (UTC−5, sin horario de verano), en UTC."""
    return datetime(anio, mes, 1, tzinfo=timezone.utc) + LIMA


def mes_siguiente(anio: int, mes: int) -> tuple[int, int]:
    return (anio + 1, 1) if mes == 12 else (anio, mes + 1)


def ventana_mes(anio: int, mes: int) -> tuple[datetime, datetime]:
    """Ventana del mes calendario de Lima: inicio y fin exclusivo, en UTC."""
    return inicio_mes_lima(anio, mes), inicio_mes_lima(*mes_siguiente(anio, mes))


def mes_lima(fecha: datetime) -> tuple[int, int]:
    """Año y mes de Lima de un instante UTC."""
    local = fecha.astimezone(timezone.utc) - LIMA
    return local.year, local.month


def sha256_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def json_canonico(obj) -> str:
    """JSON canónico: claves ordenadas, sin espacios y sin escapar caracteres no ASCII."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _num(x) -> str:
    """Número a texto con `repr` de float de Python; vacío si falta (NaN o None)."""
    if x is None:
        return ""
    v = float(x)
    return "" if math.isnan(v) else repr(v)


def texto_tiempo(ts) -> str:
    """Instante del catálogo (Timestamp UTC sin zona) a ISO con sufijo Z, con fracción solo si la tiene."""
    return pd.Timestamp(ts).isoformat() + "Z"


def hash_catalogo(df: pd.DataFrame) -> str:
    """SHA-256 de las filas `tiempo|lat|lon|prof|mag`, una por línea, ordenadas por tiempo (y el resto, en empate)."""
    filas = [
        (pd.Timestamp(t), float(la), float(lo), d, float(m))
        for t, la, lo, d, m in zip(df["time"], df["latitude"], df["longitude"], df["depth"], df["magnitude"])
    ]
    filas.sort(key=lambda f: (f[0], f[1], f[2], -1.0 if f[3] is None or pd.isna(f[3]) else float(f[3]), f[4]))
    return sha256_texto("".join(f"{texto_tiempo(t)}|{_num(la)}|{_num(lo)}|{_num(d)}|{_num(m)}\n" for t, la, lo, d, m in filas))


def instante_catalogo(instante: datetime) -> pd.Timestamp:
    """Instante (sin zona = UTC) como Timestamp UTC sin zona, la forma de la columna `time` del catálogo."""
    if instante.tzinfo is not None:
        instante = instante.astimezone(timezone.utc).replace(tzinfo=None)
    return pd.Timestamp(instante)


def ordenar_catalogo(df: pd.DataFrame) -> pd.DataFrame:
    """Catálogo en orden canónico (tiempo, lat, lon, prof, mag): el ajuste no depende del orden de la API."""
    return df.sort_values(["time", "latitude", "longitude", "depth", "magnitude"], kind="mergesort", na_position="first").reset_index(drop=True)


def anteriores_a(df: pd.DataFrame, instante: datetime) -> pd.DataFrame:
    """Sismos con instante estrictamente anterior a `instante` (UTC)."""
    return df.loc[pd.to_datetime(df["time"]) < instante_catalogo(instante)].reset_index(drop=True)


def cargar_asignacion(ruta: Path = RUTA_ASIGNACION) -> list[str | None]:
    """Código de departamento (o None) de cada celda de la rejilla, en el orden de los índices."""
    asignacion = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if not isinstance(asignacion, list) or len(asignacion) != rj.N_CELDAS:
        raise ErrorPronostico(f"{ruta} debe tener {rj.N_CELDAS} elementos")
    return asignacion


def hash_asignacion(asignacion: list[str | None]) -> str:
    return sha256_texto(json_canonico(list(asignacion)))


def codigos_departamento(asignacion: list[str | None]) -> list[str]:
    return sorted({c for c in asignacion if c is not None})


def celdas_por_codigo(asignacion: list[str | None]) -> dict[str, np.ndarray]:
    """Índices de celda de cada código de departamento."""
    arr = np.array([c if c is not None else "" for c in asignacion], dtype=object)
    return {c: np.flatnonzero(arr == c) for c in codigos_departamento(asignacion)}


def url_base() -> str:
    """URL de PostgreSQL desde `DATABASE_URL`; nunca se imprime."""
    valor = (os.environ.get(VARIABLE_BASE) or "").strip()
    if not valor:
        raise ErrorPronostico(f"Falta la variable de entorno {VARIABLE_BASE}")
    return valor


def conectar():
    """Conexión de PostgreSQL sin autocommit (una transacción por operación). Los errores no muestran la URL."""
    import psycopg2

    try:
        conexion = psycopg2.connect(url_base(), connect_timeout=20)
    except psycopg2.Error:
        raise ErrorPronostico("No se pudo conectar con PostgreSQL (revisar DATABASE_URL)") from None
    conexion.autocommit = False
    return conexion


def mensaje_pg(exc: Exception) -> str:
    """Mensaje de un error de PostgreSQL sin datos de conexión: código SQLSTATE y mensaje principal."""
    diag = getattr(exc, "diag", None)
    primario = getattr(diag, "message_primary", None) if diag is not None else None
    codigo = getattr(exc, "pgcode", None)
    return f"PostgreSQL respondió con error {codigo or ''}: {primario or type(exc).__name__}".strip()


def escribir_huella(directorio: Path, ventana_inicio: datetime, seccion: str, entrada: dict, clave: tuple[str, ...]) -> Path:
    """Añade o reemplaza `entrada` en la lista `seccion` de `DIR/AAAA-MM.json` (mes de Lima de la ventana).

    Dos entradas son la misma si coinciden en los campos de `clave`. El archivo queda con claves ordenadas.
    """
    anio, mes = mes_lima(ventana_inicio)
    ruta = Path(directorio) / f"{anio:04d}-{mes:02d}.json"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    datos = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
    datos.setdefault("ventana", f"{anio:04d}-{mes:02d}")
    lista = [e for e in datos.get(seccion, []) if tuple(e.get(k) for k in clave) != tuple(entrada.get(k) for k in clave)]
    lista.append(entrada)
    lista.sort(key=lambda e: tuple(str(e.get(k)) for k in clave))
    datos[seccion] = lista
    ruta.write_text(json.dumps(datos, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return ruta
