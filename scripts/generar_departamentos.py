"""Genera los contornos simplificados de los 25 departamentos a partir de los distritos del INEI.

Une los distritos por los dos primeros dígitos del ubigeo, simplifica la geometría y redondea las
coordenadas a 3 decimales (unos 100 m). La salida la usan la API (`/api/v1/riesgos.geojson`) y la
escena 3D. Uso: python scripts/generar_departamentos.py
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.ops import unary_union

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "etl" / "data" / "distritos.geojson"
SALIDA = RAIZ / "api" / "src" / "datos" / "departamentos.json"
TOLERANCIA = 0.01  # grados; unos 1,1 km
DECIMALES = 3


def _redondear(coords):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], DECIMALES), round(coords[1], DECIMALES)]
    return [_redondear(c) for c in coords]


def generar() -> dict:
    datos = json.loads(ENTRADA.read_text(encoding="utf-8"))
    grupos: dict[str, list] = defaultdict(list)
    nombres: dict[str, str] = {}
    for f in datos["features"]:
        dep = f["properties"]["ubigeo"][:2]
        grupos[dep].append(shape(f["geometry"]).buffer(0))
        nombres[dep] = f["properties"]["departamento"]
    features = []
    for dep in sorted(grupos):
        geom = unary_union(grupos[dep]).simplify(TOLERANCIA, preserve_topology=True)
        g = mapping(geom)
        features.append({
            "type": "Feature",
            "properties": {"dep": dep, "departamento": nombres[dep]},
            "geometry": {"type": g["type"], "coordinates": _redondear(g["coordinates"])},
        })
    return {"type": "FeatureCollection", "features": features}


if __name__ == "__main__":
    fc = generar()
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(fc['features'])} departamentos, {SALIDA.stat().st_size} bytes -> {SALIDA.relative_to(RAIZ)}")
