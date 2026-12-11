"""S4 · SIGRID (CENEPRED) ArcGIS REST: inventario nacional de capas accesibles sin credenciales.

1. Recorre el catálogo anónimo (carpetas y servicios) y lee cada capa con ?f=json.
2. Para cada capa con Query hace una consulta mínima en GeoJSON y un returnCountOnly.
3. Lee la configuración pública del visor SIGRID (viewer.js), extrae los servicios que
   usa y comprueba si responden SIN token (no se pide ni se usa ningún token).
4. Escribe el inventario en fase0/salidas/sigrid_inventario_capas.{json,csv}.
"""
from __future__ import annotations

import csv
import json
import logging

from pydantic import ValidationError

from conectores.base import Contexto, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente
from parsers import (
    PATRON_RIESGO,
    ErrorArcgis,
    departamentos_en_texto,
    extraer_servicios_arcgis,
    parse_arcgis_layer,
    resumen_capa,
    revisar_error_arcgis,
)

log = logging.getLogger("validador.s4")
SERVIDOR = "https://sigrid.cenepred.gob.pe/arcgis/rest/services"
VISOR_JS = "https://sigrid.cenepred.gob.pe/sigridv3/js/config/viewer.js"
LIMITE_CAPAS_CONSULTA_TOTAL = 80  # por encima, la consulta mínima se limita a capas de riesgo/peligro
TIPOS_CONSULTABLES = ("MapServer", "FeatureServer")


