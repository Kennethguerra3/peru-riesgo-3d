"""Utilidades comunes a los conectores de validación."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from http_util import Respuesta

log = logging.getLogger("validador")


@dataclass
class Contexto:
    dir_base: Path
    guardar_fixtures: bool = False
    ahora_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def dir_descargas(self) -> Path:
        return self.dir_base / "_descargas"

    @property
    def dir_fixtures(self) -> Path:
        return self.dir_base / "tests" / "fixtures"

    @property
    def dir_salidas(self) -> Path:
        return self.dir_base / "salidas"

    def fixture(self, nombre: str, contenido: str | bytes | dict | list) -> None:
        """Guarda un fragmento REAL de respuesta como fixture de pruebas."""
        if not self.guardar_fixtures:
            return
        self.dir_fixtures.mkdir(parents=True, exist_ok=True)
        ruta = self.dir_fixtures / nombre
        if isinstance(contenido, (dict, list)):
            ruta.write_text(json.dumps(contenido, ensure_ascii=False, indent=2), encoding="utf-8")
        elif isinstance(contenido, bytes):
            ruta.write_bytes(contenido)
        else:
            ruta.write_text(contenido, encoding="utf-8", newline="\n")
        log.info("Fixture guardado: %s", ruta.name)


def campos_http(resp: Respuesta) -> dict[str, Any]:
    """Campos HTTP de la petición principal para ResultadoFuente."""
    return {
        "status_http": resp.status,
        "latencia_ms": resp.latencia_ms,
        "ssl_valido": resp.ssl_valido,
        "content_type": resp.content_type,
        "tamano_bytes": resp.tamano_bytes,
    }


def antiguedad_dias(fecha: datetime | None, ahora: datetime) -> float | None:
    if fecha is None:
        return None
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=timezone.utc)
    return round((ahora - fecha).total_seconds() / 86400, 2)
