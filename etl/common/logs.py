"""Registro de eventos en JSON de una línea, con secretos ocultos."""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

from etl.common.config import NOMBRES_SECRETOS
from etl.fase0_puente import ocultar_secretos

_RE_URL = re.compile(r"https?://[^\s\"'<>]+")


def limpiar_texto(texto: str) -> str:
    """Oculta claves en cada URL del texto y reemplaza por *** los secretos del entorno."""
    resultado = _RE_URL.sub(lambda m: ocultar_secretos(m.group(0)) or m.group(0), texto)
    valores = {os.environ.get(n, "").strip() for n in NOMBRES_SECRETOS}
    for valor in sorted((v for v in valores if v), key=len, reverse=True):
        resultado = resultado.replace(valor, "***")
    return resultado


def _limpiar(obj: Any) -> Any:
    if isinstance(obj, str):
        return limpiar_texto(obj)
    if isinstance(obj, dict):
        return {k: _limpiar(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_limpiar(v) for v in obj]
    return obj


def log_evento(evento: str, **campos: Any) -> None:
    """Imprime en stdout una línea JSON con el evento y sus campos."""
    registro = {"evento": evento, **_limpiar(campos)}
    sys.stdout.write(json.dumps(registro, default=str) + "\n")
    sys.stdout.flush()
