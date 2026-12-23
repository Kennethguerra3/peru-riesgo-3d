"""S13 · Avisos meteorológicos vigentes y emitidos de SENAMHI -> `fact_avisos_senamhi`.

La lista sale de la API pública del Observatorio de SENAMHI (`API_AVISOS`, sin clave; la usa la página
`PAGINA_AVISOS`). Hasta diciembre de 2026 salía de la variable `AVMET_FILAS` de la página antigua
`?p=aviso-meteorologico`, que ahora lleva al Observatorio y ya no la trae. Se guardan los avisos "Vigente"
y los "Emitido" (publicados, con inicio en los días siguientes); los cancelados y cualquier otro estado no.
Las zonas de cada aviso salen del WFS
público de IDESEP (un mapa por día). Las zonas se cruzan con los distritos y se guardan como
`ubigeos_json` (lista ordenada). De cada zona solo se toman la geometría y `nivel` (la zona "Nivel 1" es
el resto del país, sin aviso, y se descarta): el resto de sus propiedades, incluida `respons` (usuario del
funcionario que emitió el aviso), no se lee ni se guarda.
Si la lista viene vacía o con otro formato, el lote queda sin filas y no se toca nada. Si el WFS
falla o no trae zonas para un aviso, se conservan las que ya había; si no había, queda sin zonas.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import shapely
from shapely.errors import ShapelyError
from shapely.geometry import shape

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar, es_fallo_de_red
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import limpiar_texto
from etl.common.lote import Lote
from etl.fase0_puente import WFS_AVISOS, params_wfs
from etl.transform.ubigeo import indice_por_defecto

TABLA = "fact_avisos_senamhi"
CLAVE = ["anio", "nro_aviso"]
ZONA_LIMA = ZoneInfo("America/Lima")
API_AVISOS = "https://servicios.senamhi.gob.pe/api/risks/weather-warnings"
PAGINA_AVISOS = "https://observatorio.senamhi.gob.pe/gestion-riesgo-desastres/avisos-meteorologicos"
ESTADOS_GUARDADOS = {"Vigente", "Emitido"}
# Etiquetas que daba la página antigua por nivel; la API trae otro nombre (visto: "Fuerte" en 3, "Extrema" en 4). La API, el
# visual y el modelo de Power BI leen estas etiquetas, así que se conservan. Un nivel nuevo usa el nombre de la API.
ETIQUETAS_NIVEL = {1: "NIVEL 1", 2: "AMARILLO", 3: "NARANJA", 4: "ROJO"}
# Un aviso trae un mapa por día (hasta 4 en los avisos vistos); se pide mapa a mapa hasta el primero vacío.
MAX_MAPAS = 8
MAX_LISTA_BYTES = 5 * MB
MAX_WFS_BYTES = 10 * MB
# Lo que lanzan `shape` y `make_valid` con una geometría rara (comprobado con shapely 2.2): GeometryTypeError y
# GEOSException (ambas ShapelyError), KeyError, TypeError, ValueError y AttributeError.
ERRORES_GEOMETRIA = (ShapelyError, KeyError, TypeError, ValueError, AttributeError)
AVISO_FORMATO = "La lista de avisos de SENAMHI vino vacía o con un formato inesperado; no se escribió nada"


def _texto_utc(fecha: datetime) -> str:
    return fecha.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fecha_lima(texto) -> datetime:
    """Fecha de la API ("22/12/2026 16:08 horas", hora de Lima) con su zona. ValueError si no tiene ese formato."""
    if not isinstance(texto, str):
        raise ValueError("fecha que no es texto")
    return datetime.strptime(texto.strip().removesuffix("horas").strip(), "%d/%m/%Y %H:%M").replace(tzinfo=ZONA_LIMA)


def _es_entero(valor) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool)


def _leer_lista(texto: str) -> list[dict]:
    """Avisos vigentes y emitidos de la respuesta de la API, ya como filas (sin zonas).

    Lanza ValueError si la respuesta no es la esperada: entonces no se escribe nada.
    """
    datos = json.loads(texto)
    if not isinstance(datos, dict) or datos.get("status") is not True or not isinstance(datos.get("data"), list):
        raise ValueError("la API no devolvió la lista de avisos")
    filas = []
    for aviso in datos["data"]:
        if not isinstance(aviso, dict):
            raise ValueError("aviso que no es un objeto")
        estado, cancelado = aviso.get("status"), aviso.get("cancelled")
        if not (_es_entero(aviso.get("number")) and _es_entero(aviso.get("year")) and isinstance(estado, str)
                and isinstance(cancelado, bool)):
            raise ValueError("aviso sin número, año, estado o marca de cancelado")
        if cancelado or estado not in ESTADOS_GUARDADOS:
            continue
        nivel, titulo = aviso.get("level"), aviso.get("title")
        if not isinstance(nivel, dict) or not _es_entero(nivel.get("code")) or not isinstance(titulo, str):
            raise ValueError("aviso sin nivel o sin título")
        etiqueta = ETIQUETAS_NIVEL.get(nivel["code"]) or nivel.get("name") or f"Nivel {nivel['code']}"
        filas.append({"anio": aviso["year"], "nro_aviso": aviso["number"], "titulo": titulo, "nivel": str(etiqueta),
                      "inicio_utc": _texto_utc(_fecha_lima(aviso.get("startDate"))),
                      # "23:59" cierra el minuto: la vigencia termina a las 23:59:59, como en el WFS.
                      "fin_utc": _texto_utc(_fecha_lima(aviso.get("endDate")) + timedelta(seconds=59)),
                      "url": PAGINA_AVISOS, "emision": _fecha_lima(aviso.get("emissionDate"))})
    return filas


def _es_nivel_1(zona: dict) -> bool:
    """True si la zona es "Nivel 1": el resto del país, sin aviso (blanco en el mapa de SENAMHI).

    Cada mapa del WFS trae una zona por nivel, también la de Nivel 1, que cubre todo lo que no tiene
    aviso. Si se contara, el aviso quedaría asignado a los 1.891 distritos (pasó con los avisos 506 a 512).
    """
    propiedades = zona.get("properties")
    nivel = propiedades.get("nivel") if isinstance(propiedades, dict) else None
    return isinstance(nivel, str) and nivel.strip().lower().replace(" ", "") == "nivel1"


def _geometrias(texto: str) -> tuple[list, int]:
    """Geometrías de las zonas con aviso (Nivel 2 o más) y cuántas zonas trajo el mapa, Nivel 1 incluido.

    De cada zona solo se lee `nivel`, para descartar la de Nivel 1; lo demás (`respons` incluido) no se lee.
    """
    datos = json.loads(texto)
    zonas = datos.get("features") if isinstance(datos, dict) else None
    if not isinstance(zonas, list):
        raise ValueError("El WFS no devolvió una lista de zonas")
    geometrias = []
    for zona in zonas:
        geometria = zona.get("geometry") if isinstance(zona, dict) else None
        if not geometria or _es_nivel_1(zona):
            continue
        try:
            figura = shape(geometria)
            geometrias.append(figura if figura.is_valid else shapely.make_valid(figura))
        except ERRORES_GEOMETRIA as exc:  # shapely 2.2 lanza ShapelyError, KeyError, TypeError, ValueError o AttributeError
            raise ValueError(f"Geometría ilegible en el WFS ({type(exc).__name__})") from exc
    return geometrias, len(zonas)


def _ubigeos_del_aviso(ctx: Contexto, nro: int, anio: int) -> list[str] | None:
    """Ubigeos de las zonas del aviso (todos sus mapas) o None si el WFS no trae ninguna."""
    idx = indice_por_defecto()
    ubigeos: set[str] = set()
    for mapa in range(1, MAX_MAPAS + 1):
        resp = descargar(ctx.cliente, WFS_AVISOS, params=params_wfs(nro, mapa, anio), max_bytes=MAX_WFS_BYTES)
        geometrias, zonas = _geometrias(resp.texto())
        if not zonas:
            break
        for g in geometrias:
            ubigeos.update(idx.distritos_que_tocan(g))
    return sorted(ubigeos) or None


def _vacio(aviso: str) -> list[Lote]:
    return [Lote("S13", TABLA, CLAVE, [], aviso=aviso)]


def extraer(ctx: Contexto) -> list[Lote]:
    """Avisos vigentes y emitidos con sus zonas. Un error HTTP de la API sube como excepción."""
    lista = descargar(ctx.cliente, API_AVISOS, max_bytes=MAX_LISTA_BYTES)
    try:
        base = _leer_lista(lista.texto())
    except ValueError:  # JSON ilegible (JSONDecodeError es ValueError) o campos con otro formato
        return _vacio(AVISO_FORMATO)
    if not base:
        return _vacio("SENAMHI no tiene avisos vigentes ni emitidos; no se escribió nada")
    emision = max(fila.pop("emision") for fila in base).astimezone(timezone.utc)

    previas: dict[tuple[int, int], str | None] | None = None
    avisos_texto: list[str] = []
    red_caida = False  # tras un fallo de red no se insiste: cada intento tarda hasta 127 s y el job tiene tope de tiempo
    for fila in base:
        if red_caida:
            ubigeos, motivo = None, "el WFS no respondió (no se volvió a intentar tras el primer fallo de red)"
        else:
            try:
                ubigeos = _ubigeos_del_aviso(ctx, fila["nro_aviso"], fila["anio"])
                motivo = None if ubigeos else "el WFS no trajo zonas"
            except (FuenteNoDisponible, ValueError, ShapelyError) as exc:  # red, HTTP, JSON o geometría ilegible
                ubigeos, motivo = None, f"el WFS falló ({type(exc).__name__})"
                red_caida = es_fallo_de_red(exc)
        if ubigeos:
            fila["ubigeos_json"] = json.dumps(ubigeos)
            continue
        if previas is None:  # solo se lee D1 si alguna zona falló
            previas = {(f["anio"], f["nro_aviso"]): f["ubigeos_json"] for f in ctx.d1.consultar(
                f"SELECT anio, nro_aviso, ubigeos_json FROM {TABLA}").filas}
        fila["ubigeos_json"] = previas.get((fila["anio"], fila["nro_aviso"]))
        avisos_texto.append(limpiar_texto(f"Aviso {fila['nro_aviso']}-{fila['anio']}: {motivo}; "
                                          + ("se conservaron sus zonas anteriores" if fila["ubigeos_json"] else "queda sin zonas")))
    return [Lote("S13", TABLA, CLAVE, base, fecha_dato_utc=emision, aviso="; ".join(avisos_texto) or None)]
