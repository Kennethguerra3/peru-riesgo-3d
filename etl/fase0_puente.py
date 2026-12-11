"""Puente a los módulos de la Fase 0.

Los módulos de `fase0/` se importan como de nivel superior (`from http_util import ...`),
así que su carpeta debe estar en `sys.path`. Este módulo la inserta una sola vez y
reexporta lo que el ETL usa. El resto de `etl` importa la Fase 0 únicamente por aquí.
Cada tarea que consuma otra función de `fase0/` debe agregarla a esta lista.
"""
from __future__ import annotations

import sys
from pathlib import Path

_DIR_FASE0 = str(Path(__file__).resolve().parent.parent / "fase0")
if _DIR_FASE0 not in sys.path:
    sys.path.insert(0, _DIR_FASE0)

from conectores import dkan  # noqa: E402
from conectores.base import leer_clave, quitar_secreto  # noqa: E402
from http_util import Respuesta, crear_cliente, ocultar_secretos, pedir  # noqa: E402

__all__ = [
    "Respuesta",
    "dkan",
    "crear_cliente",
    "leer_clave",
    "ocultar_secretos",
    "pedir",
    "quitar_secreto",
]
