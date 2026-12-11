"""S2 · IGP CENSIS (ultimosismo.igp.gob.pe).

La web es una SPA (Nuxt). El conector:
1. descarga el HTML, lee la configuración pública (PATH_BACKEND) y el bundle de entrada;
2. recorre los bundles JS importados y extrae las rutas de API que construye el código;
3. prueba las rutas candidatas y valida con pydantic las que devuelven JSON con sismos.
No usa claves de API (la configuración pública incluye una clave de AppSync que NO se usa).
"""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urljoin

from pydantic import ValidationError

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import IgpEstadisticaAnual, IgpSismoReportado, IgpUltimoSismo, ResultadoFuente
from parsers import (
    PATRON_CONFIG_NUXT,
    ZONA_LIMA,
    comparar_esquema,
    extraer_rutas_backend,
    extraer_strings_interes,
    fecha_hora_utc_igp,
    tipos_union,
)

SITIO = "https://ultimosismo.igp.gob.pe/"
PAGINA = "https://ultimosismo.igp.gob.pe/ultimo-sismo/sismos-reportados"
MAX_BUNDLES = 150

CAMPOS_REPORTADO = list(IgpSismoReportado.model_fields.keys())
CAMPOS_ULTIMO = list(IgpUltimoSismo.model_fields.keys())


def _rastrear_bundles(c, html: str) -> tuple[dict[str, str], list]:
    entrada = re.findall(r'src="(/_nuxt/[A-Za-z0-9_.\-]+\.js)"', html)
    cola, vistos, textos, peticiones = list(entrada), set(), {}, []
    while cola and len(vistos) < MAX_BUNDLES:
        ruta = cola.pop(0)
        if ruta in vistos:
            continue
        vistos.add(ruta)
        r = pedir(c, urljoin(SITIO, ruta))
        peticiones.append(r.resumen())
        if not r.ok:
            continue
        js = r.texto()
        textos[ruta] = js
        for imp in re.findall(r'\./([A-Za-z0-9_.\-]+\.js)', js):
            cola.append("/_nuxt/" + imp)
    return textos, peticiones


