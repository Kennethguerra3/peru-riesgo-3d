"""S4b · CENEPRED/SIGRID: distritos en peligro y/o riesgo (FONDES) -> `fact_escenarios_riesgo`.

La biblioteca de SIGRID publica un ZIP con un PDF cuyo nombre cambia en cada actualización; se busca el
enlace en la página, se descarga el ZIP (público, sin token) y se lee la tabla del PDF con las funciones de
la Fase 0. La clave de la tabla es `(ubigeo, documento_sustento)` y cada fila lleva la `fecha_corte` del PDF
('Actualizado al ...'). Al escribir un corte nuevo se borran las filas de cortes anteriores.

Si la biblioteca no trae enlace, el ZIP no trae un solo PDF, el PDF no se puede leer o no trae filas ni fecha,
el lote queda sin filas y no se toca nada: los datos anteriores siguen intactos. Las filas sin ubigeo
recuperable no se escriben y se cuentan en el aviso.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import datetime, timezone

from etl.common.contexto import Contexto
from etl.common.logs import limpiar_texto
from etl.common.lote import Lote
from etl.fase0_puente import (
    BIBLIOTECA_FONDES, MAX_ZIP_FONDES, enlaces_fondes, fecha_actualizacion, leer_pdf, normalizar_fila,
    tipo_sustento,
)

BIBLIOTECA = BIBLIOTECA_FONDES
TABLA = "fact_escenarios_riesgo"
CLAVE = ["ubigeo", "documento_sustento"]


def _vacio(aviso: str) -> list[Lote]:
    return [Lote("S4b", TABLA, CLAVE, [], columnas_sin_comparar=(), aviso=aviso)]


def _codigo(r: dict) -> str:
    """El PDF no trae código de intervención: el código es el SHA-1 de los campos normalizados."""
    texto = "|".join(str(r[c]) for c in ("ubigeo", "departamento", "provincia", "distrito", "nivel", "documento_sustento"))
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()


def _borrar_cortes_anteriores(d1, fecha_corte: str) -> None:
    d1.consultar(f"DELETE FROM {TABLA} WHERE fecha_corte IS NULL OR fecha_corte <> ?", [fecha_corte])


def extraer(ctx: Contexto) -> list[Lote]:
    """Filas del PDF vigente de FONDES. Un error HTTP de la biblioteca o del ZIP sube como excepción."""
    pagina = ctx.cliente.get(BIBLIOTECA)
    pagina.raise_for_status()
    enlaces = enlaces_fondes(pagina.text)
    if not enlaces:
        return _vacio("La biblioteca de SIGRID no trae un enlace a FONDES; no se escribió nada")
    # Con varios enlaces se toma el último en orden alfabético (el nombre lleva el mes y el año).
    respuesta = ctx.cliente.get(enlaces[-1])
    respuesta.raise_for_status()
    if len(respuesta.content) > MAX_ZIP_FONDES:
        return _vacio("El ZIP de FONDES supera el tamaño máximo permitido; no se escribió nada")
    try:
        with zipfile.ZipFile(io.BytesIO(respuesta.content)) as z:
            pdfs = [n for n in z.namelist() if n.lower().endswith(".pdf")]
            if len(pdfs) != 1:
                return _vacio(f"Se esperaba 1 PDF en el ZIP de FONDES y hay {len(pdfs)}; no se escribió nada")
            datos_pdf = z.read(pdfs[0])
    except zipfile.BadZipFile:
        return _vacio("El archivo de FONDES no es un ZIP válido; no se escribió nada")
    try:
        texto1, tablas = leer_pdf(datos_pdf)
    except Exception as exc:  # pdfplumber lanza varias clases según el daño del PDF
        return _vacio(limpiar_texto(f"No se pudo leer el PDF de FONDES ({type(exc).__name__}); no se escribió nada"))

    fecha = fecha_actualizacion(texto1)
    registros = [r for filas in tablas for f in filas if (r := normalizar_fila(f))]
    if not registros or not fecha:
        return _vacio("El PDF de FONDES no trae filas o la fecha 'Actualizado al ...'; no se escribió nada")

    sin_ubigeo = [r for r in registros if not r["ubigeo"]]
    filas: dict[tuple[str, str], dict] = {}
    for r in registros:
        if not r["ubigeo"]:
            continue
        filas[(r["ubigeo"], r["documento_sustento"])] = {
            "ubigeo": r["ubigeo"], "documento_sustento": r["documento_sustento"], "codigo": _codigo(r),
            "tipo_sustento": tipo_sustento(r["documento_sustento"]), "n": r["n"], "departamento": r["departamento"],
            "provincia": r["provincia"], "distrito": r["distrito"], "nivel": r["nivel"],
            "reparada": int(r["reparada"]), "fecha_corte": fecha,
        }
    if not filas:
        return _vacio("El PDF de FONDES no trae ninguna fila con ubigeo; no se escribió nada")
    avisos = []
    if sin_ubigeo:
        avisos.append(f"{len(sin_ubigeo)} {'fila' if len(sin_ubigeo) == 1 else 'filas'} sin ubigeo recuperable en FONDES; no se escribieron")
    repetidas = len(registros) - len(sin_ubigeo) - len(filas)
    if repetidas:
        avisos.append(f"{repetidas} {'fila repetida' if repetidas == 1 else 'filas repetidas'} (mismo ubigeo y documento) en FONDES; se conservó la última")
    return [Lote("S4b", TABLA, CLAVE, list(filas.values()),
                 fecha_dato_utc=datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc),
                 columnas_sin_comparar=(), aviso="; ".join(avisos) or None,
                 al_escribir=lambda d1: _borrar_cortes_anteriores(d1, fecha))]
