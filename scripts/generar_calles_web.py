"""Descarga de OpenStreetMap las calles y los edificios de distritos peruanos para la escena 3D web.

Entrada: `etl/data/distritos.geojson` (propiedades `ubigeo` de 6 dígitos y `distrito`).
Fuente: Overpass API (https://overpass-api.de/api/interpreter), una consulta por distrito con
`way[highway]` y `way[building]` dentro del rectángulo del distrito y `out geom;`.

Salidas (carpeta `--salida`, por defecto `web/public/geo/calles`):

1. `<ubigeo>.json`, JSON compacto con este formato:

   {
     "formato": "calles-v1", "ubigeo": "150142", "nombre": "VILLA EL SALVADOR",
     "fuente": "OpenStreetMap", "licencia": "ODbL 1.0",
     "atribucion": "© colaboradores de OpenStreetMap",
     "extraido_utc": "2026-12-11T15:00:00Z",   # momento de la descarga
     "datos_osm_utc": "2026-12-11T14:58:00Z",  # fecha de los datos según Overpass
     "vias": {"principal": [[[lon, lat], ...], ...], "secundaria": [...],
              "local": [...], "peatonal": [...]},
     "edificios": [{"p": [[lon, lat], ...], "h": 9.0}, {"p": [...], "h": null}]
   }

   - Cada vía es una polilínea abierta. Una vía que sale y vuelve a entrar al distrito queda en
     varias polilíneas.
   - `p` es el anillo exterior del edificio en sentido antihorario y sin repetir el primer punto al
     final. `h` es la altura en metros: `height` si es un número (se admite el sufijo "m"), si no
     `building:levels` × 3, si no null (el visor pone una por defecto).
   - Coordenadas recortadas con el polígono del distrito, simplificadas y redondeadas a 5 decimales
     (un poco más de 1 m), así que un punto del borde puede quedar a esa distancia del polígono.

2. `indice.json`, con una entrada por distrito generado (se conservan las de otros distritos ya
   presentes): ubigeo, nombre, archivo, número de vías (total y por tipo), número de edificios,
   tamaño en bytes y los ajustes aplicados para no pasar de LIMITE_BYTES.

Si un archivo pasa de LIMITE_BYTES se sube la tolerancia de simplificación de los edificios
(TOLERANCIAS_EDIFICIOS) y, si aún no basta, se quitan las vías peatonales. Lo aplicado queda en el
índice (`tolerancia_edificios`, `sin_peatonales`, `excede_limite`).

Política de uso de Overpass: una consulta a la vez, al menos PAUSA_S segundos entre distritos,
hasta REINTENTOS reintentos con espera creciente ante 429 o 504, y cabecera User-Agent propia.

Uso:
  python -I scripts/generar_calles_web.py --ubigeos 150142 150101 [--salida carpeta]
  python -I scripts/generar_calles_web.py --lima-callao        # ubigeos 1501xx y 0701xx
Requiere shapely 2.1 o superior.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import shapely
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, shape

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "etl" / "data" / "distritos.geojson"
SALIDA_DEFECTO = RAIZ / "web" / "public" / "geo" / "calles"

OVERPASS = "https://overpass-api.de/api/interpreter"
AGENTE = "peru-riesgo-3d-validador/0.1"
TIMEOUT_SERVIDOR = 90
# El cliente espera algo más que el servidor para recibir su propio aviso de tiempo agotado.
TIMEOUT_CLIENTE = TIMEOUT_SERVIDOR + 60
PAUSA_S = 5.0
REINTENTOS = 3
ESPERA_BASE_S = 15.0  # 15, 30 y 60 s entre reintentos

PREFIJOS_LIMA_CALLAO = ("1501", "0701")

CLASES = {
    "principal": ("motorway", "trunk", "primary", "motorway_link", "trunk_link", "primary_link"),
    "secundaria": ("secondary", "tertiary", "secondary_link", "tertiary_link"),
    "local": ("residential", "unclassified", "living_street", "service"),
    "peatonal": ("footway", "pedestrian", "path", "steps", "cycleway"),
}
CLASE_DE = {valor: clase for clase, valores in CLASES.items() for valor in valores}

DECIMALES = 5
TOLERANCIA_VIAS = 0.00002
TOLERANCIAS_EDIFICIOS = [0.00002, 0.00003, 0.00005]
LIMITE_BYTES = 2_000_000
METROS_POR_PISO = 3.0

NUMERO = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:m)?\s*$", re.IGNORECASE)


# --- distritos ---------------------------------------------------------------------------------

def leer_distritos() -> dict[str, dict]:
    datos = json.loads(ENTRADA.read_text(encoding="utf-8"))
    salida = {}
    for f in datos["features"]:
        p = f["properties"]
        geom = shape(f["geometry"])
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
        salida[p["ubigeo"]] = {"ubigeo": p["ubigeo"], "nombre": p["distrito"], "geom": geom}
    return salida


def elegir_ubigeos(args, distritos: dict[str, dict]) -> list[str]:
    if args.lima_callao:
        return sorted(u for u in distritos if u.startswith(PREFIJOS_LIMA_CALLAO))
    desconocidos = [u for u in args.ubigeos if u not in distritos]
    if desconocidos:
        sys.exit(f"Ubigeos que no están en {ENTRADA.relative_to(RAIZ).as_posix()}: {', '.join(desconocidos)}")
    return list(dict.fromkeys(args.ubigeos))


# --- Overpass ----------------------------------------------------------------------------------

class ErrorDistrito(RuntimeError):
    """El distrito no se puede dejar listo; no se escribe su archivo."""


class ErrorOverpass(RuntimeError):
    pass


def consulta_overpass(geom) -> str:
    oeste, sur, este, norte = geom.bounds
    caja = f"{sur:.6f},{oeste:.6f},{norte:.6f},{este:.6f}"
    tipos = "|".join(sorted(CLASE_DE))
    return (
        f"[out:json][timeout:{TIMEOUT_SERVIDOR}];\n"
        f"(\n"
        f'  way["highway"~"^({tipos})$"]({caja});\n'
        f'  way["building"]({caja});\n'
        f");\n"
        f"out geom;"
    )


def pedir_overpass(consulta: str) -> dict:
    cuerpo = urllib.parse.urlencode({"data": consulta}).encode("utf-8")
    ultimo = ""
    for intento in range(REINTENTOS + 1):
        pedido = urllib.request.Request(
            OVERPASS,
            data=cuerpo,
            method="POST",
            headers={
                "User-Agent": AGENTE,
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        espera = ESPERA_BASE_S * (2 ** intento)
        try:
            with urllib.request.urlopen(pedido, timeout=TIMEOUT_CLIENTE) as r:
                texto = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code not in (429, 504):
                detalle = e.read().decode("utf-8", "replace")[:300]
                raise ErrorOverpass(f"Overpass respondió HTTP {e.code}: {detalle}") from e
            ultimo = f"HTTP {e.code}"
            pedida = e.headers.get("Retry-After") if e.headers else None
            if pedida and pedida.isdigit():
                espera = max(espera, float(pedida))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErrorOverpass(f"No se pudo contactar con Overpass: {e}") from e
        else:
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError as e:
                raise ErrorOverpass(f"Overpass no devolvió JSON: {texto[:300]!r}") from e
            aviso = datos.get("remark", "")
            if "runtime error" in aviso:
                raise ErrorOverpass(f"Overpass cortó la consulta: {aviso}")
            return datos
        if intento < REINTENTOS:
            print(f"  Overpass {ultimo}; reintento {intento + 1}/{REINTENTOS} en {espera:.0f} s")
            time.sleep(espera)
    raise ErrorOverpass(f"Overpass siguió respondiendo {ultimo} tras {REINTENTOS} reintentos")


# --- geometría ---------------------------------------------------------------------------------

def numero(texto) -> float | None:
    if texto is None:
        return None
    m = NUMERO.match(str(texto))
    if not m:
        return None
    valor = float(m.group(1).replace(",", "."))
    return valor if valor > 0 else None


def altura(etiquetas: dict) -> float | None:
    h = numero(etiquetas.get("height"))
    if h is None:
        pisos = numero(etiquetas.get("building:levels"))
        h = pisos * METROS_POR_PISO if pisos is not None else None
    return round(h, 1) if h is not None else None


def partes(g, tipo) -> list:
    """Las piezas de un tipo (LineString o Polygon) de una geometría cualquiera."""
    if g.is_empty:
        return []
    if isinstance(g, tipo):
        return [g]
    if hasattr(g, "geoms"):
        return [p for parte in g.geoms for p in partes(parte, tipo)]
    return []


def recortar(geoms: list, distrito) -> list:
    """Recorta con el distrito; las que caen enteras dentro no se tocan."""
    if not geoms:
        return []
    shapely.prepare(distrito)
    dentro = shapely.contains(distrito, geoms)
    salida = list(geoms)
    resto = [i for i, d in enumerate(dentro) if not d]
    if resto:
        cortes = shapely.intersection([geoms[i] for i in resto], distrito)
        for i, c in zip(resto, cortes):
            salida[i] = c
    return salida


def puntos_redondeados(coords) -> list[list[float]]:
    puntos: list[list[float]] = []
    for x, y in coords:
        p = [round(x, DECIMALES), round(y, DECIMALES)]
        if not puntos or puntos[-1] != p:
            puntos.append(p)
    return puntos


def anillo(poligono: Polygon, tolerancia: float) -> list[list[float]] | None:
    simple = shapely.simplify(poligono, tolerancia, preserve_topology=True)
    simple = partes(simple, Polygon)
    if not simple:
        return None
    exterior = shapely.orient_polygons(Polygon(simple[0].exterior)).exterior
    puntos = puntos_redondeados(exterior.coords)
    if len(puntos) > 1 and puntos[0] == puntos[-1]:
        puntos.pop()
    if len({tuple(p) for p in puntos}) < 3:
        return None
    area = sum(
        x0 * y1 - x1 * y0
        for (x0, y0), (x1, y1) in zip(puntos, puntos[1:] + puntos[:1])
    )
    return puntos if area > 0 else None


def preparar(datos: dict, distrito) -> tuple[dict[str, list], list[tuple[Polygon, float | None]]]:
    """Vías ya simplificadas y redondeadas, y edificios recortados (sin simplificar aún)."""
    lineas, clases = [], []
    poligonos, alturas = [], []
    for e in datos.get("elements", []):
        if e.get("type") != "way" or "geometry" not in e:
            continue
        etiquetas = e.get("tags", {})
        coords = [(n["lon"], n["lat"]) for n in e["geometry"] if n]
        clase = CLASE_DE.get(etiquetas.get("highway"))
        if clase and len(coords) >= 2:
            lineas.append(LineString(coords))
            clases.append(clase)
        elif etiquetas.get("building") not in (None, "no") and len(coords) >= 4 and coords[0] == coords[-1]:
            p = Polygon(coords)
            if not p.is_valid:
                p = shapely.make_valid(p)
            if not p.is_empty:
                poligonos.append(p)
                alturas.append(altura(etiquetas))

    vias: dict[str, list] = {c: [] for c in CLASES}
    for clase, g in zip(clases, recortar(lineas, distrito)):
        for tramo in partes(g, LineString):
            simple = shapely.simplify(tramo, TOLERANCIA_VIAS, preserve_topology=False)
            puntos = puntos_redondeados(simple.coords)
            if len(puntos) >= 2:
                vias[clase].append(puntos)

    edificios = []
    for h, g in zip(alturas, recortar(poligonos, distrito)):
        for p in partes(g, Polygon):
            edificios.append((p, h))
    return vias, edificios


def serializar(datos: dict) -> bytes:
    return json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def armar(base: dict, vias: dict[str, list], edificios_crudos: list) -> tuple[bytes, dict, dict]:
    """Prueba tolerancias y, al final, quita peatonales hasta quedar por debajo de LIMITE_BYTES."""
    intentos = [(tol, False) for tol in TOLERANCIAS_EDIFICIOS] + [(TOLERANCIAS_EDIFICIOS[-1], True)]
    cache: dict[float, list] = {}
    for tol, sin_peatonales in intentos:
        if tol not in cache:
            cache[tol] = [
                {"p": a, "h": h} for p, h in edificios_crudos if (a := anillo(p, tol)) is not None
            ]
        vias_salida = dict(vias)
        if sin_peatonales:
            vias_salida["peatonal"] = []
        datos = {**base, "vias": vias_salida, "edificios": cache[tol]}
        cuerpo = serializar(datos)
        ajustes = {"tolerancia_vias": TOLERANCIA_VIAS, "tolerancia_edificios": tol, "sin_peatonales": sin_peatonales}
        if len(cuerpo) <= LIMITE_BYTES:
            return cuerpo, datos, {**ajustes, "excede_limite": False}
    return cuerpo, datos, {**ajustes, "excede_limite": True}


# --- índice ------------------------------------------------------------------------------------

def leer_indice(ruta: Path) -> dict[str, dict]:
    """Lee el índice previo. Si existe pero no se puede leer o está dañado, se detiene:
    nunca se sobrescribe un índice que no se leyó (web/ está fuera de git y no hay copia)."""
    try:
        texto = ruta.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f"No se pudo leer {ruta.name} ({type(e).__name__}); no se toca. Revísalo y vuelve a correr.")
    try:
        distritos = json.loads(texto)["distritos"]
        if not isinstance(distritos, list):
            raise TypeError("distritos no es una lista")
    except (ValueError, KeyError, TypeError) as e:
        sys.exit(f"{ruta.name} está dañado ({type(e).__name__}); no se toca. Repáralo o quítalo y vuelve a correr.")
    return {d["ubigeo"]: d for d in distritos if isinstance(d, dict) and isinstance(d.get("ubigeo"), str)}


def escribir_indice(ruta: Path, entradas: dict[str, dict]) -> None:
    indice = {
        "formato": "calles-indice-v1",
        "fuente": "OpenStreetMap",
        "licencia": "ODbL 1.0",
        "atribucion": "© colaboradores de OpenStreetMap",
        "limite_bytes": LIMITE_BYTES,
        "distritos": [entradas[u] for u in sorted(entradas)],
    }
    escribir_atomico(ruta, (json.dumps(indice, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def escribir_atomico(ruta: Path, contenido: bytes) -> None:
    """Escribe en un temporal y lo cambia de nombre: si se corta, no queda un JSON a medias."""
    temporal = ruta.with_name(ruta.name + ".tmp")
    try:
        temporal.write_bytes(contenido)
        os.replace(temporal, ruta)
    except BaseException:  # también Ctrl+C; no dejar un .tmp huérfano dentro de web/public
        with contextlib.suppress(OSError):  # si el borrado falla, sale el error original
            temporal.unlink(missing_ok=True)
        raise


def mostrar(ruta: Path) -> str:
    """Ruta relativa al repo; si está fuera, solo el nombre (no se imprimen rutas de usuario)."""
    try:
        return ruta.resolve().relative_to(RAIZ).as_posix()
    except ValueError:
        return ruta.name


# --- principal ---------------------------------------------------------------------------------

def procesar(distrito: dict, salida: Path) -> dict:
    inicio = time.monotonic()
    datos_osm = pedir_overpass(consulta_overpass(distrito["geom"]))
    extraido = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elementos = len(datos_osm.get("elements", []))
    vias, edificios = preparar(datos_osm, distrito["geom"])
    base = {
        "formato": "calles-v1",
        "ubigeo": distrito["ubigeo"],
        "nombre": distrito["nombre"],
        "fuente": "OpenStreetMap",
        "licencia": "ODbL 1.0",
        "atribucion": "© colaboradores de OpenStreetMap",
        "extraido_utc": extraido,
        "datos_osm_utc": datos_osm.get("osm3s", {}).get("timestamp_osm_base"),
    }
    cuerpo, datos, ajustes = armar(base, vias, edificios)
    if ajustes["excede_limite"]:
        raise ErrorDistrito(
            f"sigue por encima de {LIMITE_BYTES} bytes tras los ajustes; no se escribió el archivo"
        )
    archivo = salida / f"{distrito['ubigeo']}.json"
    escribir_atomico(archivo, cuerpo)
    por_tipo = {c: len(v) for c, v in datos["vias"].items()}
    entrada = {
        "ubigeo": distrito["ubigeo"],
        "nombre": distrito["nombre"],
        "archivo": archivo.name,
        "vias": sum(por_tipo.values()),
        "vias_por_tipo": por_tipo,
        "edificios": len(datos["edificios"]),
        "edificios_con_altura": sum(1 for e in datos["edificios"] if e["h"] is not None),
        "bytes": len(cuerpo),
        "extraido_utc": extraido,
        **ajustes,
    }
    nota = ""
    if ajustes["tolerancia_edificios"] != TOLERANCIAS_EDIFICIOS[0] or ajustes["sin_peatonales"]:
        nota = f"; ajustes: tolerancia edificios {ajustes['tolerancia_edificios']}" + (
            ", sin peatonales" if ajustes["sin_peatonales"] else ""
        )
    print(
        f"  {elementos} elementos OSM -> vías {por_tipo}, {entrada['edificios']} edificios, "
        f"{len(cuerpo)} bytes en {time.monotonic() - inicio:.0f} s -> {mostrar(archivo)}{nota}"
    )
    return entrada


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--ubigeos", nargs="+", metavar="UBIGEO", help="ubigeos de 6 dígitos")
    grupo.add_argument("--lima-callao", action="store_true", help="todos los distritos 1501xx y 0701xx")
    parser.add_argument("--salida", type=Path, default=SALIDA_DEFECTO, help="carpeta de salida")
    args = parser.parse_args()

    distritos = leer_distritos()
    ubigeos = elegir_ubigeos(args, distritos)
    salida: Path = args.salida
    salida.mkdir(parents=True, exist_ok=True)
    ruta_indice = salida / "indice.json"
    indice = leer_indice(ruta_indice)

    fallidos: list[tuple[str, str]] = []
    for n, u in enumerate(ubigeos):
        if n > 0:
            time.sleep(PAUSA_S)
        d = distritos[u]
        print(f"[{n + 1}/{len(ubigeos)}] {u} {d['nombre']}")
        try:
            indice[u] = procesar(d, salida)
        except Exception as e:  # un distrito malo no corta la corrida; se reporta al final
            detalle = f"{type(e).__name__}: {e}"
            print(f"  ERROR en {u} {d['nombre']}: {detalle}", file=sys.stderr)
            fallidos.append((u, detalle))
            continue
        escribir_indice(ruta_indice, indice)

    print(f"Índice: {len(indice)} distritos -> {mostrar(ruta_indice)}")
    if fallidos:
        sys.exit(f"{len(fallidos)} distrito(s) sin datos: {', '.join(u for u, _ in fallidos)}")


if __name__ == "__main__":
    main()
