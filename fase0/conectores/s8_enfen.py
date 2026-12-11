"""S8 · ENFEN: estado del sistema de alerta desde el último comunicado oficial (PDF en SENAMHI)."""
from __future__ import annotations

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


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    with crear_cliente() as c:
        rp = pedir(c, PAGINA)
        peticiones.append(rp.resumen())
        if not rp.ok:
            return ResultadoFuente(id="S8", nombre="ENFEN (comunicados oficiales)", url_principal=PAGINA, peticiones=peticiones,
                                   **campos_http(rp), veredicto="MANUAL", motivo=f"La página de SENAMHI no respondió: {rp.error}")
        enlaces = enlaces_comunicados(rp.texto(), rp.url_final or PAGINA)
        detalles["enlaces_comunicados"] = enlaces
        con_fecha = [e for e in enlaces if e["fecha_enlace"]]
        if not con_fecha:
            return ResultadoFuente(id="S8", nombre="ENFEN (comunicados oficiales)", url_principal=PAGINA, peticiones=peticiones,
                                   **campos_http(rp), veredicto="MANUAL", detalles=detalles,
                                   motivo="No se encontraron enlaces a comunicados con fecha en la página.")
        ultimo = max(con_fecha, key=lambda e: e["fecha_enlace"])
        rpdf = pedir(c, ultimo["url"])
        peticiones.append(rpdf.resumen())
    if not rpdf.ok:
        return ResultadoFuente(id="S8", nombre="ENFEN (comunicados oficiales)", url_principal=ultimo["url"], peticiones=peticiones,
                               **campos_http(rpdf), veredicto="MANUAL", detalles=detalles,
                               motivo=f"El PDF del último comunicado no se pudo descargar: {rpdf.error}")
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
    fecha = cab.get("fecha") or ultimo["fecha_enlace"]
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    if estado is None:
        return ResultadoFuente(id="S8", nombre="ENFEN (comunicados oficiales)", url_principal=ultimo["url"], peticiones=peticiones,
                               **campos_http(rpdf), n_registros=1, registro_mas_reciente=fecha,
                               antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc), veredicto="MANUAL", detalles=detalles,
                               errores=errores, motivo="PDF descargado, pero ningún patrón de estado coincidió: revisar a mano.")
    return ResultadoFuente(
        id="S8", nombre="ENFEN (comunicados oficiales)", url_principal=ultimo["url"], peticiones=peticiones, **campos_http(rpdf),
        n_registros=1, registro_mas_reciente=fecha, antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc),
        veredicto="APTA CON FALLBACK",
        motivo=(f"Comunicado N° {cab.get('numero')}-{cab.get('anio')} del {fecha}: estado '{estado['estado']}' "
                f"(frase literal: \"{estado['frase_literal']}\"). Depende de raspar HTML y PDF: fallback carga manual."),
        detalles=detalles, errores=errores,
    )