def _json(r):
    try:
        return r.json()
    except ValueError:
        return None


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, inventario = [], [], []
    detalles: dict = {}
    with crear_cliente() as c:
        # ---------------------------------------------------- 1) catálogo anónimo
        r_root = pedir(c, SERVIDOR, params={"f": "json"})
        peticiones.append(r_root.resumen())
        raiz = _json(r_root) if r_root.ok else None
        if raiz is None:
            return ResultadoFuente(id="S4", nombre="SIGRID ArcGIS REST", url_principal=r_root.url, peticiones=peticiones,
                                   **campos_http(r_root), veredicto="DESCARTADA",
                                   motivo=f"El catálogo REST no respondió JSON: {r_root.error}")
        r_info = pedir(c, SERVIDOR.replace("/services", "/info"), params={"f": "json"})
        peticiones.append(r_info.resumen())
        detalles["rest_info"] = _json(r_info) if r_info.ok else r_info.error
        servicios = list(raiz.get("services", []))
        carpetas_vistas: dict[str, int] = {}
        cola = list(raiz.get("folders", []))
        while cola:
            carpeta = cola.pop(0)
            rf = pedir(c, f"{SERVIDOR}/{carpeta}", params={"f": "json"})
            peticiones.append(rf.resumen())
            jf = _json(rf) or {}
            carpetas_vistas[carpeta] = len(jf.get("services", []))
            servicios += jf.get("services", [])
            cola += [f"{carpeta}/{sub}" if "/" not in sub else sub for sub in jf.get("folders", [])]
        detalles["catalogo_anonimo"] = {"version": raiz.get("currentVersion"), "carpetas": carpetas_vistas,
                                        "servicios": [f"{s['name']} ({s['type']})" for s in servicios]}

        # ---------------------------------------------------- 2) capas de cada servicio
        capas_pendientes = []
        for s in servicios:
            if s["type"] not in TIPOS_CONSULTABLES:
                inventario.append({"origen": "catalogo_anonimo", "servicio": s["name"], "tipo_servicio": s["type"],
                                   "acceso": "no aplica (no es Map/FeatureServer)"})
                continue
            url_srv = f"{SERVIDOR}/{s['name']}/{s['type']}"
            rs = pedir(c, url_srv, params={"f": "json"})
            peticiones.append(rs.resumen())
            js = _json(rs) or {}
            if "error" in js:
                inventario.append({"origen": "catalogo_anonimo", "servicio": s["name"], "tipo_servicio": s["type"],
                                   "acceso": f"error {js['error'].get('code')}: {js['error'].get('message')}"})
                continue
            for capa in js.get("layers", []):
                capas_pendientes.append((s, url_srv, capa))
        limitar = len(capas_pendientes) > LIMITE_CAPAS_CONSULTA_TOTAL
        detalles["consulta_minima_limitada_a_capas_de_riesgo"] = limitar
        primera_capa_guardada = False
        for s, url_srv, capa in capas_pendientes:
            url_capa = f"{url_srv}/{capa['id']}"
            rc = pedir(c, url_capa, params={"f": "json"})
            peticiones.append(rc.resumen())
            fila = {"origen": "catalogo_anonimo", "servicio": s["name"], "tipo_servicio": s["type"], "url_capa": url_capa}
            try:
                info = parse_arcgis_layer(_json(rc) or {})
            except (ErrorArcgis, ValidationError) as e:
                fila["acceso"] = f"error: {e}"
                inventario.append(fila)
                continue
            if ctx.guardar_fixtures and not primera_capa_guardada:
                ctx.fixture("arcgis_layer_info.json", _json(rc))
            fila.update(resumen_capa(info))
            fila["acceso"] = "anónimo OK"
            fila["departamentos"] = departamentos_en_texto(f"{s['name']} {info.name}")
            fila["sugiere_riesgo"] = bool(PATRON_RIESGO.search(f"{s['name']} {info.name}"))
            if info.soporta_query and (not limitar or fila["sugiere_riesgo"]):
                rq = pedir(c, f"{url_capa}/query", params={"where": "1=1", "outFields": "*", "resultRecordCount": 1, "f": "geojson"})
                rn = pedir(c, f"{url_capa}/query", params={"where": "1=1", "returnCountOnly": "true", "f": "json"})
                peticiones += [rq.resumen(), rn.resumen()]
                jq, jn = _json(rq), _json(rn)
                fila["consulta_minima_status"] = rq.status
                fila["consulta_minima_content_type"] = rq.content_type
                if isinstance(jq, dict) and "error" not in jq:
                    feats = jq.get("features", [])
                    fila["consulta_minima_n_features"] = len(feats)
                    fila["consulta_minima_propiedades"] = list((feats[0].get("properties") or {}).keys()) if feats else []
                    if ctx.guardar_fixtures and not primera_capa_guardada:
                        ctx.fixture("arcgis_query_geojson.json", jq)
                else:
                    fila["consulta_minima_error"] = (jq or {}).get("error") if isinstance(jq, dict) else rq.error
                fila["conteo"] = jn.get("count") if isinstance(jn, dict) else None
                if ctx.guardar_fixtures and not primera_capa_guardada and isinstance(jn, dict):
                    ctx.fixture("arcgis_count.json", jn)
            primera_capa_guardada = True
            inventario.append(fila)

        # ---------------------------------------------------- 3) servicios del visor SIGRID
        rv = pedir(c, VISOR_JS)
        peticiones.append(rv.resumen())
        visor = extraer_servicios_arcgis(rv.texto()) if rv.ok else []
        detalles["visor_js"] = {"url": VISOR_JS, "status": rv.status, "servicios_referenciados": visor,
                                "usa_token": "registerToken" in rv.texto() if rv.ok else None}
        token_guardado = False
        for ruta in visor:
            url = f"{SERVIDOR}{ruta}"
            r = pedir(c, url, params={"f": "json"})
            peticiones.append(r.resumen())
            j = _json(r)
            fila = {"origen": "visor_sigrid (viewer.js)", "servicio": ruta.strip("/"), "tipo_servicio": ruta.rsplit("/", 1)[-1],
                    "url_capa": url, "departamentos": departamentos_en_texto(ruta),
                    "sugiere_riesgo": bool(PATRON_RIESGO.search(ruta))}
            try:
                revisar_error_arcgis(j)
                fila["acceso"] = "anónimo OK" if isinstance(j, dict) else f"respuesta no JSON ({r.status})"
                if isinstance(j, dict):
                    fila["n_capas"] = len(j.get("layers", []))
                    fila["capas"] = [f"{l['id']}:{l['name']}" for l in j.get("layers", [])][:200]
            except ErrorArcgis as e:
                fila["acceso"] = f"error {e.code}: {e.message}"
                if e.code == 499 and ctx.guardar_fixtures and not token_guardado:
                    ctx.fixture("arcgis_error_token_required.json", j)
                    token_guardado = True
            inventario.append(fila)

    # ---------------------------------------------------- 4) inventario y veredicto
    ctx.dir_salidas.mkdir(parents=True, exist_ok=True)
    (ctx.dir_salidas / "sigrid_inventario_capas.json").write_text(json.dumps(inventario, ensure_ascii=False, indent=2), encoding="utf-8")
    columnas = ["origen", "servicio", "tipo_servicio", "url_capa", "acceso", "id", "nombre", "tipo", "geometria", "capabilities",
                "soporta_query", "maxRecordCount", "supportedQueryFormats", "soporta_geojson", "wkid", "conteo",
                "consulta_minima_status", "consulta_minima_n_features", "sugiere_riesgo", "departamentos", "n_capas", "campos"]
    with open(ctx.dir_salidas / "sigrid_inventario_capas.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=columnas, extrasaction="ignore")
        w.writeheader()
        for fila in inventario:
            w.writerow({k: (";".join(map(str, v)) if isinstance(v, list) else v) for k, v in fila.items()})

    accesibles = [f for f in inventario if f.get("acceso") == "anónimo OK"]
    riesgo_ok = [f for f in accesibles if f.get("sugiere_riesgo") and f.get("soporta_query")]
    protegidos = [f for f in inventario if str(f.get("acceso", "")).startswith("error 499")]
    deps_ok = sorted({d for f in riesgo_ok for d in f.get("departamentos", [])})
    deps_ref = sorted({d for f in protegidos for d in f.get("departamentos", [])})
    detalles["resumen_inventario"] = {
        "filas": len(inventario), "capas_accesibles_anonimas": len(accesibles),
        "capas_riesgo_con_query_accesibles": len(riesgo_ok),
        "servicios_protegidos_499": len(protegidos),
        "departamentos_con_capas_riesgo_accesibles": deps_ok,
        "departamentos_mencionados_en_servicios_protegidos": deps_ref,
    }
    detalles["archivos"] = ["salidas/sigrid_inventario_capas.json", "salidas/sigrid_inventario_capas.csv"]
    if riesgo_ok:
        veredicto = "APTA"
        motivo = f"{len(riesgo_ok)} capas de riesgo/peligro con Query accesibles sin credenciales."
    else:
        veredicto = "DESCARTADA"
        motivo = (f"El catálogo anónimo solo publica {len(accesibles)} capa(s) de ejemplo ({', '.join(sorted({f['servicio'] for f in accesibles})) or 'ninguna'}); "
                  f"las carpetas temáticas aparecen vacías y {len(protegidos)} servicios del visor (Cartografia_Peligros, "
                  "Cartografia_Riesgos, etc.) responden 499 'Token Required'. Sin credenciales no hay acceso automatizable.")
    return ResultadoFuente(
        id="S4", nombre="SIGRID ArcGIS REST (CENEPRED)", url_principal=f"{SERVIDOR}?f=json", peticiones=peticiones,
        **campos_http(r_root), n_registros=len(accesibles), veredicto=veredicto, motivo=motivo, detalles=detalles, errores=errores,
    )
