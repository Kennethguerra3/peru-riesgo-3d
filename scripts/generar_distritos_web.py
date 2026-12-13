"""Genera la geometría de los distritos para la escena 3D web y un CSV de muestra de riesgo.

Entrada: `etl/data/distritos.geojson` (1.891 distritos con las propiedades `ubigeo`,
`departamento`, `provincia` y `distrito`).

Salidas (carpeta `web/`, que la página publica tal cual):

1. `web/public/geo/distritos.json`, con este formato (versión 1):

   {
     "formato": "peru-riesgo-3d/distritos-web",
     "version": 1,
     "tolerancia": 0.01,           # tolerancia de shapely.coverage_simplify, en grados
     "decimales": 3,               # coordenadas redondeadas a 3 decimales (unos 110 m)
     "distritos": [
       {"u": "010101", "n": "CHACHAPOYAS",
        "g": [[[lon, lat, lon, lat, ...], [hueco...]], [otro polígono...]]}
     ],
     "provincias":    [{"u": "0101", "n": "CHACHAPOYAS", "l": [[lon, lat, lon, lat, ...], ...]}],
     "departamentos": [{"u": "01",   "n": "AMAZONAS",    "l": [[lon, lat, ...], ...]}]
   }

   - `g` es un MultiPolygon: lista de polígonos; cada polígono es una lista de anillos (el
     primero el exterior, los demás huecos); cada anillo es una lista plana lon, lat, lon, lat...
     sin repetir el primer punto al final.
   - `l` son los bordes (solo líneas) de la provincia o del departamento: listas planas
     lon, lat, ... abiertas. Incluyen la costa y la frontera.
   - El nombre de la provincia y del departamento de un distrito sale de su ubigeo
     (`u[:4]` y `u[:2]`).

2. `web/public/mock/escenarios_riesgo_muestra.csv`: una muestra pequeña (uno de cada diez
   distritos) de `GET /api/v1/tablas/escenarios_riesgo.csv` de la API pública, para el modo
   de datos de muestra de la página. Si no hay red, se avisa y se conserva la muestra anterior.

La simplificación usa `shapely.coverage_simplify`, que conserva los bordes compartidos (sin huecos
ni solapes entre distritos). Antes se reparan los pocos distritos cuyos bordes no coinciden con
los de sus vecinos. La tolerancia es la menor de la lista TOLERANCIAS con la que el archivo queda
por debajo de LIMITE_BYTES.

Uso: python scripts/generar_distritos_web.py [--sin-muestra]
Requiere shapely 2.1 o superior.
"""
from __future__ import annotations

import csv
import io
import json
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon, shape

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "etl" / "data" / "distritos.geojson"
SALIDA = RAIZ / "web" / "public" / "geo" / "distritos.json"
SALIDA_MUESTRA = RAIZ / "web" / "public" / "mock" / "escenarios_riesgo_muestra.csv"

API = "https://peru-riesgo-3d.riesgo-peru.workers.dev"
RUTA_CSV = "/api/v1/tablas/escenarios_riesgo.csv"
AGENTE = "peru-riesgo-3d-validador/0.1"

TOLERANCIAS = [0.004, 0.005, 0.006, 0.008, 0.01, 0.012, 0.015]
LIMITE_BYTES = 1_500_000
DECIMALES = 3
# Distancia para pegar al vecino un borde que no coincide (grados; unos 22 m).
AJUSTE_REPARACION = 2e-4
# Uno de cada N distritos entra en la muestra del CSV.
PASO_MUESTRA = 10


def leer_distritos() -> tuple[list[dict], np.ndarray]:
    datos = json.loads(ENTRADA.read_text(encoding="utf-8"))
    props = [f["properties"] for f in datos["features"]]
    geoms = np.array([shape(f["geometry"]) for f in datos["features"]], dtype=object)
    return props, geoms


