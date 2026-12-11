"""Contexto de ejecución del ETL y tipo de las funciones extractoras."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

import httpx

from etl.common.lote import Lote
from etl.load.d1 import BaseD1


@dataclass
class Contexto:
    """Lo que recibe cada extractor: cliente HTTP, base D1 y la hora de la corrida (UTC)."""

    cliente: httpx.Client
    d1: BaseD1
    ahora_utc: datetime


# Un extractor lee su fuente y devuelve lotes; no escribe en D1 (eso lo hace el ejecutor).
Extractor = Callable[[Contexto], list[Lote]]
