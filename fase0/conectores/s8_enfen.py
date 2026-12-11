"""S8 · ENFEN: estado del sistema de alerta desde el último comunicado oficial.

Vía principal: PDF enlazado en la página de El Niño de SENAMHI (publica el comunicado el mismo día).
Respaldo y control cruzado: API pública de WordPress del sitio oficial de ENFEN
(enfen.imarpe.gob.pe/wp-json/wp/v2/posts), que a veces publica la entrada días después del PDF.
"""
from __future__ import annotations

import html as html_lib
import io
import re
from datetime import datetime, timezone
from urllib.parse import urljoin

import pdfplumber
from bs4 import BeautifulSoup

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente
from parsers import detectar_estado_enfen, extraer_cabecera_comunicado, fecha_de_enlace_senamhi

PAGINA = "https://www.senamhi.gob.pe/?p=fenomeno-el-nino"
ENFEN_API = "https://enfen.imarpe.gob.pe/wp-json/wp/v2/posts"
ENFEN_PARAMS = {"per_page": "10", "search": "comunicado oficial", "_fields": "id,date,link,title,content"}
NOMBRE = "ENFEN (comunicados oficiales)"


def _texto_html(fragmento: str) -> str:
    t = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", fragmento or "", flags=re.I)
    t = html_lib.unescape(re.sub(r"<[^>]+>", " ", t))
    return "\n".join(re.sub(r"[ \t\xa0]+", " ", l).strip() for l in t.splitlines() if l.strip())


def es_desafio_cloudflare(status: int | None, headers: dict, cuerpo: str) -> bool:
    """403/503 de Cloudflare con la página 'Just a moment...' (desafío para navegadores)."""
    return (status in (403, 503) and "cloudflare" in (headers.get("server") or "").lower()
            and "just a moment" in cuerpo[:2000].lower())


def comunicados_enfen(posts: list) -> list[dict]:
    """Entradas 'Comunicado oficial' de la API de ENFEN, de la más reciente a la más antigua."""
    salida = []
    for p in posts if isinstance(posts, list) else []:
        titulo = _texto_html((p.get("title") or {}).get("rendered", ""))
        if not re.search(r"comunicado\s+oficial", titulo, re.I):
            continue
        cuerpo = _texto_html((p.get("content") or {}).get("rendered", ""))
        cab = extraer_cabecera_comunicado(titulo)
        estado = detectar_estado_enfen(titulo + "\n" + cuerpo)
        salida.append({"numero": cab.get("numero"), "anio": cab.get("anio"), "fecha": (p.get("date") or "")[:10] or None,
                       "titulo": titulo, "url": p.get("link"), "estado": estado})
    return sorted(salida, key=lambda e: (e["anio"] or 0, e["numero"] or 0, e["fecha"] or ""), reverse=True)


def enlaces_comunicados(html: str, base: str) -> list[dict]:
    """Enlaces PDF cuyo encabezado previo es 'ENFEN - Comunicado Oficial' (o 'Último Comunicado Oficial')."""
    sopa = BeautifulSoup(html, "html.parser")
    salida, vistos = [], set()
    for a in sopa.find_all("a", href=re.compile(r"\.pdf($|\?)", re.I)):
        titulo = a.find_previous(["h1", "h2", "h3", "h4", "h5", "strong", "b"])
        t = titulo.get_text(" ", strip=True) if titulo else ""
        if not re.search(r"comunicado\s+oficial", t, re.I):
            continue
        url = urljoin(base, a["href"])
        texto = a.get_text(" ", strip=True)
        clave = (url, texto)
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append({"url": url, "texto_enlace": texto, "encabezado": t, "fecha_enlace": fecha_de_enlace_senamhi(texto)})
    return salida


def _consultar_enfen(c, peticiones: list, errores: list, detalles: dict) -> list[dict]:
    r = pedir(c, ENFEN_API, params=ENFEN_PARAMS)
    peticiones.append(r.resumen())
    if not r.ok:
        if es_desafio_cloudflare(r.status, r.headers, r.texto() if r.contenido else ""):
            errores.append("API de ENFEN: Cloudflare pidió un desafío de navegador (HTTP "
                           f"{r.status}); no se intenta saltarlo. Respaldo no disponible desde el ETL.")
        else:
            errores.append(f"API de ENFEN: {r.error}")
        return []
    try:
        lista = comunicados_enfen(r.json())
    except (ValueError, AttributeError, TypeError) as e:
        errores.append(f"API de ENFEN: respuesta inesperada ({e})")
        return []
    detalles["enfen_sitio"] = lista[:3]
    return lista