def reparar_cobertura(geoms: np.ndarray) -> tuple[np.ndarray, int]:
    """Pega a sus vecinos los distritos con bordes que no coinciden y les quita lo que se solapa."""
    invalidos = shapely.coverage_invalid_edges(geoms)
    malos = [i for i, g in enumerate(invalidos) if not g.is_empty]
    if not malos:
        return geoms, 0
    arbol = shapely.STRtree(geoms)
    salida = geoms.copy()
    for i in malos:
        vecinos = [j for j in arbol.query(geoms[i], predicate="intersects") if j != i]
        otros = shapely.union_all(salida[vecinos])
        ajustado = shapely.snap(salida[i], otros, AJUSTE_REPARACION)
        salida[i] = shapely.make_valid(shapely.difference(ajustado, otros))
    return salida, len(malos)


def solo_poligonos(g) -> list[Polygon]:
    """Los polígonos de una geometría (make_valid puede dejar líneas o colecciones)."""
    if g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    if hasattr(g, "geoms"):
        return [p for parte in g.geoms for p in solo_poligonos(parte)]
    return []


def anillo_plano(coords) -> list[float]:
    """Anillo redondeado, sin puntos repetidos seguidos ni el cierre. Lista vacía si queda sin área."""
    puntos: list[tuple[float, float]] = []
    for x, y in coords:
        p = (round(x, DECIMALES), round(y, DECIMALES))
        if not puntos or puntos[-1] != p:
            puntos.append(p)
    if len(puntos) > 1 and puntos[0] == puntos[-1]:
        puntos.pop()
    if len(set(puntos)) < 3:
        return []
    area = 0.0
    for i, (x0, y0) in enumerate(puntos):
        x1, y1 = puntos[(i + 1) % len(puntos)]
        area += x0 * y1 - x1 * y0
    if abs(area) / 2 < 1e-9:
        return []
    return [v for p in puntos for v in p]


def poligonos_planos(g) -> list[list[list[float]]]:
    salida = []
    for p in solo_poligonos(g):
        exterior = anillo_plano(p.exterior.coords)
        if not exterior:
            continue
        huecos = [h for h in (anillo_plano(i.coords) for i in p.interiors) if h]
        salida.append([exterior, *huecos])
    return salida


def poligono_de_planos(poligonos: list[list[list[float]]]):
    partes = []
    for anillos in poligonos:
        exterior, *huecos = [list(zip(a[0::2], a[1::2])) for a in anillos]
        partes.append(Polygon(exterior, huecos).buffer(0))
    return shapely.union_all(partes) if partes else Polygon()


def lineas_planas(lineas) -> list[list[float]]:
    """Bordes como listas planas, unidos en tramos largos (linemerge)."""
    if lineas.is_empty:
        return []
    unidas = shapely.line_merge(lineas)
    tramos = list(unidas.geoms) if hasattr(unidas, "geoms") else [unidas]
    salida = []
    for t in tramos:
        puntos: list[tuple[float, float]] = []
        for x, y in t.coords:
            p = (round(x, DECIMALES), round(y, DECIMALES))
            if not puntos or puntos[-1] != p:
                puntos.append(p)
        if len(puntos) >= 2:
            salida.append([v for p in puntos for v in p])
    return salida


def contornos(distritos: list[dict], largo: int, nombres: dict[str, str]) -> list[dict]:
    """Bordes de las uniones por los primeros `largo` dígitos del ubigeo."""
    grupos: dict[str, list] = defaultdict(list)
    for d in distritos:
        grupos[d["u"][:largo]].append(poligono_de_planos(d["g"]))
    salida = []
    for codigo in sorted(grupos):
        union = shapely.union_all(grupos[codigo])
        salida.append({"u": codigo, "n": nombres[codigo], "l": lineas_planas(union.boundary)})
    return salida


