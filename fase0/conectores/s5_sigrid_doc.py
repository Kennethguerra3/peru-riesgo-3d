"""S5 · SIGRID documento 21520 (mapa de microzonificación sísmica de Lima y Callao 2025).

Es una capa estática, no un feed: solo se verifica que se pueda descargar.
"""
from __future__ import annotations

import io
from urllib.parse import unquote, urlsplit

import pdfplumber

from conectores.base import Contexto, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente

URL = "https://sigrid.cenepred.gob.pe/sigridv3/documento/21520/descargar"
MAX_BYTES = 60_000_000


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, detalles = [], {}
    with crear_cliente() as c:
        rh = pedir(c, URL, metodo="HEAD")
        peticiones.append(rh.resumen())
        r = pedir(c, URL, max_bytes_memoria=MAX_BYTES)
        peticiones.append(r.resumen())
    if not r.ok:
        return ResultadoFuente(id="S5", nombre="SIGRID documento 21520", url_principal=URL, peticiones=peticiones,
                               **campos_http(r), veredicto="DESCARTADA", motivo=f"La descarga falló: {r.error}")
    nombre_redireccion = unquote(urlsplit(r.url_final or "").path.rsplit("/", 1)[-1])
    detalles.update({
        "content_disposition": r.headers.get("content-disposition"),
        "nombre_archivo_segun_url_final": nombre_redireccion,
        "url_final": r.url_final,
        "last_modified": r.headers.get("last-modified"),
        "content_length_header": r.content_length_header,
        "head_status": rh.status,
    })
    es_pdf = (r.contenido or b"")[:5] == b"%PDF-"
    detalles["firma_pdf"] = es_pdf
    if es_pdf:
        try:
            with pdfplumber.open(io.BytesIO(r.contenido)) as pdf:
                detalles["paginas_pdf"] = len(pdf.pages)
                p0 = pdf.pages[0]
                detalles["tamano_pagina_pt"] = [round(p0.width), round(p0.height)]
                detalles["n_imagenes_pagina1"] = len(p0.images)
                detalles["texto_pagina1_inicio"] = (p0.extract_text() or "")[:400]
        except Exception as e:  # noqa: BLE001 - se reporta cualquier fallo del lector PDF
            detalles["error_pdf"] = f"{type(e).__name__}: {e}"
    return ResultadoFuente(
        id="S5", nombre="SIGRID documento 21520 (microzonificación sísmica Lima-Callao 2025)", url_principal=URL,
        peticiones=peticiones, **campos_http(r), n_registros=1, detalles=detalles,
        registro_mas_reciente=None,
        veredicto="MANUAL" if es_pdf else "DESCARTADA",
        motivo=("Descarga directa OK (PDF). Es un mapa estático en PDF, sin geometrías consultables: "
                "requiere georreferenciar/digitalizar a mano para usarlo como capa; no es un feed.")
        if es_pdf else "La respuesta no es un PDF.",
    )
