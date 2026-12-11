"""S13 · SENAMHI: avisos meteorológicos (lista embebida en la página) y sus zonas (WFS público de IDESEP).

La página https://www.senamhi.gob.pe/?p=aviso-meteorologico trae la lista completa en la
variable JavaScript AVMET_FILAS. Cada aviso tiene mapas por día en el GeoServer público
idesep.senamhi.gob.pe (capa g_aviso:view_aviso, viewparams qry:<nro>_<mapa>_<año>).
El servicio WFS no envía cabeceras CORS: los datos los trae el ETL, no el navegador.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente

PAGINA = "https://www.senamhi.gob.pe/?p=aviso-meteorologico"
WFS = "https://idesep.senamhi.gob.pe/geoserver/g_aviso/ows"
MAX_GEOJSON_BYTES = 30_000_000
# Posiciones de cada fila de AVMET_FILAS, deducidas del render de la tabla en la misma página.
COLUMNAS = ["estado", "id", "anio", "titulo", "nro", "emision", "inicio", "fin", "duracion_h", "nivel"]
TIPOS = [str, str, int, str, int, str, str, str, (int, str), int]
PROPIEDADES_WFS = ["nro_aviso", "nro_mapa", "nivel", "fecha_emi", "fech_ini", "fech_fin"]


class ErrorFormato(ValueError):
    pass


def _variable_js(html: str, nombre: str):
    m = re.search(rf"var {nombre} = (.*?);\s*\n", html, re.S)
    if not m:
        raise ErrorFormato(f"no se encontró la variable {nombre}")
    return json.loads(m.group(1))


def extraer_avisos(html: str) -> tuple[list[dict], dict]:
    """Filas de AVMET_FILAS como diccionarios y la tabla de niveles AVMET_NIVELES."""
    filas = _variable_js(html, "AVMET_FILAS")
    niveles = _variable_js(html, "AVMET_NIVELES")
    avisos = []
    for i, f in enumerate(filas):
        if len(f) != len(COLUMNAS):
            raise ErrorFormato(f"fila {i}: {len(f)} columnas, se esperaban {len(COLUMNAS)}")
        for col, valor, tipo in zip(COLUMNAS, f, TIPOS):
            if not isinstance(valor, tipo):
                raise ErrorFormato(f"fila {i}, columna {col}: tipo {type(valor).__name__}")
        avisos.append(dict(zip(COLUMNAS, f)))
    return avisos, niveles


def resumir_avisos(avisos: list[dict], niveles: dict) -> dict:
    return {
        "n_avisos": len(avisos),
        "estados": dict(Counter(a["estado"] or "histórico" for a in avisos)),
        "niveles": {niveles.get(str(k), {}).get("etiqueta", str(k)): n for k, n in Counter(a["nivel"] for a in avisos).most_common()},
        "emision_min": min((a["emision"] for a in avisos), default=None),
        "emision_max": max((a["emision"] for a in avisos), default=None),
        "vigentes": [{k: a[k] for k in ("nro", "anio", "titulo", "inicio", "fin", "nivel")} for a in avisos if a["estado"] == "v"],
    }


def params_wfs(nro: int, mapa: int, anio: int) -> dict:
    return {"service": "WFS", "version": "1.0.0", "request": "GetFeature", "typeName": "g_aviso:view_aviso",
            "outputFormat": "application/json", "viewparams": f"qry:{nro}_{mapa}_{anio}", "cql_filter": "cod_even<>13"}


def resumir_geojson(data: dict) -> dict:
    fs = data.get("features") or []
    props = [f.get("properties") or {} for f in fs]
    faltantes = sorted({c for p in props for c in PROPIEDADES_WFS if c not in p})
    return {
        "n_zonas": len(fs),
        "crs": (data.get("crs") or {}).get("properties", {}).get("name"),
        "geometrias": dict(Counter((f.get("geometry") or {}).get("type") for f in fs)),
        "niveles": sorted({p.get("nivel") for p in props if p.get("nivel")}),
        "vigencia": sorted({(p.get("fech_ini"), p.get("fech_fin")) for p in props}),
        "propiedades": sorted({k for p in props for k in p}),
        "propiedades_faltantes": faltantes,
    }


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    nombre = "SENAMHI · Avisos meteorológicos y zonas (WFS IDESEP)"
    with crear_cliente() as c:
        rp = pedir(c, PAGINA)
        peticiones.append(rp.resumen())
        if not rp.ok:
            return ResultadoFuente(id="S13", nombre=nombre, url_principal=PAGINA, peticiones=peticiones, **campos_http(rp),
                                   veredicto="MANUAL", motivo=f"La página de avisos no respondió: {rp.error}")
        try:
            avisos, niveles = extraer_avisos(rp.texto())
        except (ErrorFormato, json.JSONDecodeError) as e:
            return ResultadoFuente(id="S13", nombre=nombre, url_principal=PAGINA, peticiones=peticiones, **campos_http(rp),
                                   veredicto="MANUAL", motivo=f"Cambió el formato de la lista de avisos: {e}")
        resumen = resumir_avisos(avisos, niveles)
        detalles["lista"] = resumen
        detalles["niveles_pagina"] = niveles
        if ctx.guardar_fixtures:
            ctx.fixture("senamhi_avisos_fragmento.json", {"AVMET_FILAS": [[a[k] for k in COLUMNAS] for a in avisos[:30]],
                                                         "AVMET_NIVELES": niveles})
        # Zonas del aviso más reciente (mapa 1). Los avisos llegan ordenados del más nuevo al más antiguo.
        recientes = sorted(avisos, key=lambda a: (a["emision"], a["nro"]), reverse=True)
        if not recientes:
            return ResultadoFuente(id="S13", nombre=nombre, url_principal=PAGINA, peticiones=peticiones, **campos_http(rp),
                                   n_registros=0, veredicto="MANUAL", detalles=detalles, motivo="La lista de avisos está vacía.")
        ultimo = recientes[0]
        rw = pedir(c, WFS, params=params_wfs(ultimo["nro"], 1, ultimo["anio"]), max_bytes_memoria=MAX_GEOJSON_BYTES)
        peticiones.append(rw.resumen())
    detalles["wfs_cors"] = rw.headers.get("access-control-allow-origin")
    fecha = resumen["emision_max"]
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    comun = dict(id="S13", nombre=nombre, url_principal=PAGINA, peticiones=peticiones, **campos_http(rp),
                 n_registros=len(avisos), registro_mas_reciente=fecha, antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc),
                 detalles=detalles, errores=errores)
    if not rw.ok:
        return ResultadoFuente(**comun, veredicto="APTA CON FALLBACK",
                               motivo=f"Lista de {len(avisos)} avisos leída, pero el WFS de zonas falló: {rw.error}. "
                                      "Fallback: avisos sin polígono (solo lista).")
    try:
        geo = rw.json()
    except json.JSONDecodeError as e:
        return ResultadoFuente(**comun, veredicto="APTA CON FALLBACK",
                               motivo=f"Lista leída; el WFS no devolvió JSON ({e}). Fallback: avisos sin polígono.")
    rg = resumir_geojson(geo)
    detalles["wfs_aviso_probado"] = {"nro": ultimo["nro"], "anio": ultimo["anio"], "titulo": ultimo["titulo"],
                                     "tamano_bytes": rw.tamano_bytes, **rg}
    if ctx.guardar_fixtures and geo.get("features"):
        menor = min(geo["features"], key=lambda f: len(json.dumps(f.get("geometry"))))
        # "respons" es el usuario del funcionario que emitió el aviso: no se guarda (el repositorio es público).
        menor = {**menor, "properties": {k: v for k, v in (menor.get("properties") or {}).items() if k != "respons"}}
        ctx.fixture("senamhi_wfs_zona.json", {"type": "FeatureCollection", "crs": geo.get("crs"), "features": [menor]})
    if rg["n_zonas"] == 0 or rg["propiedades_faltantes"]:
        return ResultadoFuente(**comun, veredicto="APTA CON FALLBACK",
                               motivo=f"Lista leída; el WFS respondió con {rg['n_zonas']} zonas y le faltan "
                                      f"{rg['propiedades_faltantes']}. Fallback: avisos sin polígono.")
    return ResultadoFuente(
        **comun, veredicto="APTA CON FALLBACK",
        motivo=(f"{len(avisos)} avisos ({resumen['emision_min']} a {fecha}), {len(resumen['vigentes'])} vigentes; el aviso "
                f"{ultimo['nro']}-{ultimo['anio']} trae {rg['n_zonas']} zonas {rg['geometrias']} en {rg['crs']}. "
                "La lista sale de una variable JavaScript de la página (producto marcado 'experimental'): fallback carga manual."),
    )
