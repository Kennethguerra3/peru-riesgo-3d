"""Lote de filas que un conector entrega al ejecutor para escribirlas en D1."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable


@dataclass
class Lote:
    """Filas de una tabla provenientes de una fuente.

    - `clave`: columnas que identifican una fila (para insertar solo lo nuevo o cambiado).
    - `columnas_sin_comparar`: columnas que no cuentan al decidir si una fila cambió.
    - `aviso`: texto que el ejecutor junta en `etl_runs.error` sin cambiar el estado `ok`.
    - `al_escribir`: lo llama el ejecutor solo después de escribir este lote sin error
      y con al menos una fila en `filas`; recibe la base D1 (`BaseD1`, Tarea 2).
    - `filas_borradas`: solo en pasos de mantenimiento que borran filas (sin filas que escribir). Con un valor,
      el ejecutor lo suma a `filas_escritas` y el paso queda en `ok` aunque no haya leído filas.
    - `sin_novedad`: la fuente respondió bien y no tiene registros nuevos (p. ej. USGS sin sismos en la
      ventana). El paso queda en `ok` sin filas y conserva la fecha del último dato.
    """

    fuente: str
    tabla: str
    clave: list[str]
    filas: list[dict]
    fecha_dato_utc: datetime | None = None
    columnas_sin_comparar: tuple[str, ...] = ("actualizado_utc",)
    aviso: str | None = None
    al_escribir: Callable[[Any], None] | None = None
    filas_borradas: int | None = None
    sin_novedad: bool = False
