"""Consolidación de sismos: une los reportes de un mismo sismo que llegan de USGS, del IGP y del
catálogo revisado del IGP, y produce filas de `fact_sismos`. Es una función pura: sin red ni D1.

Reglas:
- Mismo sismo: |Δt| <= 60 s y distancia <= 50 km (inclusive). Con varios candidatos gana el de menor
  |Δt|/60 + distancia/50.
- Prioridad de la fuente oficial: catalogo > igp > usgs. La fila toma fecha, coordenadas, profundidad,
  magnitud y URL de la fuente de mayor prioridad presente.
- `sismo_id` es "{fuente}:{id}" del primer registro que creó la fila y no cambia después.
- Dos registros de la misma fuente con ids distintos nunca se unen; un id de fuente ya presente en una
  fila existente actualiza esa fila.
- `actualizado_utc` no se llena aquí (lo pone el conector) y se ignora al comparar con lo existente.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from etl.load.d1 import BaseD1
from etl.registro import texto_utc
from etl.transform.ubigeo import IndiceUbigeo

RADIO_TIERRA_KM = 6371.0
VENTANA_SEGUNDOS = 60.0
RADIO_UNION_KM = 50.0
_TOLERANCIA = 1e-9  # evita que un borde exacto falle por redondeo de coma flotante
ZONA_LIMA = ZoneInfo("America/Lima")

# Prioridad de la fuente oficial: mayor número manda.
PRIORIDAD = {"usgs": 1, "igp": 2, "catalogo": 3}

# Umbrales del semáforo sísmico (código, mag_min). Referencial, no oficial del IGP.
UMBRALES_POR_DEFECTO: list[tuple[str, float]] = [("verde", 0.0), ("amarillo", 4.5), ("rojo", 6.0)]

COLUMNAS = [
    "sismo_id", "fecha_utc", "fecha_lima", "lat", "lon", "prof_km", "mag", "fuente_oficial",
    "id_usgs", "id_igp", "id_catalogo", "ubigeo", "en_mar", "zona_peru", "nivel_alerta", "url_fuente",
]


@dataclass
class SismoFuente:
    fuente: Literal["usgs", "igp", "catalogo"]
    id: str
    fecha_utc: datetime
    lat: float
    lon: float
    prof_km: float | None
    mag: float | None
    url: str | None


def leer_umbrales(d1: BaseD1) -> list[tuple[str, float]]:
    """Umbrales del semáforo desde `dim_nivel_alerta`; si la tabla no los tiene, los de por defecto."""
    filas = d1.consultar("SELECT nivel, mag_min FROM dim_nivel_alerta ORDER BY mag_min").filas
    umbrales = [(f["nivel"], float(f["mag_min"])) for f in filas if f["mag_min"] is not None]
    return umbrales or UMBRALES_POR_DEFECTO


def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia haversine en km (radio 6371,0)."""
    f1, f2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((f2 - f1) / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * RADIO_TIERRA_KM * math.asin(min(1.0, math.sqrt(a)))


def nivel_alerta(mag: float | None, umbrales: list[tuple[str, float]] = UMBRALES_POR_DEFECTO) -> str | None:
    """Nivel del semáforo. La magnitud se redondea a un decimal (mitad hacia arriba) y `mag_min` es inclusivo.

    Una magnitud bajo el menor umbral (por ejemplo negativa) se clasifica en el nivel más bajo.
    """
    if mag is None:
        return None
    redondeada = Decimal(str(mag)).quantize(Decimal("0.1"), ROUND_HALF_UP)
    ordenados = sorted(umbrales, key=lambda u: u[1])
    if not ordenados:
        return None
    nivel = ordenados[0][0]
    for codigo, mag_min in ordenados:
        if redondeada >= Decimal(str(mag_min)):
            nivel = codigo
    return nivel


def _a_utc(fecha: datetime) -> datetime:
    return fecha.replace(tzinfo=timezone.utc) if fecha.tzinfo is None else fecha.astimezone(timezone.utc)


def _leer_fecha(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _costo_union(fila: dict, s: SismoFuente) -> float | None:
    """Costo de unir el registro con la fila, o None si no cumplen las tolerancias."""
    dt = abs((_leer_fecha(fila["fecha_utc"]) - _a_utc(s.fecha_utc)).total_seconds())
    dist = distancia_km(fila["lat"], fila["lon"], s.lat, s.lon)
    if dt > VENTANA_SEGUNDOS + _TOLERANCIA or dist > RADIO_UNION_KM + _TOLERANCIA:
        return None
    return dt / VENTANA_SEGUNDOS + dist / RADIO_UNION_KM


def _aplicar_datos(fila: dict, s: SismoFuente) -> None:
    """Copia los datos del registro a la fila (la fuente oficial de la fila pasa a ser la de `s`)."""
    fecha = _a_utc(s.fecha_utc)
    fila["fecha_utc"] = texto_utc(fecha)
    fila["fecha_lima"] = fecha.astimezone(ZONA_LIMA).isoformat()
    fila["lat"], fila["lon"] = s.lat, s.lon
    fila["prof_km"], fila["mag"] = s.prof_km, s.mag
    fila["url_fuente"] = s.url
    fila["fuente_oficial"] = s.fuente


def _fila_nueva(s: SismoFuente) -> dict:
    fila = {c: None for c in COLUMNAS}
    fila["sismo_id"] = f"{s.fuente}:{s.id}"
    fila[f"id_{s.fuente}"] = s.id
    _aplicar_datos(fila, s)
    return fila


def _derivar(fila: dict, idx: IndiceUbigeo, umbrales: list[tuple[str, float]]) -> None:
    """Campos que dependen de las coordenadas y de la magnitud."""
    asignacion = idx.asignar(fila["lon"], fila["lat"])
    fila["ubigeo"] = asignacion.ubigeo
    fila["en_mar"] = int(asignacion.en_mar)
    fila["zona_peru"] = int(idx.zona_peru(fila["lon"], fila["lat"]))
    fila["nivel_alerta"] = nivel_alerta(fila["mag"], umbrales)


def consolidar(nuevos: list[SismoFuente], existentes: list[dict], idx: IndiceUbigeo,
               umbrales: list[tuple[str, float]] = UMBRALES_POR_DEFECTO) -> list[dict]:
    """Devuelve las filas de `fact_sismos` nuevas o cambiadas respecto de `existentes`.

    `existentes` son filas de la misma ventana de tiempo leídas de D1. Se devuelven también los sismos
    fuera de la zona (`zona_peru` = 0); el tablero filtra con esa marca.
    """
    filas: dict[str, dict] = {f["sismo_id"]: dict(f) for f in existentes}
    originales = {f["sismo_id"]: f for f in existentes}
    tocadas: dict[str, None] = {}  # conserva el orden de aparición

    for s in nuevos:
        campo_id = f"id_{s.fuente}"
        destino = next((f for f in filas.values() if f.get(campo_id) == s.id), None)
        if destino is None:
            # Solo son candidatas las filas que aún no tienen id de esta fuente.
            candidatas = [(c, f) for f in filas.values()
                          if f.get(campo_id) is None and (c := _costo_union(f, s)) is not None]
            if candidatas:
                destino = min(candidatas, key=lambda cf: cf[0])[1]
        if destino is None:
            destino = _fila_nueva(s)
            filas[destino["sismo_id"]] = destino
        else:
            destino[campo_id] = s.id
            if PRIORIDAD[s.fuente] >= PRIORIDAD.get(destino["fuente_oficial"], 0):
                _aplicar_datos(destino, s)
        tocadas[destino["sismo_id"]] = None

    resultado = []
    for sismo_id in tocadas:
        fila = filas[sismo_id]
        _derivar(fila, idx, umbrales)
        previa = originales.get(sismo_id)
        if previa is not None and all(previa.get(c) == fila[c] for c in COLUMNAS):
            continue
        resultado.append({c: fila[c] for c in COLUMNAS})
    return resultado
