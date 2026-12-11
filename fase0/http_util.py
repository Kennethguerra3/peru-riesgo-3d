"""Cliente HTTP cortés para la validación de fuentes (Fase 0).

Reglas que aplica:
- User-Agent genérico, sin datos personales.
- Timeout de 30 s por petición.
- Máximo 3 reintentos (4 intentos en total) con backoff exponencial (1 s, 2 s, 4 s)
  ante errores de red, 429 y 5xx.
- Pausa mínima configurable por host (se usa con SIGRID).
- Registra status, latencia, validez SSL, Content-Type y tamaño de cada petición.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

USER_AGENT = "peru-riesgo-3d-validador/0.1"
TIMEOUT_S = 30.0
MAX_REINTENTOS = 3
BACKOFF_BASE_S = 1.0

log = logging.getLogger("validador.http")

# Pausa mínima entre peticiones al mismo host (segundos).
PAUSAS_POR_HOST: dict[str, float] = {
    "sigrid.cenepred.gob.pe": 0.6,
}
_ultimo_acceso: dict[str, float] = {}

PARAMS_SECRETOS = {"key", "appid", "apikey", "api_key", "token", "access_token"}


def ocultar_secretos(url: str | None) -> str | None:
    """Reemplaza por *** el valor de los parámetros de la URL que llevan claves de API."""
    if not url:
        return url
    partes = urlsplit(url)
    if not partes.query:
        return url
    from urllib.parse import parse_qsl, urlencode, urlunsplit
    pares = [(k, "***" if k.lower() in PARAMS_SECRETOS else v) for k, v in parse_qsl(partes.query, keep_blank_values=True)]
    return urlunsplit(partes._replace(query=urlencode(pares, safe="*:<>,")))

_candado = threading.Lock()


@dataclass
class Respuesta:
    """Resultado de una petición HTTP (con o sin éxito)."""

    url: str
    metodo: str
    url_final: str | None = None
    status: int | None = None
    latencia_ms: float | None = None
    ssl_valido: bool | None = None
    content_type: str | None = None
    content_length_header: int | None = None
    tamano_bytes: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    contenido: bytes | None = None
    error: str | None = None
    intentos: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300

    def texto(self) -> str:
        """Decodifica el contenido probando UTF-8 y luego Latin-1 (no inventa caracteres)."""
        if self.contenido is None:
            return ""
        for cod in ("utf-8-sig", "utf-8"):
            try:
                return self.contenido.decode(cod)
            except UnicodeDecodeError:
                continue
        return self.contenido.decode("latin-1")

    def codificacion_detectada(self) -> str | None:
        if self.contenido is None:
            return None
        try:
            self.contenido.decode("utf-8")
            return "utf-8"
        except UnicodeDecodeError:
            return "latin-1"

    def json(self) -> Any:
        return json.loads(self.texto())

    def resumen(self) -> dict[str, Any]:
        """Metadatos serializables de la petición (sin el cuerpo)."""
        return {
            "url": ocultar_secretos(self.url),
            "metodo": self.metodo,
            "url_final": ocultar_secretos(self.url_final),
            "status": self.status,
            "latencia_ms": self.latencia_ms,
            "ssl_valido": self.ssl_valido,
            "content_type": self.content_type,
            "content_length_header": self.content_length_header,
            "tamano_bytes": self.tamano_bytes,
            "content_disposition": self.headers.get("content-disposition"),
            "last_modified": self.headers.get("last-modified"),
            "error": self.error,
            "intentos": self.intentos,
        }


def _esperar_turno(url: str) -> None:
    host = urlsplit(url).hostname or ""
    pausa = PAUSAS_POR_HOST.get(host)
    if not pausa:
        return
    with _candado:
        ahora = time.monotonic()
        previo = _ultimo_acceso.get(host, 0.0)
        espera = previo + pausa - ahora
        if espera > 0:
            time.sleep(espera)
        _ultimo_acceso[host] = time.monotonic()


def _es_error_ssl(exc: BaseException) -> bool:
    texto = f"{type(exc).__name__} {exc}".lower()
    return any(k in texto for k in ("certificate", "ssl", "tls", "handshake"))


def crear_cliente() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        timeout=httpx.Timeout(TIMEOUT_S),
        follow_redirects=True,
        verify=True,
    )


def pedir(
    cliente: httpx.Client,
    url: str,
    *,
    metodo: str = "GET",
    params: dict[str, Any] | None = None,
    destino: Path | None = None,
    descartar_cuerpo: bool = False,
    max_bytes_memoria: int | None = None,
) -> Respuesta:
    """Hace una petición con reintentos y registra sus metadatos.

    - destino: si se indica, el cuerpo se escribe en ese archivo (no queda en memoria).
    - descartar_cuerpo: solo se cuentan los bytes (útil para medir archivos grandes).
    - max_bytes_memoria: corta la lectura en memoria al superar ese tamaño (se marca en error).
    """
    url_completa = str(httpx.URL(url, params=params)) if params else url
    resp = Respuesta(url=url_completa, metodo=metodo)
    es_https = urlsplit(url_completa).scheme == "https"
    url_log = ocultar_secretos(url_completa)

    for intento in range(1, MAX_REINTENTOS + 2):
        resp.intentos = intento
        resp.error = None
        _esperar_turno(url_completa)
        inicio = time.perf_counter()
        try:
            with cliente.stream(metodo, url_completa) as r:
                resp.status = r.status_code
                resp.url_final = str(r.url)
                resp.headers = {k.lower(): v for k, v in r.headers.items()}
                resp.content_type = r.headers.get("content-type")
                cl = r.headers.get("content-length")
                resp.content_length_header = int(cl) if cl and cl.isdigit() else None
                if es_https or str(r.url).startswith("https"):
                    resp.ssl_valido = True
                total = 0
                if metodo == "HEAD":
                    resp.contenido = b""
                elif destino is not None:
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    with open(destino, "wb") as fh:
                        for trozo in r.iter_bytes():
                            fh.write(trozo)
                            total += len(trozo)
                    resp.contenido = None
                elif descartar_cuerpo:
                    for trozo in r.iter_bytes():
                        total += len(trozo)
                    resp.contenido = None
                else:
                    partes: list[bytes] = []
                    for trozo in r.iter_bytes():
                        partes.append(trozo)
                        total += len(trozo)
                        if max_bytes_memoria and total > max_bytes_memoria:
                            resp.error = f"Cuerpo truncado: supera {max_bytes_memoria} bytes"
                            break
                    resp.contenido = b"".join(partes)
                resp.tamano_bytes = total if metodo != "HEAD" else resp.content_length_header
            resp.latencia_ms = round((time.perf_counter() - inicio) * 1000, 1)
            if resp.status in (429,) or (resp.status is not None and resp.status >= 500):
                if intento <= MAX_REINTENTOS:
                    espera = BACKOFF_BASE_S * (2 ** (intento - 1))
                    log.warning("HTTP %s en %s; reintento %d en %.0f s", resp.status, url_log, intento, espera)
                    time.sleep(espera)
                    continue
            if resp.status is not None and resp.status >= 400 and resp.error is None:
                resp.error = f"HTTP {resp.status}"
            log.info("%s %s -> %s (%.0f ms, %s bytes)", metodo, url_log, resp.status, resp.latencia_ms or 0, resp.tamano_bytes)
            return resp
        except httpx.HTTPError as exc:  # errores de red, timeout, SSL
            resp.latencia_ms = round((time.perf_counter() - inicio) * 1000, 1)
            resp.error = f"{type(exc).__name__}: {exc}"
            if es_https and _es_error_ssl(exc):
                resp.ssl_valido = False
            if intento <= MAX_REINTENTOS:
                espera = BACKOFF_BASE_S * (2 ** (intento - 1))
                log.warning("Error en %s (%s); reintento %d en %.0f s", url_log, resp.error, intento, espera)
                time.sleep(espera)
                continue
            log.error("Falló %s tras %d intentos: %s", url_log, intento, resp.error)
            return resp
    return resp
