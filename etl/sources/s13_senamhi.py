"""S13 · Avisos meteorológicos vigentes de SENAMHI -> `fact_avisos_senamhi`.

La lista sale de la página de avisos (variable `AVMET_FILAS`) y las zonas de cada aviso, del WFS
público de IDESEP (un mapa por día). Las zonas se cruzan con los distritos y se guardan como
`ubigeos_json` (lista ordenada). De cada zona solo se toman la geometría y `nivel` (la zona "Nivel 1" es
el resto del país, sin aviso, y se descarta): el resto de sus propiedades, incluida `respons` (usuario del
funcionario que emitió el aviso), no se lee ni se guarda.
Si la página viene vacía o con otras columnas, el lote queda sin filas y no se toca nada. Si el WFS
falla o no trae zonas para un aviso, se conservan las que ya había; si no había, queda sin zonas.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import shapely
from shapely.errors import ShapelyError
from shapely.geometry import shape

from etl.common.contexto import Contexto
from etl.common.descarga import MB, descargar, es_fallo_de_red
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import limpiar_texto
from etl.common.lote import Lote
from etl.fase0_puente import PAGINA_AVISOS, WFS_AVISOS, extraer_avisos, params_wfs
from etl.transform.ubigeo import indice_por_defecto

TABLA = "fact_avisos_senamhi"
CLAVE = ["anio", "nro_aviso"]
ZONA_LIMA = ZoneInfo("America/Lima")
# Un aviso trae un mapa por día (hasta 4 en los avisos vistos); se pide mapa a mapa hasta el primero vacío.
MAX_MAPAS = 8
MAX_PAGINA_BYTES = 5 * MB
MAX_WFS_BYTES = 10 * MB
# Lo que lanzan `shape` y `make_valid` con una geometría rara (comprobado con shapely 2.2): GeometryTypeError y
# GEOSException (ambas ShapelyError), KeyError, TypeError, ValueError y AttributeError.
ERRORES_GEOMETRIA = (ShapelyError, KeyError, TypeError, ValueError, AttributeError)
AVISO_FORMATO = "La lista de avisos de SENAMHI vino vacía o con un formato inesperado; no se escribió nada"


def _texto_utc(fecha: datetime) -> str:
    return fecha.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _inicio_utc(dia: str) -> str:
    """00:00 de Lima del día indicado, en UTC."""
    return _texto_utc(datetime.combine(date.fromisoformat(dia), datetime.min.time(), tzinfo=ZONA_LIMA))


def _fin_utc(dia: str) -> str:
    """23:59:59 de Lima del día indicado, en UTC (así termina la vigencia en el WFS)."""
    siguiente = datetime.combine(date.fromisoformat(dia) + timedelta(days=1), datetime.min.time(), tzinfo=ZONA_LIMA)
    return _texto_utc(siguiente - timedelta(seconds=1))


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
    """Avisos vigentes con sus zonas. Un error HTTP de la página sube como excepción."""
    pagina = descargar(ctx.cliente, PAGINA_AVISOS, max_bytes=MAX_PAGINA_BYTES)
    try:
        avisos, niveles = extraer_avisos(pagina.texto())
    except ValueError:  # ErrorFormato y JSON ilegible
        return _vacio(AVISO_FORMATO)
    vigentes = [a for a in avisos if a["estado"] == "v"]
    if not vigentes:
        return _vacio("SENAMHI no tiene avisos vigentes; no se escribió nada")
    try:
        emision = max(datetime.fromisoformat(a["emision"]).replace(tzinfo=timezone.utc) for a in avisos)
        base = [{"anio": a["anio"], "nro_aviso": a["nro"], "titulo": a["titulo"],
                 "nivel": (niveles.get(str(a["nivel"])) or {}).get("etiqueta") or f"Nivel {a['nivel']}",
                 "inicio_utc": _inicio_utc(a["inicio"]), "fin_utc": _fin_utc(a["fin"]), "url": PAGINA_AVISOS}
                for a in vigentes]
    except (ValueError, TypeError, AttributeError):
        return _vacio(AVISO_FORMATO)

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
