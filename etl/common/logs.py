"""Registro de eventos en JSON de una línea, con secretos ocultos."""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any

from etl.common.config import NOMBRES_SECRETOS, secreto
from etl.fase0_puente import ocultar_secretos

_RE_URL = re.compile(r"https?://[^\s\"'<>]+")


# Valores resueltos fuera del entorno (registro de Windows), para no consultarlo en cada línea.
_cache_fuera_de_entorno: dict[str, str | None] = {}


def reiniciar_cache() -> None:
    """Vacía la caché de secretos leídos fuera del entorno (útil en pruebas)."""
    _cache_fuera_de_entorno.clear()


def _valores_secretos() -> set[str]:
    valores: set[str] = set()
    for nombre in NOMBRES_SECRETOS:
        valor = os.environ.get(nombre, "").strip()
        if not valor:
            if nombre not in _cache_fuera_de_entorno:
                _cache_fuera_de_entorno[nombre] = secreto(nombre)
            valor = (_cache_fuera_de_entorno[nombre] or "").strip()
        if valor:
            valores.add(valor)
    return valores


def limpiar_texto(texto: str) -> str:
    """Oculta claves en cada URL del texto y reemplaza por *** los secretos del entorno."""
    resultado = _RE_URL.sub(lambda m: ocultar_secretos(m.group(0)) or m.group(0), texto)
    for valor in sorted(_valores_secretos(), key=len, reverse=True):
        resultado = resultado.replace(valor, "***")
    return resultado


def _limpiar(obj: Any) -> Any:
    if isinstance(obj, str):
        return limpiar_texto(obj)
    if isinstance(obj, dict):
        return {(_limpiar(k) if isinstance(k, str) else k): _limpiar(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_limpiar(v) for v in obj]
    if obj is None or isinstance(obj, (int, float, bool)):
        return obj
    # Excepciones, fechas u otros objetos: se pasan a texto y se limpian antes de serializar.
    return limpiar_texto(str(obj))


def log_evento(evento: str, **campos: Any) -> None:
    """Imprime en stdout una línea JSON con el evento y sus campos."""
    registro = {"evento": evento, **_limpiar(campos)}
    sys.stdout.write(json.dumps(registro, default=str) + "\n")
    sys.stdout.flush()
