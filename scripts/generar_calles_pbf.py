"""Genera las calles y edificios 3D de cualquier distrito peruano desde el extracto OSM del Perú.

Hace lo mismo que `generar_calles_web.py`, con el mismo formato "calles-v1" y el mismo índice, pero lee
el extracto de OpenStreetMap del Perú publicado por Geofabrik
(https://download.geofabrik.de/south-america/peru-latest.osm.pbf) en vez de hacer una consulta a
Overpass por distrito. Con 1.891 distritos, eso evita unas 1.900 consultas a un servicio compartido.

Se recorre el archivo una vez por departamento (el caché de coordenadas no cabe para todo el país a la
vez con las geometrías). Para cada distrito pedido se toman las vías (`highway` de las clases de
`generar_calles_web.CLASES`) y los edificios (`building`) cuyo rectángulo toca el del distrito, y se
recortan, simplifican y escriben con las mismas funciones de `generar_calles_web.py`.

Si un archivo pasa de LIMITE_BYTES tras los ajustes de siempre (tolerancia y sin peatonales), se suben
más las tolerancias y, como último paso, se omiten los edificios más pequeños hasta entrar en el límite.
Lo aplicado queda en el índice (`tolerancia_edificios`, `sin_peatonales`, `edificios_omitidos`).

Uso:
  python -I scripts/generar_calles_pbf.py --todos                 # todos los que faltan en el índice
  python -I scripts/generar_calles_pbf.py --departamentos 04 13   # Arequipa y La Libertad
  python -I scripts/generar_calles_pbf.py --ubigeos 150118 --forzar
Requiere osmium (pyosmium) 4.x y shapely 2.1 o superior.
"""
from __future__ import annotations

import argparse
import sys
import time
from array import array
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # con -I no se agrega solo

import osmium  # noqa: E402
import shapely  # noqa: E402

import generar_calles_web as base  # noqa: E402

PBF_DEFECTO = base.RAIZ / "etl" / "_descargas" / "osm" / "peru-latest.osm.pbf"
TOLERANCIAS_EXTRA = [0.00008, 0.00012]
# Un edificio rara vez mide más de 5 km; las vías sí pueden, por eso se mide su rectángulo entero.
MARGEN_EDIFICIO = 0.05


def elegir(args, distritos: dict[str, dict], indice: dict[str, dict]) -> list[str]:
    if args.ubigeos:
        desconocidos = [u for u in args.ubigeos if u not in distritos]
        if desconocidos:
            sys.exit(f"Ubigeos que no están en distritos.geojson: {', '.join(desconocidos)}")
        pedidos = list(dict.fromkeys(args.ubigeos))
    elif args.departamentos:
        pedidos = sorted(u for u in distritos if u[:2] in set(args.departamentos))
    else:
        pedidos = sorted(distritos)
    if not args.forzar:
        pedidos = [u for u in pedidos if u not in indice]
    return pedidos


class Recolector:
    """Una pasada por el PBF: guarda cada vía o edificio que toca el rectángulo de algún distrito."""

    def __init__(self, distritos: list[dict]):
        self.distritos = distritos
        self.cajas = [shapely.box(*d["geom"].bounds) for d in distritos]
        self.arbol = shapely.STRtree(self.cajas)
        o, s, e, n = shapely.total_bounds(self.cajas)
        self.total = (o, s, e, n)
        self.cubos: list[list] = [[] for _ in distritos]

    def ver(self, w) -> None:
        etiquetas = w.tags
        highway = etiquetas.get("highway")
        es_via = highway in base.CLASE_DE
        edificio = etiquetas.get("building")
        if not es_via and edificio in (None, "no"):
            return
        o, s, e, n = self.total
        nodos = w.nodes
        if not es_via:
            primero = nodos[0].location
            if not primero.valid():
                return
            if not (o - MARGEN_EDIFICIO <= primero.lon <= e + MARGEN_EDIFICIO and s - MARGEN_EDIFICIO <= primero.lat <= n + MARGEN_EDIFICIO):
                return
        coords = array("d")
        for nd in nodos:
            loc = nd.location
            if not loc.valid():
                return  # vía cortada en el borde del extracto: se descarta entera
            coords.append(loc.lon)
            coords.append(loc.lat)
        xs, ys = coords[0::2], coords[1::2]
        caja = (min(xs), min(ys), max(xs), max(ys))
        if caja[2] < o or caja[0] > e or caja[3] < s or caja[1] > n:
            return
        tocados = self.arbol.query(shapely.box(*caja))
        if len(tocados) == 0:
            return
        guardadas = {"highway": highway} if es_via else {"building": edificio}
        if not es_via:
            for clave in ("height", "building:levels"):
                valor = etiquetas.get(clave)
                if valor is not None:
                    guardadas[clave] = valor
        elemento = (guardadas, coords)
        for i in tocados:
            self.cubos[int(i)].append(elemento)


