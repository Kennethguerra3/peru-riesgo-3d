"""Cliente de Cloudflare D1 (REST y SQLite local), esquema y escritura mínima (upsert)."""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from etl.common.errores import ErrorD1
from etl.common.logs import limpiar_texto, log_evento
from etl.common.lote import Lote

# D1 admite como máximo 100 parámetros por consulta.
MAX_PARAMETROS = 100
_RE_IDENTIFICADOR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RUTA_ESQUEMA = Path(__file__).with_name("esquema.sql")


@dataclass
class ResultadoD1:
    """Filas devueltas por una consulta y cantidad de filas que cambió."""

    filas: list[dict]
    cambios: int


class BaseD1(Protocol):
    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1: ...


def _param(valor: Any) -> Any:
    """D1 recibe JSON: los booleanos se guardan como 0 y 1."""
    return int(valor) if isinstance(valor, bool) else valor


class _ErrorReintentable(ErrorD1):
    """Error transitorio de D1 (límite de uso, 5xx o red): vale la pena reintentar."""


class D1Rest:
    """Cliente de la API HTTP de D1 (exige un token con permiso D1:Edit para escribir).

    Reintenta ante HTTP 429, 5xx, error de red y código 7429 de D1: hasta `INTENTOS` intentos
    en total, con espera de 1 s y 2 s entre ellos (`espera` es inyectable para las pruebas).
    """

    INTENTOS = 3

    def __init__(self, cuenta: str, base: str, token: str, cliente: httpx.Client,
                 espera: Callable[[float], None] = time.sleep):
        self._url = f"https://api.cloudflare.com/client/v4/accounts/{cuenta}/d1/database/{base}/query"
        self._token = token
        self._cliente = cliente
        self._espera = espera

    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1:
        for intento in range(1, self.INTENTOS + 1):
            try:
                return self._una_vez(sql, params)
            except _ErrorReintentable as exc:
                if intento == self.INTENTOS:
                    raise ErrorD1(str(exc)) from None
                self._espera(2 ** (intento - 1))
        raise AssertionError("inalcanzable")  # pragma: no cover

    def _una_vez(self, sql: str, params: list | None) -> ResultadoD1:
        cuerpo = {"sql": sql, "params": [_param(p) for p in (params or [])]}
        try:
            resp = self._cliente.post(self._url, json=cuerpo, headers={"Authorization": f"Bearer {self._token}"})
        except httpx.HTTPError as exc:
            raise _ErrorReintentable(limpiar_texto(f"Error de red al llamar a D1: {exc}")) from None
        try:
            datos = resp.json()
        except ValueError:
            datos = None
        if resp.status_code // 100 != 2 or not isinstance(datos, dict) or not datos.get("success"):
            errores = datos.get("errors") if isinstance(datos, dict) else None
            detalle = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errores or [])
            mensaje = limpiar_texto(f"D1 respondió con error (HTTP {resp.status_code}): {detalle or 'sin detalle'}")
            codigos = {e.get("code") for e in errores or [] if isinstance(e, dict)}
            if resp.status_code == 429 or resp.status_code >= 500 or 7429 in codigos:
                raise _ErrorReintentable(mensaje)
            raise ErrorD1(mensaje)
        resultados = datos.get("result") or []
        primero = resultados[0] if resultados else {}
        if not primero.get("success", True):
            raise ErrorD1(limpiar_texto("D1 devolvió un resultado sin éxito"))
        return ResultadoD1(
            filas=list(primero.get("results") or []),
            cambios=int((primero.get("meta") or {}).get("changes") or 0),
        )


class D1Local:
    """D1 simulada con SQLite, para pruebas y ejecuciones locales."""

    def __init__(self, ruta: str = ":memory:"):
        self._conn = sqlite3.connect(ruta)
        self._conn.row_factory = sqlite3.Row

    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1:
        antes = self._conn.total_changes
        try:
            cursor = self._conn.execute(sql, [_param(p) for p in (params or [])])
            filas = [dict(f) for f in cursor.fetchall()]
            self._conn.commit()
        except sqlite3.Error as exc:
            raise ErrorD1(limpiar_texto(f"Error de SQLite local: {exc}")) from None
        return ResultadoD1(filas=filas, cambios=self._conn.total_changes - antes)


def _sentencias_esquema() -> list[str]:
    texto = "\n".join(l for l in _RUTA_ESQUEMA.read_text(encoding="utf-8").splitlines()
                      if not l.lstrip().startswith("--"))
    return [s.strip() for s in texto.split(";") if s.strip()]


def aplicar_esquema(d1: BaseD1) -> None:
    """Crea las tablas e índices que falten; no escribe filas."""
    for sentencia in _sentencias_esquema():
        d1.consultar(sentencia)


def _validar_identificador(nombre: str) -> str:
    if not _RE_IDENTIFICADOR.match(nombre):
        raise ValueError(f"Nombre de tabla o columna no válido: {nombre!r}")
    return nombre


def upsert(d1: BaseD1, lote: Lote) -> int:
    """Inserta o actualiza las filas del lote por trozos y devuelve cuántas filas se escribieron.

    Una fila existente solo se actualiza si cambia alguna columna que no sea clave ni esté en
    `columnas_sin_comparar`; repetir el mismo lote escribe 0 filas. Al actualizar se asignan todas las
    columnas no clave del lote, también las sin comparar.
    """
    if not lote.filas:
        return 0
    tabla = _validar_identificador(lote.tabla)
    columnas = sorted({c for fila in lote.filas for c in fila})
    for c in [*columnas, *lote.clave]:
        _validar_identificador(c)
    faltantes = [c for c in lote.clave if c not in columnas]
    if faltantes:
        raise ValueError(f"Faltan columnas de la clave en las filas: {faltantes}")

    comparables = [c for c in columnas if c not in lote.clave and c not in lote.columnas_sin_comparar]
    if comparables:
        # Al cambiar la fila se asignan también las columnas sin comparar (p. ej. `actualizado_utc`).
        asignadas = [c for c in columnas if c not in lote.clave]
        asignaciones = ", ".join(f"{c} = excluded.{c}" for c in asignadas)
        cambios = " OR ".join(f"{tabla}.{c} IS NOT excluded.{c}" for c in comparables)
        accion = f"DO UPDATE SET {asignaciones} WHERE {cambios}"
    else:
        accion = "DO NOTHING"

    por_trozo = max(1, MAX_PARAMETROS // len(columnas))
    marcas = "(" + ", ".join("?" for _ in columnas) + ")"
    escritas = 0
    for i in range(0, len(lote.filas), por_trozo):
        trozo = lote.filas[i:i + por_trozo]
        sql = (f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES {', '.join([marcas] * len(trozo))} "
               f"ON CONFLICT ({', '.join(lote.clave)}) {accion}")
        params = [fila.get(c) for fila in trozo for c in columnas]
        escritas += d1.consultar(sql, params).cambios
    log_evento("d1_upsert", fuente=lote.fuente, tabla=tabla, filas_lote=len(lote.filas), filas_escritas=escritas)
    return escritas