def validar(ctx: Contexto) -> ResultadoFuente:
    errores: list[str] = []
    detalles: dict = {}
    peticiones: list[dict] = []
    anio = ctx.ahora_utc.astimezone(ZONA_LIMA).year
    with crear_cliente() as c:
        r_home = pedir(c, SITIO)
        r_pag = pedir(c, PAGINA)
        peticiones += [r_home.resumen(), r_pag.resumen()]
        if not r_home.ok:
            return ResultadoFuente(id="S2", nombre="IGP CENSIS (ultimosismo)", url_principal=SITIO, peticiones=peticiones,
                                   **campos_http(r_home), veredicto="DESCARTADA", motivo=f"La portada no respondió: {r_home.error}")
        html = r_home.texto()
        m = PATRON_CONFIG_NUXT.search(html)
        path_backend = m.group(1) if m else None
        detalles["html_es_spa"] = 'id="__nuxt"' in html
        detalles["path_backend_config_publica"] = path_backend
        detalles["config_publica_incluye_graphql_appsync"] = "graphQLApiKey" in html
        detalles["nota_appsync"] = ("La configuración pública trae una URL de AppSync y una clave de API; "
                                    "no se usa porque la Fase 0 prohíbe credenciales.")

        textos, pets = _rastrear_bundles(c, html)
        peticiones += pets
        rutas: set[str] = set()
        interes: set[str] = set()
        for js in textos.values():
            rutas.update(extraer_rutas_backend(js))
            interes.update(extraer_strings_interes(js))
        detalles["bundles_revisados"] = len(textos)
        detalles["rutas_api_en_bundles"] = sorted(rutas)
        detalles["strings_interes_total"] = len(interes)
        detalles["strings_interes_muestra"] = sorted(s for s in interes if re.search(r"sismo|api/|\.json", s, re.I))[:40]

        if not path_backend:
            return ResultadoFuente(id="S2", nombre="IGP CENSIS (ultimosismo)", url_principal=SITIO, peticiones=peticiones,
                                   **campos_http(r_home), veredicto="MANUAL", detalles=detalles,
                                   motivo="No se encontró PATH_BACKEND en la configuración pública; usar pestaña Network.")
        base_api = urljoin(SITIO, path_backend.rstrip("/") + "/")
        detalles["base_api"] = base_api

        candidatas: dict[str, dict] = {}
        ultimo = None
        r_lista, datos_lista = None, None
        # 1) Rutas sin parámetros primero (la del último sismo da un id para probar la de detalle).
        for ruta in sorted(rutas, key=lambda x: ("${" in x, x)):
            if "descargar-datos" in ruta:
                candidatas[ruta] = {"probada": False, "motivo": "Requiere parámetros (tipoCatalogo, fechas, etc.) cuyo dominio de valores no se pudo determinar; según el bundle devuelve XLSX, no JSON."}
                continue
            url_ruta = ruta
            if "${" in ruta:
                if "ajaxb" in ruta:
                    url_ruta = re.sub(r"\$\{[^}]+\}", str(anio), ruta)
                elif "/sismo/" in ruta and ultimo is not None:
                    url_ruta = re.sub(r"\$\{[^}]+\}", str(ultimo.id), ruta)
                else:
                    candidatas[ruta] = {"probada": False, "motivo": "Parámetro de ruta sin valor conocido"}
                    continue
            url = urljoin(base_api, url_ruta.lstrip("/"))
            r = pedir(c, url, max_bytes_memoria=20_000_000)
            peticiones.append(r.resumen())
            info = {"probada": True, "url": url, "status": r.status, "content_type": r.content_type,
                    "tamano_bytes": r.tamano_bytes, "latencia_ms": r.latencia_ms, "error": r.error}
            if r.ok and "json" in (r.content_type or ""):
                try:
                    data = r.json()
                    info["json_tipo"] = type(data).__name__
                    if isinstance(data, list):
                        info["n_elementos"] = len(data)
                    elif isinstance(data, dict):
                        info["claves"] = list(data.keys())
                    if ruta.rstrip("/") == "/ultimo-sismo":
                        ultimo = IgpUltimoSismo.model_validate(data)
                        info["modelo"] = "IgpUltimoSismo OK"
                        ctx.fixture("igp_ultimo_sismo.json", data)
                    elif "ajaxb" in ruta:
                        info["modelo"] = "lista IgpSismoReportado"
                        r_lista, datos_lista = r, data
                        ctx.fixture("igp_ajaxb_fragmento.json", {"_nota_fixture": "Fragmento real: 3 primeros y 2 últimos elementos.",
                                                                  "url": url, "datos": data[:3] + data[-2:]})
                    elif ruta.endswith("inicio"):
                        IgpEstadisticaAnual.model_validate(data)
                        info["modelo"] = "IgpEstadisticaAnual OK"
                        ctx.fixture("igp_inicio.json", data)
                except (ValueError, ValidationError) as e:
                    info["error_modelo"] = str(e)[:500]
            candidatas[ruta] = info
        detalles["candidatas"] = candidatas

    # Evaluación del listado anual (fuente principal de S2)
    ruta_lista = next((k for k, v in candidatas.items() if "ajaxb" in k and v.get("probada")), None)
    if ruta_lista is None or r_lista is None or not isinstance(datos_lista, list):
        motivo = "Ninguna ruta candidata devolvió JSON con lista de sismos."
        return ResultadoFuente(id="S2", nombre="IGP CENSIS (ultimosismo)", url_principal=PAGINA, peticiones=peticiones,
                               **campos_http(r_pag), veredicto="MANUAL", motivo=motivo, detalles=detalles, errores=errores)

    url_lista = candidatas[ruta_lista]["url"]
    r, data = r_lista, datos_lista
    validos, invalidos = [], []
    for i, item in enumerate(data):
        try:
            validos.append(IgpSismoReportado.model_validate(item))
        except ValidationError as e:
            invalidos.append({"indice": i, "codigo": item.get("codigo"), "error": str(e)[:300]})
    esquema = comparar_esquema(CAMPOS_REPORTADO, data[0] if data else {})
    esquema.tipos = tipos_union(data)
    esquema.errores_validacion = [x["error"] for x in invalidos[:10]]
    fechas = [fecha_hora_utc_igp(s) for s in validos]
    reciente = max(fechas) if fechas else None
    detalles["n_invalidos"] = len(invalidos)
    if validos:
        s = max(validos, key=fecha_hora_utc_igp)
        detalles["mas_reciente"] = {"codigo": s.codigo, "fecha_utc": fecha_hora_utc_igp(s).isoformat(),
                                    "fecha_lima": fecha_hora_utc_igp(s).astimezone(ZONA_LIMA).isoformat(),
                                    "magnitud": s.magnitud, "referencia": s.referencia, "profundidad_km": s.profundidad}
        detalles["magnitud_min"] = min(v.magnitud for v in validos)
        detalles["magnitud_max"] = max(v.magnitud for v in validos)
    if ultimo is not None:
        detalles["ultimo_sismo_endpoint"] = {"codigo": ultimo.codigo, "fecha_hora": ultimo.fecha_hora.isoformat(),
                                             "magnitud": ultimo.magnitud, "referencia": ultimo.referencia}
        # Comprobación de zona horaria: mismo sismo en ambos endpoints
        par = next((v for v in validos if v.codigo == ultimo.codigo), None)
        if par is not None:
            dif_h = (ultimo.fecha_hora - fecha_hora_utc_igp(par)).total_seconds() / 3600
            detalles["comprobacion_zona_horaria"] = {
                "codigo": par.codigo,
                "ultimo_sismo.fecha_hora": ultimo.fecha_hora.isoformat(),
                "ajaxb.fecha_utc+hora_utc": fecha_hora_utc_igp(par).isoformat(),
                "ajaxb.fecha_local+hora_local": datetime.combine(par.fecha_local.date(), par.hora_local.time()).isoformat(),
                "diferencia_horas": dif_h,
                "conclusion": ("fecha_hora de /ultimo-sismo es hora LOCAL de Lima aunque lleve sufijo 'Z'"
                               if abs(dif_h + 5) < 0.01 else "sin desfase" if abs(dif_h) < 0.01 else "desfase no esperado"),
            }
    ok = len(validos) > 0 and len(invalidos) == 0
    return ResultadoFuente(
        id="S2", nombre="IGP CENSIS (ultimosismo)", url_principal=url_lista, peticiones=peticiones,
        **campos_http(r), n_registros=len(data), esquema=esquema,
        registro_mas_reciente=reciente.isoformat() if reciente else None,
        antiguedad_dias=antiguedad_dias(reciente, ctx.ahora_utc),
        veredicto="APTA CON FALLBACK" if ok else "MANUAL",
        motivo=(f"La ruta {ruta_lista} (descubierta en los bundles JS) devolvió JSON con {len(data)} sismos del año, "
                f"{len(validos)} válidos contra el modelo. Es una API interna no documentada de la SPA: puede cambiar sin aviso; "
                "fallback: S1 USGS.") if ok else f"{len(invalidos)} registros no cumplen el modelo.",
        detalles=detalles, errores=errores,
    )