def a_overpass(cubo: list) -> dict:
    """Mismo formato que devuelve Overpass con `out geom;`, para reutilizar `base.preparar`."""
    elementos = []
    for etiquetas, coords in cubo:
        geometria = [{"lon": coords[i], "lat": coords[i + 1]} for i in range(0, len(coords), 2)]
        elementos.append({"type": "way", "tags": etiquetas, "geometry": geometria})
    return {"elements": elementos}


def armar(cabecera: dict, vias: dict[str, list], edificios_crudos: list) -> tuple[bytes, dict, dict]:
    tolerancias = list(base.TOLERANCIAS_EDIFICIOS) + TOLERANCIAS_EXTRA
    intentos = [(t, False) for t in tolerancias] + [(tolerancias[-1], True)]
    cache: dict[float, list] = {}
    for tol, sin_peatonales in intentos:
        if tol not in cache:
            cache[tol] = [
                {"p": a, "h": h, "_area": p.area}
                for p, h in edificios_crudos
                if (a := base.anillo(p, tol)) is not None
            ]
        vias_salida = dict(vias)
        if sin_peatonales:
            vias_salida["peatonal"] = []
        edificios = [{"p": x["p"], "h": x["h"]} for x in cache[tol]]
        datos = {**cabecera, "vias": vias_salida, "edificios": edificios}
        cuerpo = base.serializar(datos)
        ajustes = {
            "tolerancia_vias": base.TOLERANCIA_VIAS,
            "tolerancia_edificios": tol,
            "sin_peatonales": sin_peatonales,
            "edificios_omitidos": 0,
        }
        if len(cuerpo) <= base.LIMITE_BYTES:
            return cuerpo, datos, {**ajustes, "excede_limite": False}

    # Último paso: se omiten los edificios más pequeños, de a 10 %, hasta entrar en el límite.
    ordenados = sorted(cache[tolerancias[-1]], key=lambda x: x["_area"], reverse=True)
    quedan = len(ordenados)
    while quedan > 0:
        quedan = int(quedan * 0.9)
        edificios = [{"p": x["p"], "h": x["h"]} for x in ordenados[:quedan]]
        datos = {**cabecera, "vias": vias_salida, "edificios": edificios}
        cuerpo = base.serializar(datos)
        if len(cuerpo) <= base.LIMITE_BYTES:
            return cuerpo, datos, {**ajustes, "edificios_omitidos": len(ordenados) - quedan, "excede_limite": False}
    return cuerpo, datos, {**ajustes, "edificios_omitidos": len(ordenados), "excede_limite": True}