def _respaldo_enfen(lista: list[dict], falla: str, ctx: Contexto, peticiones, detalles, errores) -> ResultadoFuente:
    """Resultado con la API de ENFEN cuando la vía de SENAMHI falla."""
    ult = next((e for e in lista if e["estado"]), None)
    if ult is None:
        return ResultadoFuente(id="S8", nombre=NOMBRE, url_principal=PAGINA, peticiones=peticiones, veredicto="MANUAL",
                               detalles=detalles, errores=errores,
                               motivo=f"{falla} Y la API de ENFEN no dio un comunicado con estado reconocible.")
    fdt = datetime.fromisoformat(ult["fecha"]).replace(tzinfo=timezone.utc) if ult["fecha"] else None
    return ResultadoFuente(
        id="S8", nombre=NOMBRE, url_principal=ult["url"] or ENFEN_API, peticiones=peticiones, n_registros=len(lista),
        registro_mas_reciente=ult["fecha"], antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc),
        veredicto="APTA CON FALLBACK", detalles=detalles, errores=errores,
        motivo=(f"{falla} Respaldo: API de ENFEN, comunicado N° {ult['numero']}-{ult['anio']} del {ult['fecha']}, "
                f"estado '{ult['estado']['estado']}'. Puede ir días detrás del PDF de SENAMHI."))


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    with crear_cliente() as c:
        enfen = _consultar_enfen(c, peticiones, errores, detalles)
        rp = pedir(c, PAGINA)
        peticiones.append(rp.resumen())
        if not rp.ok:
            return _respaldo_enfen(enfen, f"La página de SENAMHI no respondió: {rp.error}.", ctx, peticiones, detalles, errores)
        enlaces = enlaces_comunicados(rp.texto(), rp.url_final or PAGINA)
        detalles["enlaces_comunicados"] = enlaces
        con_fecha = [e for e in enlaces if e["fecha_enlace"]]
        if not con_fecha:
            return _respaldo_enfen(enfen, "SENAMHI no trae enlaces a comunicados con fecha.", ctx, peticiones, detalles, errores)
        ultimo = max(con_fecha, key=lambda e: e["fecha_enlace"])
        rpdf = pedir(c, ultimo["url"])
        peticiones.append(rpdf.resumen())
    if not rpdf.ok:
        return _respaldo_enfen(enfen, f"El PDF del último comunicado no se pudo descargar: {rpdf.error}.",
                               ctx, peticiones, detalles, errores)
    with pdfplumber.open(io.BytesIO(rpdf.contenido)) as pdf:
        paginas = [p.extract_text() or "" for p in pdf.pages]
    texto = "\n".join(paginas)
    if ctx.guardar_fixtures:
        ctx.fixture("enfen_comunicado_pagina1.txt", paginas[0] if paginas else "")
    cab = extraer_cabecera_comunicado(texto)
    estado = detectar_estado_enfen(texto)
    detalles.update(pdf_url=ultimo["url"], pdf_paginas=len(paginas), cabecera=cab, estado=estado,
                    fecha_segun_enlace=ultimo["fecha_enlace"])
    if cab.get("fecha") and cab["fecha"] != ultimo["fecha_enlace"]:
        errores.append(f"La fecha del PDF ({cab['fecha']}) no coincide con la del enlace ({ultimo['fecha_enlace']}).")
    if enfen and cab.get("numero") and enfen[0]["numero"] and (enfen[0]["anio"], enfen[0]["numero"]) > (cab.get("anio"), cab["numero"]):
        errores.append(f"ENFEN ya publicó el N° {enfen[0]['numero']}-{enfen[0]['anio']} y SENAMHI sigue en el "
                       f"N° {cab['numero']}-{cab.get('anio')}.")
    fecha = cab.get("fecha") or ultimo["fecha_enlace"]
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    if estado is None:
        return ResultadoFuente(id="S8", nombre=NOMBRE, url_principal=ultimo["url"], peticiones=peticiones,
                               **campos_http(rpdf), n_registros=1, registro_mas_reciente=fecha,
                               antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc), veredicto="MANUAL", detalles=detalles,
                               errores=errores, motivo="PDF descargado, pero ningún patrón de estado coincidió: revisar a mano.")
    return ResultadoFuente(
        id="S8", nombre=NOMBRE, url_principal=ultimo["url"], peticiones=peticiones, **campos_http(rpdf),
        n_registros=1, registro_mas_reciente=fecha, antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc),
        veredicto="APTA CON FALLBACK",
        motivo=(f"Comunicado N° {cab.get('numero')}-{cab.get('anio')} del {fecha}: estado '{estado['estado']}' "
                f"(frase literal: \"{estado['frase_literal']}\"). Depende de raspar HTML y PDF: respaldo API de ENFEN "
                "y carga manual."),
        detalles=detalles, errores=errores,
    )
