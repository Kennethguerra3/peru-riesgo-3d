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
import zlib
from datetime import datetime, timezone

from etl.common.contexto import Contexto
from etl.common.descarga import MB, ErrorDescarga, descargar
from etl.common.logs import limpiar_texto
from etl.common.lote import Lote
from etl.fase0_puente import (
    BIBLIOTECA_FONDES, MAX_ZIP_FONDES, MIN_DISTRITOS_FONDES, enlaces_fondes, fecha_actualizacion, leer_pdf,
    normalizar_fila, tipo_sustento,
)

BIBLIOTECA = BIBLIOTECA_FONDES
MIN_DISTRITOS = MIN_DISTRITOS_FONDES  # criterio de la Fase 0: por debajo, algo se perdió al leer el PDF
TABLA = "fact_escenarios_riesgo"
CLAVE = ["ubigeo", "documento_sustento"]
MAX_PAGINA_BYTES = 5 * MB
MAX_PDF_BYTES = 100 * MB  # tope del PDF ya descomprimido (el ZIP descargado tiene el tope MAX_ZIP_FONDES)


def _vacio(aviso: str) -> list[Lote]:
    return [Lote("S4b", TABLA, CLAVE, [], columnas_sin_comparar=(), aviso=aviso)]


def _codigo(r: dict) -> str:
    """El PDF no trae código de intervención: el código es el SHA-1 de los campos normalizados."""
    texto = "|".join(str(r[c]) for c in ("ubigeo", "departamento", "provincia", "distrito", "nivel", "documento_sustento"))
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()


def _borrar_cortes_anteriores(d1, fecha_corte: str) -> None:
    d1.consultar(f"DELETE FROM {TABLA} WHERE fecha_corte IS NULL OR fecha_corte <> ?", [fecha_corte])


def _leer_enlace(ctx: Contexto, url: str) -> tuple[str | None, list[dict], str | None]:
    """Descarga un ZIP de FONDES y lo lee: (fecha del corte, registros, motivo si no se pudo leer).

    Un error HTTP sube como excepción; el resto de los problemas (también un ZIP o un PDF demasiado grande)
    se devuelven como motivo.
    """
    try:
        respuesta = descargar(ctx.cliente, url, max_bytes=MAX_ZIP_FONDES)
    except ErrorDescarga as exc:
        if exc.excede_tamano:
            return None, [], "el ZIP supera el tamaño máximo permitido"
        raise
    try:
        with zipfile.ZipFile(io.BytesIO(respuesta.contenido)) as z:
            pdfs = [i for i in z.infolist() if i.filename.lower().endswith(".pdf")]
            if len(pdfs) != 1:
                return None, [], f"se esperaba 1 PDF en el ZIP y hay {len(pdfs)}"
            if pdfs[0].file_size > MAX_PDF_BYTES:
                return None, [], "el PDF del ZIP supera el tamaño máximo permitido al descomprimirse"
            with z.open(pdfs[0]) as f:  # la lectura se acota aunque el ZIP declare un tamaño menor al real
                datos_pdf = f.read(MAX_PDF_BYTES + 1)
            if len(datos_pdf) > MAX_PDF_BYTES:
                return None, [], "el PDF del ZIP supera el tamaño máximo permitido al descomprimirse"
    except (zipfile.BadZipFile, zlib.error):
        return None, [], "no es un ZIP válido"
    try:
        texto1, tablas = leer_pdf(datos_pdf)
    except Exception as exc:  # pdfplumber lanza varias clases según el daño del PDF
        return None, [], f"no se pudo leer el PDF ({type(exc).__name__})"
    fecha = fecha_actualizacion(texto1)
    registros = [r for filas in tablas for f in filas if (r := normalizar_fila(f))]
    if not registros or not fecha:
        return None, [], "el PDF no trae filas o la fecha 'Actualizado al ...'"
    return fecha, registros, None


def extraer(ctx: Contexto) -> list[Lote]:
    """Filas del PDF más reciente de FONDES. Un error HTTP de la biblioteca o de un ZIP sube como excepción."""
    pagina = descargar(ctx.cliente, BIBLIOTECA, max_bytes=MAX_PAGINA_BYTES)
    enlaces = enlaces_fondes(pagina.texto())
    if not enlaces:
        return _vacio("La biblioteca de SIGRID no trae un enlace a FONDES; no se escribió nada")
    # El orden alfabético de los enlaces no es el de las fechas (nov26 queda antes que oct26):
    # se leen todos y se elige el de `fecha_actualizacion` mayor.
    leidos, problemas = [], []
    for url in enlaces:
        fecha, registros, motivo = _leer_enlace(ctx, url)
        if motivo:
            problemas.append(motivo)
        else:
            leidos.append((fecha, registros))
    if not leidos:
        return _vacio(limpiar_texto(f"FONDES: {'; '.join(problemas)}; no se escribió nada"))
    fecha, registros = max(leidos, key=lambda x: x[0])
    if any(f == fecha and r != registros for f, r in leidos):
        return _vacio("Dos enlaces de FONDES tienen la misma fecha y contenido distinto; no se escribió nada")
    distritos = len({r["ubigeo"] for r in registros if r["ubigeo"]})
    if distritos < MIN_DISTRITOS:
        return _vacio(f"El PDF de FONDES trae {distritos} distritos y el mínimo es {MIN_DISTRITOS}; no se escribió nada")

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
