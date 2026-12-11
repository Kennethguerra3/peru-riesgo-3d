"""Respaldo de la base: `python -m etl.respaldo --carpeta respaldo`.

Con `DATABASE_URL` (PostgreSQL) usa `pg_dump` y deja `respaldo-pg-<fecha>Z.sql.gz` (ver `exportar_pg`).
Sin ella, exporta Cloudflare D1 como se describe abajo.

Usa la API de exportación de Cloudflare D1 (documentada en
https://developers.cloudflare.com/api/resources/d1/subresources/database/methods/export/):

1. `POST /accounts/{account_id}/d1/database/{database_id}/export` con `{"output_format": "polling"}`.
   Responde con `result.at_bookmark` y `result.status` (`active` mientras corre, con HTTP 202).
2. Se vuelve a llamar con `{"output_format": "polling", "current_bookmark": <at_bookmark>}` cada 5 segundos
   hasta que `status` sea `complete` (o `error`, con el detalle en `result.error`). Tope: 10 minutos.
3. Con `complete`, `result.result.signed_url` es la URL firmada del `.sql` (vale una hora). Se descarga sin el
   token y se guarda comprimida como `.sql.gz` en la carpeta indicada.

El token necesita el permiso de cuenta «D1: Edit» (en la API figura como «D1 Write»). Mientras corre, la
exportación bloquea las demás consultas a la base. Sale con 0 si dejó el archivo, 1 si falló y 2 si faltan
variables de entorno. Nunca muestra el token ni la URL firmada.
"""
from __future__ import annotations

import argparse
import gzip
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from etl.common.config import secreto
from etl.common.logs import limpiar_texto
from etl.fase0_puente import crear_cliente

SECRETOS_CLOUDFLARE = ("CLOUDFLARE_ACCOUNT_ID", "D1_DATABASE_ID", "CLOUDFLARE_API_TOKEN")
TOPE_SEGUNDOS = 600
INTERVALO_SEGUNDOS = 5
PERMISO = "«D1: Edit» (en la API de Cloudflare figura como «D1 Write»)"


class ErrorRespaldo(Exception):
    """La exportación o la descarga del respaldo falló."""


class ErrorPermiso(ErrorRespaldo):
    """El token no tiene permiso para exportar la base."""


def _url_export(cuenta: str, base: str) -> str:
    return f"https://api.cloudflare.com/client/v4/accounts/{cuenta}/d1/database/{base}/export"


def _limpio(texto: str, token: str) -> str:
    return limpiar_texto(texto.replace(token, "***") if token else texto)


