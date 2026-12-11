"""Cliente de PostgreSQL con el mismo protocolo que D1 (`BaseD1.consultar`), sobre psycopg2.

- Las consultas del ETL usan marcadores `?` (estilo SQLite/D1); aquí se traducen a `%s` fuera de los literales y
  comentarios, y todo `%` se duplica porque psycopg2 interpreta el texto completo de la consulta.
- Cada consulta tiene efecto inmediato (autocommit): no quedan transacciones abiertas entre pasos.
- Ante errores de conexión (`OperationalError`, `InterfaceError`) se cierra la conexión, se espera y se reintenta,
  igual que `D1Rest` con los errores de red. Los demás errores de PostgreSQL no se reintentan.
- Los mensajes de error pasan por `limpiar_texto` y además ocultan host, usuario, contraseña, base y puerto de la
  cadena de conexión, y las direcciones IP: nunca llegan a `etl_runs` ni a los logs.
- PostgreSQL no tiene cupo de escrituras: `escrituras` es igual a `cambios` y `con_cupo` es False.
"""
from __future__ import annotations

import re
import time
from decimal import Decimal
from typing import Any, Callable

import psycopg2
import psycopg2.extensions

from etl.common.errores import ErrorD1
from etl.common.logs import limpiar_texto
from etl.load.d1 import ResultadoD1, _param

# PostgreSQL admite hasta 65 535 parámetros por consulta; los lotes se parten además en 1000 filas.
MAX_PARAMETROS_PG = 65_535
MAX_FILAS_PG = 1_000

_RE_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\((?=[0-9A-Fa-f:]*:)[0-9A-Fa-f:]{3,}\)")
_RE_SERVIDOR = re.compile(r'(server at |host )"[^"]*"', re.I)


def traducir_marcadores(sql: str) -> str:
    """Pasa los `?` a `%s` y duplica cada `%`, sin tocar los `?` dentro de literales, identificadores o comentarios."""
    salida: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c in ("'", '"'):                        # literal de texto o identificador entre comillas
            fin = i + 1
            while fin < n:
                if sql[fin] == c:
                    if fin + 1 < n and sql[fin + 1] == c:   # comilla escapada ('')
                        fin += 2
                        continue
                    break
                fin += 1
            salida.append(sql[i:fin + 1].replace("%", "%%"))
            i = fin + 1
        elif sql.startswith("--", i):              # comentario de línea
            fin = sql.find("\n", i)
            fin = n if fin == -1 else fin
            salida.append(sql[i:fin].replace("%", "%%"))
            i = fin
        elif sql.startswith("/*", i):              # comentario de bloque
            fin = sql.find("*/", i + 2)
            fin = n if fin == -1 else fin + 2
            salida.append(sql[i:fin].replace("%", "%%"))
            i = fin
        else:
            salida.append("%s" if c == "?" else "%%" if c == "%" else c)
            i += 1
    return "".join(salida)


def _valor(v: Any) -> Any:
    """`numeric` llega como Decimal (p. ej. SUM de bigint): se devuelve como int o float, igual que SQLite."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def _partes_sensibles(dsn: str) -> list[str]:
    """Valores de la cadena de conexión que no deben aparecer en un mensaje (de más largo a más corto)."""
    partes = {dsn}
    try:
        datos = psycopg2.extensions.parse_dsn(dsn)
    except psycopg2.Error:
        datos = {}
    for clave in ("host", "hostaddr", "user", "password", "dbname", "port"):
        valor = str(datos.get(clave) or "")
        partes.update(p for p in valor.split(",") if len(p) >= 4)
    return sorted(partes, key=len, reverse=True)


def _conectar(dsn: str):
    conexion = psycopg2.connect(dsn, connect_timeout=20)
    conexion.autocommit = True
    return conexion


class PgBase:
    """Base PostgreSQL que cumple `BaseD1`; la conexión se abre en la primera consulta."""

    INTENTOS = 3
    max_parametros = MAX_PARAMETROS_PG
    max_filas = MAX_FILAS_PG
    distinto = "IS DISTINCT FROM"
    con_cupo = False   # sin cupo diario de escrituras (ver `etl.cargas_unicas.cupo_del_dia`)

    def __init__(self, dsn: str, conectar: Callable[[str], Any] = _conectar,
                 espera: Callable[[float], None] = time.sleep):
        self._dsn = dsn
        self._conectar = conectar
        self._espera = espera
        self._conn = None
        self._sensibles = _partes_sensibles(dsn)
        self.escrituras_d1 = 0  # acumulado de filas escritas (en PostgreSQL, igual a los cambios)

    def consultar(self, sql: str, params: list | None = None) -> ResultadoD1:
        if params:
            texto, valores = traducir_marcadores(sql), [_param(p) for p in params]
        else:
            texto, valores = sql, None   # sin parámetros psycopg2 no interpreta `%` ni `?`
        for intento in range(1, self.INTENTOS + 1):
            try:
                resultado = self._una_vez(texto, valores)
                self.escrituras_d1 += resultado.escrituras
                return resultado
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
                self.cerrar()
                if intento == self.INTENTOS:
                    raise ErrorD1(self._mensaje("Error de conexión con PostgreSQL", exc)) from None
                self._espera(2 ** (intento - 1))
            except psycopg2.Error as exc:
                raise ErrorD1(self._mensaje("PostgreSQL respondió con error", exc)) from None
        raise AssertionError("inalcanzable")  # pragma: no cover

    def _una_vez(self, sql: str, valores: list | None) -> ResultadoD1:
        if self._conn is None or getattr(self._conn, "closed", 0):
            self._conn = self._conectar(self._dsn)
        with self._conn.cursor() as cursor:
            cursor.execute(sql, valores)
            if cursor.description is not None:
                nombres = [d[0] for d in cursor.description]
                filas = [{c: _valor(v) for c, v in zip(nombres, fila)} for fila in cursor.fetchall()]
                return ResultadoD1(filas=filas, cambios=0, escrituras=0)
            cambios = max(cursor.rowcount or 0, 0)   # DDL devuelve -1
            return ResultadoD1(filas=[], cambios=cambios, escrituras=cambios)

    def _mensaje(self, prefijo: str, exc: Exception) -> str:
        texto = " ".join(str(exc).split()) or type(exc).__name__
        for valor in self._sensibles:
            texto = texto.replace(valor, "***")
        texto = _RE_SERVIDOR.sub(lambda m: f'{m.group(1)}"***"', texto)
        texto = _RE_IP.sub("***", texto)
        return limpiar_texto(f"{prefijo} ({type(exc).__name__}): {texto}")

    def cerrar(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # la conexión ya estaba rota
                pass
            self._conn = None
