"""Lectura del catálogo público de sismos (`/api/v1/sismos/historia`) para el modelo ETAS.

La respuesta es `{campos, filas, total, anios}` con
`campos = ["fecha_lima", "lat", "lon", "prof_km", "mag", "ubigeo", "en_mar"]`. `fecha_lima` es hora de
Lima sin zona (UTC−5, sin horario de verano): el instante UTC es `fecha_lima + 5 h`.
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

import pandas as pd

URL_HISTORIA = "https://peru-riesgo-3d.riesgo-peru.workers.dev/api/v1/sismos/historia"
USER_AGENT = "peru-riesgo-3d-validador/0.1"
COLUMNAS = ["id", "time", "latitude", "longitude", "depth", "magnitude"]
_FECHA = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:\d{2})?$")


def iso_con_zona(fecha_lima) -> str | None:
    """Como `fechaUtcDeLima` de la web: la fecha con su zona; sin zona se toma la de Lima (−05:00)."""
    if not isinstance(fecha_lima, str):
        return None
    m = _FECHA.match(fecha_lima.strip())
    if not m:
        return None
    hora = m.group(2) if len(m.group(2)) > 5 else f"{m.group(2)}:00"
    return f"{m.group(1)}T{hora}{m.group(3) or '-05:00'}"


def leer_json(origen: str) -> dict:
    """Lee la respuesta de la API desde una URL (http o https) o desde un archivo JSON local."""
    if origen.startswith(("http://", "https://")):
        pedido = urllib.request.Request(origen, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        with urllib.request.urlopen(pedido, timeout=120) as resp:  # noqa: S310 (URL pública del proyecto)
            return json.loads(resp.read().decode("utf-8"))
    return json.loads(Path(origen).read_text(encoding="utf-8"))


def historia_a_tabla(datos: dict) -> pd.DataFrame:
    """Convierte la respuesta `{campos, filas}` en la tabla del modelo (ver `cargar_historia`)."""
    campos = list(datos["campos"])
    filas = pd.DataFrame(datos["filas"], columns=campos)
    tabla = pd.DataFrame(
        {
            "id": [str(i) for i in range(len(filas))],
            # Hora de Lima sin zona: UTC = fecha_lima + 5 h. Si la fila trae zona, se respeta (como la web).
            "time": pd.to_datetime(filas["fecha_lima"].map(iso_con_zona), format="ISO8601", utc=True, errors="coerce").dt.tz_localize(None),
            "latitude": pd.to_numeric(filas["lat"], errors="coerce"),
            "longitude": pd.to_numeric(filas["lon"], errors="coerce"),
            "depth": pd.to_numeric(filas["prof_km"], errors="coerce"),
            "magnitude": pd.to_numeric(filas["mag"], errors="coerce"),
        }
    )
    tabla = tabla.dropna(subset=["time", "latitude", "longitude", "magnitude"]).reset_index(drop=True)
    return tabla[COLUMNAS]


def cargar_historia(origen: str) -> pd.DataFrame:
    """Lee la URL o el archivo JSON con la forma de `/sismos/historia`.

    Devuelve las columnas `id` (índice de fila de la respuesta, como texto), `time` (datetime UTC sin zona,
    = fecha_lima + 5 h; si la fila trae zona, se usa esa), `latitude`, `longitude`, `depth` (km, puede faltar) y
    `magnitude`. Descarta las filas sin fecha legible, sin latitud, sin longitud o sin magnitud.
    """
    return historia_a_tabla(leer_json(origen))