def _pedir_export(cliente: httpx.Client, url: str, token: str, cuerpo: dict) -> dict:
    """Una llamada al endpoint de exportación; devuelve `result` o lanza un error claro."""
    try:
        resp = cliente.post(url, json=cuerpo, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise ErrorRespaldo(_limpio(f"Error de red al llamar a la exportación de D1: {type(exc).__name__}: {exc}",
                                    token)) from None
    if resp.status_code in (401, 403):
        raise ErrorPermiso(
            f"El token de CLOUDFLARE_API_TOKEN no tiene permiso para exportar D1 (HTTP {resp.status_code}). "
            f"Falta el permiso de cuenta {PERMISO} sobre esta cuenta. Agrégalo al token en el panel de "
            "Cloudflare y vuelve a lanzar el workflow.")
    try:
        datos = resp.json()
    except ValueError:
        datos = None
    if resp.status_code // 100 != 2 or not isinstance(datos, dict) or not datos.get("success", False):
        errores = datos.get("errors") if isinstance(datos, dict) else None
        detalle = "; ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errores or [])
        raise ErrorRespaldo(_limpio(f"La API de exportación de D1 respondió con error (HTTP {resp.status_code}): "
                                    f"{detalle or 'sin detalle'}", token))
    resultado = datos.get("result")
    if not isinstance(resultado, dict):
        raise ErrorRespaldo("La API de exportación de D1 respondió sin `result`")
    return resultado


def _url_descarga(resultado: dict) -> str:
    """La URL firmada: en `result.result.signed_url` según la referencia de la API, o en `result.signed_url`."""
    anidado = resultado.get("result") if isinstance(resultado.get("result"), dict) else {}
    url = anidado.get("signed_url") or resultado.get("signed_url")
    if not url:
        raise ErrorRespaldo("La exportación terminó, pero D1 no devolvió la URL de descarga (signed_url)")
    return url


def _esperar_url(cliente: httpx.Client, url: str, token: str, espera: Callable[[float], None],
                 reloj: Callable[[], float]) -> str:
    inicio = reloj()
    cuerpo: dict = {"output_format": "polling"}
    while True:
        resultado = _pedir_export(cliente, url, token, cuerpo)
        estado = resultado.get("status")
        if estado == "complete":
            return _url_descarga(resultado)
        if estado == "error":
            raise ErrorRespaldo(_limpio(f"La exportación de D1 falló: {resultado.get('error') or 'sin detalle'}", token))
        if estado != "active":
            raise ErrorRespaldo(f"Respuesta inesperada de la exportación de D1 (estado {estado!r})")
        marcador = resultado.get("at_bookmark") or cuerpo.get("current_bookmark")
        if not marcador:
            raise ErrorRespaldo("D1 no devolvió el marcador (at_bookmark) para seguir la exportación")
        if reloj() - inicio + INTERVALO_SEGUNDOS > TOPE_SEGUNDOS:
            raise ErrorRespaldo(f"La exportación de D1 no terminó en {TOPE_SEGUNDOS // 60} minutos; se cancela el respaldo")
        espera(INTERVALO_SEGUNDOS)
        cuerpo = {"output_format": "polling", "current_bookmark": marcador}


def _descargar_comprimido(cliente: httpx.Client, url: str, destino: Path) -> None:
    """Descarga el `.sql` (sin el token) y lo escribe comprimido; si algo falla no deja archivo."""
    parcial = destino.with_name(destino.name + ".parcial")
    try:
        with cliente.stream("GET", url) as resp:
            if resp.status_code // 100 != 2:
                raise ErrorRespaldo(f"No se pudo descargar el respaldo de D1 (HTTP {resp.status_code})")
            with gzip.open(parcial, "wb") as salida:
                for trozo in resp.iter_bytes():
                    salida.write(trozo)
        shutil.move(parcial, destino)
    except httpx.HTTPError as exc:
        raise ErrorRespaldo(f"No se pudo descargar el respaldo de D1: {type(exc).__name__}") from None
    finally:
        parcial.unlink(missing_ok=True)


def exportar(cliente: httpx.Client, cuenta: str, base: str, token: str, carpeta: Path, *,
             ahora: datetime | None = None, espera: Callable[[float], None] = time.sleep,
             reloj: Callable[[], float] = time.monotonic) -> Path:
    """Exporta la base, la deja comprimida en `carpeta` y devuelve la ruta del `.sql.gz`."""
    url = _esperar_url(cliente, _url_export(cuenta, base), token, espera, reloj)
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    momento = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    destino = carpeta / f"respaldo-d1-{momento:%Y-%m-%dT%H%M%S}Z.sql.gz"
    _descargar_comprimido(cliente, url, destino)
    return destino


_RE_IP_PG = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_RE_SERVIDOR_PG = re.compile(r'(server at |host |user |database )"[^"]*"', re.I)


def _limpio_pg(texto: str, url: str) -> str:
    """Quita del texto todo lo que identifica el servidor y la cuenta: URL, clave, usuario, host, IP, puerto y base.

    Los logs de GitHub Actions del repositorio son públicos, así que un error de pg_dump no debe mostrar estos datos.
    """
    if url:
        texto = texto.replace(url, "***")
        partes = urlsplit(url)
        valores = {partes.password, partes.username, partes.hostname, str(partes.port or ""),
                   unquote(partes.password or ""), unquote(partes.username or ""),
                   unquote(partes.path.lstrip("/"))}
        for valor in sorted((v for v in valores if v and len(v) >= 3), key=len, reverse=True):
            texto = texto.replace(valor, "***")
    texto = _RE_SERVIDOR_PG.sub(lambda m: f'{m.group(1)}"***"', texto)
    texto = _RE_IP_PG.sub("***", texto)
    return limpiar_texto(texto)


def _entorno_pg(url: str) -> dict[str, str]:
    """Separa la URL en las variables PG* de libpq (libpq no interpreta una URL dentro de PGDATABASE)."""
    partes = urlsplit(url)
    if partes.scheme not in ("postgres", "postgresql") or not partes.hostname:
        raise ErrorRespaldo("DATABASE_URL no es una URL de PostgreSQL válida (postgresql://usuario:clave@host:puerto/base)")
    entorno = {"PGHOST": partes.hostname, "PGCONNECT_TIMEOUT": "30"}
    if partes.port:
        entorno["PGPORT"] = str(partes.port)
    if partes.username:
        entorno["PGUSER"] = unquote(partes.username)
    if partes.password:
        entorno["PGPASSWORD"] = unquote(partes.password)
    base = unquote(partes.path.lstrip("/"))
    if base:
        entorno["PGDATABASE"] = base
    modo = parse_qs(partes.query).get("sslmode")
    if modo:
        entorno["PGSSLMODE"] = modo[0]
    return entorno


def exportar_pg(url: str, carpeta: Path, *, ahora: datetime | None = None, pg_dump: str | None = None,
                ejecutar: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> Path:
    """Respalda PostgreSQL con `pg_dump` (SQL plano, sin dueños ni permisos) en un `.sql.gz`.

    La conexión va por las variables PG* del proceso hijo, no en la línea de órdenes, para que la clave no
    aparezca en la lista de procesos. `--no-password` evita que pg_dump se quede esperando una clave.
    Si `pg_dump` falla no queda archivo.
    """
    entorno = {**{k: v for k, v in os.environ.items() if not k.startswith("PG") or k == "PG_DUMP"},
               **_entorno_pg(url)}
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    momento = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    destino = carpeta / f"respaldo-pg-{momento:%Y-%m-%dT%H%M%S}Z.sql.gz"
    parcial = destino.with_name(destino.name + ".parcial")
    # pg_dump escribe en el descriptor del archivo: si recibiera el GzipFile se saltaría la compresión.
    # Por eso primero deja un .sql plano y después Python lo comprime.
    crudo = destino.with_name(destino.name + ".sql.tmp")
    orden = [pg_dump or os.environ.get("PG_DUMP") or "pg_dump", "--no-password", "--no-owner", "--no-privileges",
             "--format=plain"]
    try:
        with open(crudo, "wb") as salida:
            try:
                proceso = ejecutar(orden, stdout=salida, stderr=subprocess.PIPE, env=entorno, timeout=TOPE_SEGUNDOS)
            except FileNotFoundError:
                raise ErrorRespaldo("No se encontró pg_dump. Instala el cliente de PostgreSQL 18 o indica su ruta "
                                    "en la variable PG_DUMP.") from None
            except subprocess.TimeoutExpired:
                raise ErrorRespaldo(f"pg_dump no terminó en {TOPE_SEGUNDOS // 60} minutos; se cancela el respaldo") from None
        if proceso.returncode != 0:
            error = (proceso.stderr or b"").decode("utf-8", "replace").strip()
            raise ErrorRespaldo(_limpio_pg(f"pg_dump falló (código {proceso.returncode}): {error or 'sin detalle'}", url))
        with open(crudo, "rb") as entrada, gzip.open(parcial, "wb") as comprimido:
            shutil.copyfileobj(entrada, comprimido)
        shutil.move(parcial, destino)
    finally:
        crudo.unlink(missing_ok=True)
        parcial.unlink(missing_ok=True)
    return destino


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.respaldo",
                                     description="Respalda la base (PostgreSQL si hay DATABASE_URL; si no, D1) en un .sql.gz.")
    parser.add_argument("--carpeta", default="respaldo", help="Carpeta donde queda el archivo (por defecto respaldo)")
    carpeta = Path(parser.parse_args(argv).carpeta)
    url_pg = secreto("DATABASE_URL")
    if url_pg:
        try:
            ruta = exportar_pg(url_pg, carpeta)
        except ErrorRespaldo as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Respaldo listo: {ruta} ({ruta.stat().st_size} bytes comprimidos)")
        return 0
    valores = {nombre: secreto(nombre) for nombre in SECRETOS_CLOUDFLARE}
    faltan = [nombre for nombre, valor in valores.items() if not valor]
    if faltan:
        print(f"Falta la variable de entorno: {', '.join(faltan)}", file=sys.stderr)
        return 2
    try:
        with crear_cliente() as cliente:
            ruta = exportar(cliente, valores["CLOUDFLARE_ACCOUNT_ID"], valores["D1_DATABASE_ID"],
                            valores["CLOUDFLARE_API_TOKEN"], carpeta)
    except ErrorRespaldo as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Respaldo listo: {ruta} ({ruta.stat().st_size} bytes comprimidos)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