def generar(tolerancia: float, props: list[dict], geoms: np.ndarray) -> dict:
    simplificadas = shapely.coverage_simplify(geoms, tolerancia)
    distritos = []
    nombres_prov: dict[str, str] = {}
    nombres_dep: dict[str, str] = {}
    for p, g in sorted(zip(props, simplificadas), key=lambda par: par[0]["ubigeo"]):
        u = p["ubigeo"]
        nombres_prov[u[:4]] = p["provincia"]
        nombres_dep[u[:2]] = p["departamento"]
        distritos.append({"u": u, "n": p["distrito"], "g": poligonos_planos(g)})
    return {
        "formato": "peru-riesgo-3d/distritos-web",
        "version": 1,
        "tolerancia": tolerancia,
        "decimales": DECIMALES,
        "distritos": distritos,
        "provincias": contornos(distritos, 4, nombres_prov),
        "departamentos": contornos(distritos, 2, nombres_dep),
    }


def serializar(datos: dict) -> bytes:
    return json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def descargar_muestra() -> str | None:
    pedido = urllib.request.Request(API + RUTA_CSV, headers={"User-Agent": AGENTE, "Accept": "text/csv"})
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            texto = r.read().decode("utf-8")
    except OSError as e:
        print(f"Sin muestra del CSV: la API no respondió ({e}). Se conserva la muestra anterior, si existe.")
        return None
    filas = list(csv.reader(io.StringIO(texto)))
    if not filas or "ubigeo" not in filas[0]:
        print("Sin muestra del CSV: la respuesta no trae la columna ubigeo.")
        return None
    cabecera, cuerpo = filas[0], filas[1:]
    col = cabecera.index("ubigeo")
    ubigeos = sorted({f[col] for f in cuerpo if len(f) > col})
    elegidos = set(ubigeos[::PASO_MUESTRA])
    salida = io.StringIO()
    escritor = csv.writer(salida, lineterminator="\n")
    escritor.writerow(cabecera)
    for f in cuerpo:
        if len(f) > col and f[col] in elegidos:
            escritor.writerow(f)
    print(f"Muestra del CSV: {len(elegidos)} de {len(ubigeos)} distritos.")
    return salida.getvalue()


def main() -> None:
    props, geoms = leer_distritos()
    geoms, reparados = reparar_cobertura(geoms)
    print(f"{len(geoms)} distritos leídos; {reparados} con bordes reparados.")
    elegido: tuple[float, bytes, dict] | None = None
    for tol in TOLERANCIAS:
        datos = generar(tol, props, geoms)
        cuerpo = serializar(datos)
        puntos = sum(len(a) // 2 for d in datos["distritos"] for p in d["g"] for a in p)
        print(f"tolerancia {tol}: {len(cuerpo)} bytes, {puntos} puntos de distritos")
        if len(cuerpo) < LIMITE_BYTES:
            elegido = (tol, cuerpo, datos)
            break
    if elegido is None:
        sys.exit(f"Ninguna tolerancia deja el archivo por debajo de {LIMITE_BYTES} bytes.")
    tol, cuerpo, datos = elegido
    sin_geometria = [d["u"] for d in datos["distritos"] if not d["g"]]
    SALIDA.parent.mkdir(parents=True, exist_ok=True)
    SALIDA.write_bytes(cuerpo)
    print(
        f"Elegida tolerancia {tol}: {len(cuerpo)} bytes, {len(datos['distritos'])} distritos "
        f"({len(sin_geometria)} sin geometría tras simplificar), {len(datos['provincias'])} provincias, "
        f"{len(datos['departamentos'])} departamentos -> {SALIDA.relative_to(RAIZ).as_posix()}"
    )
    if "--sin-muestra" not in sys.argv:
        muestra = descargar_muestra()
        if muestra is not None:
            SALIDA_MUESTRA.parent.mkdir(parents=True, exist_ok=True)
            SALIDA_MUESTRA.write_text(muestra, encoding="utf-8", newline="")
            print(f"{SALIDA_MUESTRA.stat().st_size} bytes -> {SALIDA_MUESTRA.relative_to(RAIZ).as_posix()}")


if __name__ == "__main__":
    main()
