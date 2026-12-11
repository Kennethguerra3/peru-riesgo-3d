"""S11 · Límites político-administrativos del INEI (Plataforma Nacional de Datos Abiertos).

Dos usos:

- `python -m etl.sources.s11_limites --construir` (con red, una sola vez o cuando el INEI
  publique cambios): descarga `DISTRITOS_LIMITES.zip`, lo lee con pyshp, reproyecta a EPSG:4326
  si hace falta y escribe `etl/data/distritos.geojson` (simplificado a 0,001 grados con `shapely.coverage_simplify`) y
  `etl/data/zona_peru.geojson` (zona sísmica del tablero, simplificada a 0,01 grados).
- `extraer_dim_ubigeo(ctx)`: extractor del grupo semanal que arma `dim_ubigeo`
  (departamento, provincia y distrito) a partir del GeoJSON versionado; no usa la red.

Natural Earth `ne_50m_land` (dominio público, https://www.naturalearthdata.com) se usa solo para
recortar la zona sísmica: se resta la tierra de otros países (la peruana no se toca). Se descarga
en `etl/_descargas/` y no se versiona.

La zona sísmica es una aproximación (territorio del INEI más el mar a 370,4 km o menos de él,
sin tierra extranjera); no es el límite marítimo oficial.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import shapefile
import shapely
from pyproj import CRS, Transformer
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.validation import make_valid

from etl.common.contexto import Contexto
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import log_evento
from etl.common.lote import Lote
from etl.fase0_puente import crear_cliente, dkan, pedir
from etl.transform.ubigeo import RUTA_DISTRITOS, RUTA_ZONA, cargar_distritos, rellenar_huecos

DATASET_LIMITES = "limites-departamentales"
NOMBRE_ZIP = "DISTRITOS_LIMITES.zip"
URL_TIERRA = "https://naciscdn.org/naturalearth/50m/physical/ne_50m_land.zip"
DIR_DESCARGAS = Path(__file__).resolve().parents[1] / "_descargas"

TOLERANCIA_DISTRITOS = 0.001   # grados (unos 110 m)
TOLERANCIA_ZONA = 0.01         # grados (unos 1,1 km)
RADIO_ZONA_M = 370_400.0       # 200 millas náuticas
EPSG_METRICO = 32718           # WGS84 / UTM 18 sur
DECIMALES = 5
MAX_BYTES_GEOJSON = 10_000_000

CAMPOS_SHP = {"ubigeo": "UBIGEO", "departamento": "DEPARTAMEN", "provincia": "PROVINCIA", "distrito": "DISTRITO"}


def _url_zip_distritos(cliente) -> str:
    """Ubica en la página DKAN del INEI el recurso con DISTRITOS_LIMITES.zip."""
    resp, paquete, error = dkan.package_show(cliente, DATASET_LIMITES)
    if paquete is None:
        raise FuenteNoDisponible(f"No se pudo leer el dataset {DATASET_LIMITES}: {error}")
    for recurso in paquete.resources:
        if recurso.url.rsplit("/", 1)[-1].lower() == NOMBRE_ZIP.lower():
            return recurso.url
    raise FuenteNoDisponible(f"El dataset {DATASET_LIMITES} no tiene el recurso {NOMBRE_ZIP}")


def _descargar(cliente, url: str, destino: Path) -> Path:
    resp = pedir(cliente, url, destino=destino)
    if not resp.ok:
        raise FuenteNoDisponible(f"Falló la descarga de {url}: status {resp.status}, {resp.error}")
    return destino


def _leer_shapefile(ruta_zip: Path) -> list[tuple[dict, shapely.Geometry]]:
    """Lee el shapefile del ZIP y devuelve (propiedades, geometría en EPSG:4326) por distrito."""
    with zipfile.ZipFile(ruta_zip) as z:
        base = next(n[:-4] for n in z.namelist() if n.lower().endswith(".shp"))
        nombres = {n.lower(): n for n in z.namelist()}
        lector = shapefile.Reader(shp=io.BytesIO(z.read(nombres[base.lower() + ".shp"])),
                                  dbf=io.BytesIO(z.read(nombres[base.lower() + ".dbf"])), encoding="utf-8")
        prj = z.read(nombres[base.lower() + ".prj"]).decode("latin-1") if base.lower() + ".prj" in nombres else None
    proyectar = None
    if prj:
        crs = CRS.from_wkt(prj)
        if crs != CRS.from_epsg(4326):
            proyectar = Transformer.from_crs(crs, CRS.from_epsg(4326), always_xy=True)
    distritos = []
    for registro in lector.iterShapeRecords():
        datos = registro.record.as_dict()
        geom = shape(registro.shape.__geo_interface__)
        if proyectar:
            geom = _reproyectar(geom, proyectar)
        if not geom.is_valid:
            geom = make_valid(geom)
        props = {clave: str(datos[campo]).strip() for clave, campo in CAMPOS_SHP.items()}
        distritos.append((props, geom))
    return distritos


def _reproyectar(geom: shapely.Geometry, transformador: Transformer) -> shapely.Geometry:
    """Reproyecta una geometría con un `Transformer` de pyproj (ejes x, y)."""
    return shapely.transform(geom, lambda c: np.column_stack(transformador.transform(c[:, 0], c[:, 1])))


def _redondear(coords):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], DECIMALES), round(coords[1], DECIMALES)]
    return [_redondear(c) for c in coords]


def _a_feature(geom: shapely.Geometry, props: dict) -> dict:
    # set_precision ajusta a la rejilla de 5 decimales sin dejar geometrías inválidas (redondear a mano sí puede).
    g = mapping(shapely.set_precision(geom, 10 ** -DECIMALES))
    return {"type": "Feature", "properties": props, "geometry": {"type": g["type"], "coordinates": _redondear(g["coordinates"])}}


def _escribir_geojson(ruta: Path, features: list[dict]) -> int:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, separators=(",", ":"))
    ruta.write_text(texto, encoding="utf-8")
    return ruta.stat().st_size


def _construir_zona(union_nacional: shapely.Geometry, union_simplificada: shapely.Geometry, ruta_tierra: Path) -> shapely.Geometry:
    """Unión nacional ∪ (anillo de 370,4 km − (tierra mundial − unión nacional)), simplificada."""
    # Los huecos interiores del dato del INEI (lagos) son territorio peruano: no deben restarse como tierra extranjera.
    union_nacional = rellenar_huecos(union_nacional)
    union_simplificada = rellenar_huecos(union_simplificada)
    a_metros = Transformer.from_crs(4326, EPSG_METRICO, always_xy=True)
    a_grados = Transformer.from_crs(EPSG_METRICO, 4326, always_xy=True)
    base = union_nacional.simplify(TOLERANCIA_ZONA, preserve_topology=True)
    anillo = _reproyectar(_reproyectar(base, a_metros).buffer(RADIO_ZONA_M, quad_segs=16), a_grados)
    lector = shapefile.Reader(str(ruta_tierra))
    tierra = unary_union([shape(s.__geo_interface__) for s in lector.shapes()])
    tierra_extranjera = tierra.intersection(anillo.envelope).difference(union_nacional)
    zona = unary_union([union_nacional, anillo.difference(tierra_extranjera)])
    zona = make_valid(zona.simplify(TOLERANCIA_ZONA, preserve_topology=True))
    # Lo simplificado puede recortar unos metros de costa o frontera: se vuelve a sumar el territorio ya simplificado.
    return make_valid(unary_union([zona, union_simplificada]))


def construir() -> None:
    """Descarga las fuentes y escribe los dos GeoJSON de `etl/data/`."""
    with crear_cliente() as cliente:
        zip_distritos = _descargar(cliente, _url_zip_distritos(cliente), DIR_DESCARGAS / NOMBRE_ZIP)
        zip_tierra = _descargar(cliente, URL_TIERRA, DIR_DESCARGAS / "ne_50m_land.zip")
    with zipfile.ZipFile(zip_tierra) as z:
        z.extractall(DIR_DESCARGAS / "ne_50m_land")
    distritos = _leer_shapefile(zip_distritos)
    if not distritos:
        raise FuenteNoDisponible("El shapefile de distritos no trajo registros")
    union = unary_union([g for _, g in distritos])
    distritos.sort(key=lambda x: x[0]["ubigeo"])
    # coverage_simplify simplifica los distritos como un conjunto: las fronteras compartidas se simplifican
    # igual en ambos lados y no quedan huecos ni solapes (simplify por separado dejaba unos 16 000 huecos).
    geoms = shapely.coverage_simplify(np.array([g for _, g in distritos], dtype=object), TOLERANCIA_DISTRITOS)
    simplificados = [(p, g) for (p, _), g in zip(distritos, geoms)]
    features = [_a_feature(g, p) for p, g in simplificados]
    bytes_distritos = _escribir_geojson(RUTA_DISTRITOS, features)
    zona = _construir_zona(union, unary_union([g for _, g in simplificados]), DIR_DESCARGAS / "ne_50m_land" / "ne_50m_land.shp")
    bytes_zona = _escribir_geojson(RUTA_ZONA, [_a_feature(zona, {"nombre": "zona_peru"})])
    log_evento("limites_construidos", distritos=len(features), bytes_distritos=bytes_distritos, bytes_zona=bytes_zona,
               tolerancia_distritos=TOLERANCIA_DISTRITOS, tolerancia_zona=TOLERANCIA_ZONA)
    for ruta, tam in ((RUTA_DISTRITOS, bytes_distritos), (RUTA_ZONA, bytes_zona)):
        if tam >= MAX_BYTES_GEOJSON:
            raise SystemExit(f"{ruta.name} pesa {tam} bytes (máximo {MAX_BYTES_GEOJSON}); sube la tolerancia")


def _fila(ubigeo: str, nivel: str, departamento: str, provincia: str | None, distrito: str | None,
          geom: shapely.Geometry) -> dict:
    centro = geom.representative_point()
    return {"ubigeo": ubigeo, "nivel": nivel, "departamento": departamento, "provincia": provincia,
            "distrito": distrito, "lon_centro": round(centro.x, DECIMALES), "lat_centro": round(centro.y, DECIMALES)}


def extraer_dim_ubigeo(ctx: Contexto) -> list[Lote]:
    """Arma `dim_ubigeo` (departamentos, provincias y distritos) desde `etl/data/distritos.geojson`.

    El centro de cada unidad es el `representative_point()` de su geometría (la unión de sus
    distritos en los niveles superiores), siempre dentro de ella. No usa la red.
    """
    distritos = cargar_distritos(RUTA_DISTRITOS)
    filas: list[dict] = []
    por_provincia: dict[str, list] = {}
    por_departamento: dict[str, list] = {}
    for props, geom in distritos:
        ubigeo = props["ubigeo"]
        filas.append(_fila(ubigeo, "distrito", props["departamento"], props["provincia"], props["distrito"], geom))
        por_provincia.setdefault(ubigeo[:4], []).append((props, geom))
        por_departamento.setdefault(ubigeo[:2], []).append((props, geom))
    for codigo, miembros in por_provincia.items():
        props = miembros[0][0]
        union = unary_union([g for _, g in miembros])
        filas.append(_fila(codigo, "provincia", props["departamento"], props["provincia"], None, union))
    for codigo, miembros in por_departamento.items():
        union = unary_union([g for _, g in miembros])
        filas.append(_fila(codigo, "departamento", miembros[0][0]["departamento"], None, None, union))
    filas.sort(key=lambda f: f["ubigeo"])
    return [Lote(fuente="S11", tabla="dim_ubigeo", clave=["ubigeo"], filas=filas)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.sources.s11_limites",
                                     description="Construye los GeoJSON de límites del INEI y de la zona sísmica.")
    parser.add_argument("--construir", action="store_true", required=True)
    parser.parse_args(argv)
    construir()
    return 0


if __name__ == "__main__":
    sys.exit(main())
