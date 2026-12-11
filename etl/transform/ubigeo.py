"""Cruce de puntos con los distritos del INEI y con la zona sísmica del tablero.

Usa los GeoJSON versionados en `etl/data/` (los genera `python -m etl.sources.s11_limites --construir`):

- `distritos.geojson`: 1 891 distritos del INEI en EPSG:4326, simplificados a 0,001 grados
  (con `shapely.coverage_simplify`, que no deja huecos ni solapes entre distritos vecinos).
- `zona_peru.geojson`: territorio peruano más el mar a 370,4 km (200 millas) o menos de él,
  sin la tierra de otros países. Es una aproximación, no el límite marítimo oficial.

Las tareas que necesiten el índice lo obtienen con `indice_por_defecto()`; las pruebas pueden
reemplazar esa función con `monkeypatch`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import nearest_points
from shapely.strtree import STRtree

DIR_DATA = Path(__file__).resolve().parents[1] / "data"
RUTA_DISTRITOS = DIR_DATA / "distritos.geojson"
RUTA_ZONA = DIR_DATA / "zona_peru.geojson"

EPSG_METRICO = 32718  # WGS84 / UTM 18 sur: las distancias se miden aquí
_A_METROS = Transformer.from_crs(4326, EPSG_METRICO, always_xy=True)


@dataclass
class Asignacion:
    """Resultado de ubicar un punto.

    - `ubigeo`: distrito que contiene el punto; si cae fuera de todos, el distrito más cercano
      (solo cuando el punto está dentro de la zona, es decir, en el mar); None si queda fuera de la zona.
    - `en_mar`: el punto no cae en ningún distrito y sí en la zona sísmica.
    - `distancia_km`: 0,0 si cae dentro de un distrito; si no, distancia al distrito más cercano
      (medida en EPSG:32718).
    """

    ubigeo: str | None
    en_mar: bool
    distancia_km: float


def cargar_distritos(ruta: Path) -> list[tuple[dict, shapely.Geometry]]:
    """Lee un GeoJSON de distritos y devuelve (propiedades, geometría) por distrito."""
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    return [(f["properties"], shape(f["geometry"])) for f in datos["features"]]


class IndiceUbigeo:
    """Índice espacial (STRtree) de distritos más la geometría de la zona sísmica."""

    def __init__(self, distritos: list[tuple[dict, shapely.Geometry]], zona: shapely.Geometry):
        self._ubigeos = [p["ubigeo"] for p, _ in distritos]
        self._geoms = np.array([g for _, g in distritos], dtype=object)
        self._arbol = STRtree(self._geoms)
        self._zona = zona
        shapely.prepare(self._zona)

    @classmethod
    def desde_archivos(cls, distritos: Path, zona: Path) -> "IndiceUbigeo":
        datos_zona = json.loads(Path(zona).read_text(encoding="utf-8"))
        geoms = [shape(f["geometry"]) for f in datos_zona["features"]]
        return cls(cargar_distritos(distritos), shapely.union_all(geoms))

    def zona_peru(self, lon: float, lat: float) -> bool:
        """True si el punto está en el territorio peruano o en el mar a 370,4 km o menos de él."""
        return bool(shapely.intersects_xy(self._zona, lon, lat))

    def distritos_que_tocan(self, geom: shapely.Geometry) -> list[str]:
        """Ubigeos (ordenados) de los distritos que intersectan la geometría."""
        indices = self._arbol.query(geom, predicate="intersects")
        return sorted(self._ubigeos[i] for i in indices)

    def asignar(self, lon: float, lat: float) -> Asignacion:
        punto = Point(lon, lat)
        dentro = self._arbol.query(punto, predicate="intersects")
        if len(dentro):  # en un límite compartido gana el ubigeo menor, para que el resultado sea estable
            return Asignacion(min(self._ubigeos[i] for i in dentro), False, 0.0)
        # Fuera de todos los distritos: el más cercano, por distancia real en metros. El árbol
        # busca en grados; se revisan todos los distritos que queden a menos de 1,1 veces esa
        # distancia, porque un grado de longitud y uno de latitud no miden lo mismo.
        cercano = int(self._arbol.query_nearest(punto)[0])
        radio = punto.distance(self._geoms[cercano]) * 1.1
        candidatos = self._arbol.query(punto.buffer(radio), predicate="intersects")
        mejor, distancia_m = cercano, float("inf")
        x0, y0 = _A_METROS.transform(lon, lat)
        for i in candidatos:
            q = nearest_points(self._geoms[i], punto)[0]
            x1, y1 = _A_METROS.transform(q.x, q.y)
            d = float(np.hypot(x1 - x0, y1 - y0))
            if d < distancia_m:
                mejor, distancia_m = int(i), d
        en_mar = self.zona_peru(lon, lat)
        return Asignacion(self._ubigeos[mejor] if en_mar else None, en_mar, round(distancia_m / 1000, 3))


@cache
def indice_por_defecto() -> IndiceUbigeo:
    """Índice con los GeoJSON de `etl/data/`, cargado una sola vez por proceso."""
    return IndiceUbigeo.desde_archivos(RUTA_DISTRITOS, RUTA_ZONA)