def escribir(distrito: dict, cubo: list, salida: Path, fecha_osm: str | None, extraido: str) -> dict:
    vias, edificios = base.preparar(a_overpass(cubo), distrito["geom"])
    cabecera = {
        "formato": "calles-v1",
        "ubigeo": distrito["ubigeo"],
        "nombre": distrito["nombre"],
        "fuente": "OpenStreetMap",
        "licencia": "ODbL 1.0",
        "atribucion": "© colaboradores de OpenStreetMap",
        "extraido_utc": extraido,
        "datos_osm_utc": fecha_osm,
    }
    cuerpo, datos, ajustes = armar(cabecera, vias, edificios)
    if ajustes["excede_limite"]:
        raise base.ErrorDistrito(f"sigue por encima de {base.LIMITE_BYTES} bytes; no se escribió")
    archivo = salida / f"{distrito['ubigeo']}.json"
    base.escribir_atomico(archivo, cuerpo)
    por_tipo = {c: len(v) for c, v in datos["vias"].items()}
    return {
        "ubigeo": distrito["ubigeo"],
        "nombre": distrito["nombre"],
        "archivo": archivo.name,
        "vias": sum(por_tipo.values()),
        "vias_por_tipo": por_tipo,
        "edificios": len(datos["edificios"]),
        "edificios_con_altura": sum(1 for e in datos["edificios"] if e["h"] is not None),
        "bytes": len(cuerpo),
        "extraido_utc": extraido,
        "origen": "extracto Geofabrik",
        **ajustes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--todos", action="store_true", help="todos los distritos que faltan en el índice")
    grupo.add_argument("--departamentos", nargs="+", metavar="DD", help="códigos de departamento de 2 dígitos")
    grupo.add_argument("--ubigeos", nargs="+", metavar="UBIGEO", help="ubigeos de 6 dígitos")
    parser.add_argument("--forzar", action="store_true", help="regenerar aunque ya estén en el índice")
    parser.add_argument("--pbf", type=Path, default=PBF_DEFECTO, help="extracto OSM del Perú")
    parser.add_argument("--salida", type=Path, default=base.SALIDA_DEFECTO, help="carpeta de salida")
    args = parser.parse_args()

    if not args.pbf.is_file():
        sys.exit(f"No está el extracto {base.mostrar(args.pbf)}; descárgalo de Geofabrik primero.")
    distritos = base.leer_distritos()
    salida: Path = args.salida
    salida.mkdir(parents=True, exist_ok=True)
    ruta_indice = salida / "indice.json"
    indice = base.leer_indice(ruta_indice)
    pedidos = elegir(args, distritos, indice)
    if not pedidos:
        print("No hay distritos pendientes.")
        return

    por_departamento: dict[str, list[str]] = defaultdict(list)
    for u in pedidos:
        por_departamento[u[:2]].append(u)
    print(f"{len(pedidos)} distritos en {len(por_departamento)} departamentos")

    fallidos: list[tuple[str, str]] = []
    hechos = 0
    for dep in sorted(por_departamento):
        lista = [distritos[u] for u in por_departamento[dep]]
        inicio = time.monotonic()
        recolector = Recolector(lista)
        procesador = (
            osmium.FileProcessor(str(args.pbf))
            .with_locations()
            .with_filter(osmium.filter.EntityFilter(osmium.osm.WAY))
            .with_filter(osmium.filter.KeyFilter("highway", "building"))
        )
        fecha_osm = procesador.header.get("osmosis_replication_timestamp") or None
        for w in procesador:
            recolector.ver(w)
        print(f"Departamento {dep}: {len(lista)} distritos, lectura en {time.monotonic() - inicio:.0f} s")
        extraido = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for d, cubo in zip(lista, recolector.cubos):
            try:
                indice[d["ubigeo"]] = entrada = escribir(d, cubo, salida, fecha_osm, extraido)
            except Exception as e:  # un distrito malo no corta la corrida; se reporta al final
                detalle = f"{type(e).__name__}: {e}"
                print(f"  ERROR {d['ubigeo']} {d['nombre']}: {detalle}", file=sys.stderr)
                fallidos.append((d["ubigeo"], detalle))
                continue
            hechos += 1
            nota = f", {entrada['edificios_omitidos']} edificios omitidos" if entrada["edificios_omitidos"] else ""
            print(
                f"  {d['ubigeo']} {d['nombre']}: {entrada['vias']} vías, {entrada['edificios']} edificios, "
                f"{entrada['bytes']} bytes{nota}"
            )
        base.escribir_indice(ruta_indice, indice)
        del recolector

    print(f"Listos {hechos} de {len(pedidos)}. Índice: {len(indice)} distritos -> {base.mostrar(ruta_indice)}")
    if fallidos:
        sys.exit(f"{len(fallidos)} distrito(s) sin archivo: {', '.join(u for u, _ in fallidos)}")


if __name__ == "__main__":
    main()
