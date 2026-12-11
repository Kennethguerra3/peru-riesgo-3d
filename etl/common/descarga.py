"""Punto único de descarga del ETL: reintentos con espera exponencial y tope de tamaño.

Envuelve `pedir` de la Fase 0, que reintenta ante 429, 5xx y errores de red con esperas de 1, 2 y 4 s y
corta la lectura al superar `max_bytes`. Ante un fallo definitivo sube `ErrorDescarga` (una
`FuenteNoDisponible`), cuyo mensaje nunca lleva claves de API. Los extractores no deben llamar a
`cliente.get` directamente.
"""
from __future__ import annotations

import httpx

from etl.common.errores import FuenteNoDisponible
from etl.common.logs import limpiar_texto
from etl.fase0_puente import Respuesta, pedir

MB = 1_000_000


class ErrorDescarga(FuenteNoDisponible):
    """La descarga falló de forma definitiva (HTTP de error, red agotada o cuerpo demasiado grande)."""

    def __init__(self, mensaje: str, *, status: int | None = None, excede_tamano: bool = False):
        super().__init__(limpiar_texto(mensaje))
        self.status = status
        self.excede_tamano = excede_tamano


def es_fallo_de_red(exc: BaseException) -> bool:
    """True si la descarga falló sin respuesta HTTP (red caída o timeout): insistir en otra URL del mismo servidor no ayuda."""
    return isinstance(exc, ErrorDescarga) and exc.status is None and not exc.excede_tamano


def descargar(cliente: httpx.Client, url: str, *, params: dict | None = None, max_bytes: int,
              exigir_exito: bool = True) -> Respuesta:
    """Descarga `url` con reintentos y devuelve la respuesta (con `contenido` en bytes).

    - Reintenta 429, 5xx y errores de red con esperas de 1, 2 y 4 s; un 4xx distinto de 429 no se reintenta.
    - Si el cuerpo supera `max_bytes` corta la lectura y sube `ErrorDescarga(excede_tamano=True)`.
    - Con `exigir_exito=False` una respuesta HTTP de error (por ejemplo un 403 de Cloudflare) se devuelve
      para que el llamador la examine; sin respuesta de ningún tipo (red agotada) sube igual.
    """
    resp = pedir(cliente, url, params=params, max_bytes_memoria=max_bytes)
    if resp.error and resp.error.startswith("Cuerpo truncado"):
        raise ErrorDescarga(f"La respuesta supera el tamaño máximo permitido ({max_bytes} bytes): {resp.url}",
                            status=resp.status, excede_tamano=True)
    if resp.status is None:
        raise ErrorDescarga(f"Sin respuesta de {resp.url}: {resp.error}")
    if resp.error and (exigir_exito or resp.status < 400):
        raise ErrorDescarga(f"Falló la descarga de {resp.url}: {resp.error}", status=resp.status)
    return resp
