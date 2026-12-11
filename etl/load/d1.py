"""Cliente de Cloudflare D1 (REST y SQLite local), esquema y escritura mínima (upsert)."""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx

from etl.common.errores import ErrorD1
from etl.common.logs import limpiar_texto, log_evento
from etl.common.lote import Lote

# D1 admite como máximo 100 parámetros por consulta. Otra base puede declarar los suyos con los atributos
# `max_parametros` y `max_filas` (ver `etl.load.pg.PgBase`); `upsert` los usa si existen.
MAX_PARAMETROS = 100
_RE_IDENTIFICADOR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RUTA_ESQUEMA = Path(__file__).with_name("esquema.sql")


@dataclass
class ResultadoD1:
    """Filas devueltas por una consulta, filas que cambió y filas que D1 cobra como escritas.

    `escrituras` incluye las filas de índices (la clave primaria de texto y cada `CREATE INDEX`),
    por eso suele ser mayor que `cambios`: es lo que consume la cuota diaria del plan gratis.
    """

    filas: list[dict]
    cambios: int
    escrituras: int = 0


class BaseD1(Protocol):
    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1: ...


_RE_ESCRITURA = re.compile(r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM)\s+([A-Za-z_]\w*)", re.I)


@lru_cache(maxsize=1)
def _indices_por_tabla() -> dict[str, int]:
    """Cantidad de índices de cada tabla del esquema, incluido el autoíndice de su clave primaria.

    Se deriva de `esquema.sql` sobre una SQLite en memoria: una `INTEGER PRIMARY KEY` es el propio
    rowid y no genera índice, y una clave de texto o compuesta sí. Así D1Local y el respaldo de D1Rest
    comparten una sola fuente de verdad.
    """
    conn = sqlite3.connect(":memory:")
    for sentencia in _sentencias_esquema():
        conn.execute(sentencia)
    tablas = [f[0] for f in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {t: len(conn.execute(f"PRAGMA index_list({t})").fetchall()) for t in tablas}


def costo_por_fila(tabla: str) -> int:
    """Escrituras que D1 cobra por cada fila nueva de la tabla: la fila más una por cada índice."""
    return 1 + _indices_por_tabla().get(tabla, 0)


def estimar_escrituras(sql: str, cambios: int) -> int:
    """Estimación de las escrituras de D1: cambios x (1 + índices de la tabla). Sin tabla conocida, los cambios."""
    coincidencia = _RE_ESCRITURA.match(sql)
    return cambios * costo_por_fila(coincidencia.group(1)) if coincidencia else cambios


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
        self.escrituras_d1 = 0  # acumulado de escrituras que D1 cobra en las consultas de este cliente

    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1:
        for intento in range(1, self.INTENTOS + 1):
            try:
                resultado = self._una_vez(sql, params)
                self.escrituras_d1 += resultado.escrituras
                return resultado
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
        meta = primero.get("meta") or {}
        cambios = int(meta.get("changes") or 0)
        # `rows_written` es lo que cobra D1; si la respuesta no lo trae se estima con los índices.
        escrituras = meta.get("rows_written")
        return ResultadoD1(
            filas=list(primero.get("results") or []),
            cambios=cambios,
            escrituras=int(escrituras) if escrituras is not None else estimar_escrituras(sql, cambios),
        )


class D1Local:
    """D1 simulada con SQLite, para pruebas y ejecuciones locales."""

    # `IS DISTINCT FROM` existe desde SQLite 3.39; con una versión anterior se usa su equivalente `IS NOT`.
    distinto = "IS DISTINCT FROM" if sqlite3.sqlite_version_info >= (3, 39, 0) else "IS NOT"

    def __init__(self, ruta: str = ":memory:"):
        self._conn = sqlite3.connect(ruta)
        self._conn.row_factory = sqlite3.Row
        self.escrituras_d1 = 0  # acumulado de escrituras estimadas (ver `estimar_escrituras`)

    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1:
        antes = self._conn.total_changes
        try:
            cursor = self._conn.execute(sql, [_param(p) for p in (params or [])])
            filas = [dict(f) for f in cursor.fetchall()]
            self._conn.commit()
        except sqlite3.Error as exc:
            raise ErrorD1(limpiar_texto(f"Error de SQLite local: {exc}")) from None
        cambios = self._conn.total_changes - antes
        escrituras = estimar_escrituras(sql, cambios)
        self.escrituras_d1 += escrituras
        return ResultadoD1(filas=filas, cambios=cambios, escrituras=escrituras)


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

    La comparación usa `IS DISTINCT FROM` (PostgreSQL y SQLite 3.39+; la base puede cambiarla con su atributo
    `distinto`). Si el lote repite una clave queda solo la última fila con esa clave: PostgreSQL no admite que
    un mismo `INSERT ... ON CONFLICT DO UPDATE` toque dos veces la misma fila, y en SQLite el resultado final
    era el mismo (gana la última).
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
    filas = list({tuple(fila.get(c) for c in lote.clave): fila for fila in lote.filas}.values())

    comparables = [c for c in columnas if c not in lote.clave and c not in lote.columnas_sin_comparar]
    if comparables:
        # Al cambiar la fila se asignan también las columnas sin comparar (p. ej. `actualizado_utc`).
        distinto = getattr(d1, "distinto", "IS DISTINCT FROM")
        asignadas = [c for c in columnas if c not in lote.clave]
        asignaciones = ", ".join(f"{c} = excluded.{c}" for c in asignadas)
        cambios = " OR ".join(f"{tabla}.{c} {distinto} excluded.{c}" for c in comparables)
        accion = f"DO UPDATE SET {asignaciones} WHERE {cambios}"
    else:
        accion = "DO NOTHING"

    por_trozo = max(1, getattr(d1, "max_parametros", MAX_PARAMETROS) // len(columnas))
    max_filas = getattr(d1, "max_filas", None)
    if max_filas:
        por_trozo = min(por_trozo, max_filas)
    marcas = "(" + ", ".join("?" for _ in columnas) + ")"
    escritas = 0
    for i in range(0, len(filas), por_trozo):
        trozo = filas[i:i + por_trozo]
        sql = (f"INSERT INTO {tabla} ({', '.join(columnas)}) VALUES {', '.join([marcas] * len(trozo))} "
               f"ON CONFLICT ({', '.join(lote.clave)}) {accion}")
        params = [fila.get(c) for fila in trozo for c in columnas]
        escritas += d1.consultar(sql, params).cambios
    log_evento("d1_upsert", fuente=lote.fuente, tabla=tabla, filas_lote=len(lote.filas), filas_escritas=escritas)
    return escritas
