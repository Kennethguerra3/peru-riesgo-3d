"""S4b · CENEPRED/SIGRID: relación de distritos en peligro y/o riesgo (FONDES), PDF público de la biblioteca.

Reemplaza a S4 (ArcGIS REST con token). El nombre del ZIP cambia con cada actualización
(p. ej. FONDES_relacion_distritos_nov26.zip), así que se busca el enlace en la biblioteca.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from datetime import datetime, timezone

import pdfplumber

from conectores.base import Contexto, antiguedad_dias, campos_http, nombre_archivo_seguro
from http_util import crear_cliente, pedir
from models import ResultadoFuente

BIBLIOTECA = "https://sigrid.cenepred.gob.pe/sigridv3/documento/biblioteca"
PATRON_ZIP = re.compile(r"https://sigrid\.cenepred\.gob\.pe/sigridv3/storage/fondes/[A-Za-z0-9_.-]+\.zip")
MAX_ZIP_BYTES = 20_000_000
NIVELES = {"Muy Alto", "Alto", "Medio", "Bajo", "Muy Bajo"}
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
MIN_DISTRITOS = 1800  # Perú tiene 1891 distritos (ubigeo INEI); por debajo de esto algo se perdió al leer.
N_DEPARTAMENTOS = 25  # 24 departamentos + Callao


def enlaces_fondes(html: str) -> list[str]:
    return sorted(set(PATRON_ZIP.findall(html)))


def fecha_actualizacion(texto: str) -> str | None:
    """'Actualizado al 05 de noviembre del 2026' -> '2026-11-05'."""
    m = re.search(r"Actualizado al (\d{1,2}) de (\w+) del? (\d{4})", texto, re.I)
    if not m or m.group(2).lower() not in MESES:
        return None
    return f"{int(m.group(3)):04d}-{MESES[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"


def normalizar_fila(fila: list[str | None]) -> dict | None:
    """Convierte una fila de la tabla del PDF en un registro, o None si no es una fila de datos.

    Caso real: cuando el nombre del distrito no cabe en su celda, pdfplumber mezcla el final del
    nombre con el ubigeo letra por letra ('DORRE' + 'GAR0A5Y0116'). Si al separar quedan exactamente
    6 dígitos, el ubigeo son esos dígitos y las letras completan el nombre; la fila se marca reparada.
    """
    if not fila or len(fila) < 7 or not fila[0] or not re.fullmatch(r"\d+", fila[0].strip()):
        return None
    celdas = [(c or "").replace("\n", " ").strip() for c in fila[:7]]
    num, dep, prov, dist, ubigeo, nivel, sustento = celdas
    reparada = False
    if not re.fullmatch(r"\d{6}", ubigeo):
        digitos = re.sub(r"\D", "", ubigeo)
        letras = re.sub(r"[^A-Za-zÑñÁÉÍÓÚáéíóú]", "", ubigeo)
        if len(digitos) != 6:
            return {"n": int(num), "departamento": dep, "provincia": prov, "distrito": dist, "ubigeo": None,
                    "ubigeo_original": ubigeo, "nivel": nivel, "documento_sustento": sustento, "reparada": False}
        ubigeo, dist, reparada = digitos, dist + letras, True
    return {"n": int(num), "departamento": dep, "provincia": prov, "distrito": dist, "ubigeo": ubigeo,
            "nivel": nivel, "documento_sustento": sustento, "reparada": reparada}


def tipo_sustento(texto: str) -> str:
    if re.search(r"CENEPRED", texto, re.I):
        return "Oficio CENEPRED"
    if re.search(r"\bANA\b", texto):
        return "Oficio ANA"
    if re.search(r"evaluaci[oó]n de riesgo", texto, re.I):
        return "Estudio de evaluación de riesgo"
    return "Otro o vacío"


def analizar_registros(registros: list[dict]) -> dict:
    ubigeos = [r["ubigeo"] for r in registros if r["ubigeo"]]
    repetidos = sorted(u for u, n in Counter(ubigeos).items() if n > 1)
    return {
        "n_filas": len(registros),
        "n_ubigeos_validos": len(ubigeos),
        "n_ubigeos_unicos": len(set(ubigeos)),
        "ubigeos_repetidos": repetidos,
        "sin_ubigeo": [r for r in registros if not r["ubigeo"]],
        "reparadas": [r for r in registros if r["reparada"]],
        "departamentos": sorted({r["departamento"] for r in registros}),
        "niveles": dict(Counter(r["nivel"] for r in registros).most_common()),
        "niveles_desconocidos": sorted({r["nivel"] for r in registros} - NIVELES),
        "sustento": dict(Counter(tipo_sustento(r["documento_sustento"]) for r in registros).most_common()),
        "numeracion_continua": [r["n"] for r in registros] == list(range(1, len(registros) + 1)),
    }


def leer_pdf(datos_pdf: bytes) -> tuple[str, list[list[list[str | None]]]]:
    """Texto de la primera página y tablas crudas por página."""
    with pdfplumber.open(io.BytesIO(datos_pdf)) as pdf:
        texto1 = pdf.pages[0].extract_text() or ""
        tablas = [[fila for tb in p.extract_tables() for fila in tb] for p in pdf.pages]
    return texto1, tablas


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    nombre = "CENEPRED/SIGRID · Distritos en peligro y/o riesgo (FONDES, PDF)"
    with crear_cliente() as c:
        rb = pedir(c, BIBLIOTECA)
        peticiones.append(rb.resumen())
        if not rb.ok:
            return ResultadoFuente(id="S4b", nombre=nombre, url_principal=BIBLIOTECA, peticiones=peticiones,
                                   **campos_http(rb), veredicto="MANUAL",
                                   motivo=f"La biblioteca de SIGRID no respondió: {rb.error}. Fallback: descarga manual del PDF.")
        enlaces = enlaces_fondes(rb.texto())
        detalles["enlaces_fondes"] = enlaces
        if not enlaces:
            return ResultadoFuente(id="S4b", nombre=nombre, url_principal=BIBLIOTECA, peticiones=peticiones,
                                   **campos_http(rb), veredicto="MANUAL", detalles=detalles,
                                   motivo="No hay enlace storage/fondes/*.zip en la biblioteca: revisar a mano.")
        if len(enlaces) > 1:
            errores.append(f"Hay {len(enlaces)} enlaces FONDES; se usa el último en orden alfabético: revisar cuál es el vigente.")
        url = enlaces[-1]
        destino = ctx.dir_descargas / "s4b" / nombre_archivo_seguro(url)
        rh = pedir(c, url, metodo="HEAD")
        peticiones.append(rh.resumen())
        if rh.content_length_header is None or rh.content_length_header > MAX_ZIP_BYTES:
            return ResultadoFuente(id="S4b", nombre=nombre, url_principal=url, peticiones=peticiones, **campos_http(rh),
                                   veredicto="MANUAL", detalles=detalles,
                                   motivo=f"ZIP sin Content-Length o mayor de {MAX_ZIP_BYTES} B: no se descarga automáticamente.")
        rz = pedir(c, url, destino=destino)
        peticiones.append(rz.resumen())
    if not rz.ok:
        return ResultadoFuente(id="S4b", nombre=nombre, url_principal=url, peticiones=peticiones, **campos_http(rz),
                               veredicto="MANUAL", detalles=detalles, motivo=f"No se pudo descargar el ZIP: {rz.error}")
    with zipfile.ZipFile(destino) as z:
        pdfs = [n for n in z.namelist() if n.lower().endswith(".pdf")]
        detalles["archivos_zip"] = z.namelist()
        if len(pdfs) != 1:
            return ResultadoFuente(id="S4b", nombre=nombre, url_principal=url, peticiones=peticiones, **campos_http(rz),
                                   veredicto="MANUAL", detalles=detalles,
                                   motivo=f"Se esperaba 1 PDF en el ZIP y hay {len(pdfs)}.")
        datos_pdf = z.read(pdfs[0])
    texto1, tablas = leer_pdf(datos_pdf)
    registros = [r for filas in tablas for f in filas if (r := normalizar_fila(f))]
    an = analizar_registros(registros)
    if ctx.guardar_fixtures:
        paginas = sorted({0, len(tablas) - 1} | {i for i, filas in enumerate(tablas)
                                                 for f in filas if (r := normalizar_fila(f)) and (r["reparada"] or not r["ubigeo"])})
        ctx.fixture("fondes_tablas_fragmento.json", {"texto_pagina1": texto1,
                                                     "paginas": {str(i + 1): tablas[i] for i in paginas}})
    fecha = fecha_actualizacion(texto1)
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    detalles.update(pdf=pdfs[0], pdf_paginas=len(tablas), fecha_actualizacion=fecha,
                    titulo=texto1.splitlines()[0] if texto1 else None,
                    **{k: v for k, v in an.items() if k not in ("sin_ubigeo", "reparadas")},
                    filas_reparadas=an["reparadas"], filas_sin_ubigeo=an["sin_ubigeo"])
    problemas = []
    if an["n_ubigeos_unicos"] < MIN_DISTRITOS:
        problemas.append(f"solo {an['n_ubigeos_unicos']} ubigeos únicos (mínimo {MIN_DISTRITOS})")
    if len(an["departamentos"]) != N_DEPARTAMENTOS:
        problemas.append(f"{len(an['departamentos'])} departamentos (se esperaban {N_DEPARTAMENTOS})")
    if an["ubigeos_repetidos"]:
        problemas.append(f"ubigeos repetidos: {an['ubigeos_repetidos'][:10]}")
    if an["sin_ubigeo"]:
        problemas.append(f"{len(an['sin_ubigeo'])} filas sin ubigeo recuperable")
    if an["niveles_desconocidos"]:
        problemas.append(f"niveles no reconocidos: {an['niveles_desconocidos']}")
    if not fecha:
        problemas.append("no se encontró la fecha 'Actualizado al …' en la primera página")
    comun = dict(id="S4b", nombre=nombre, url_principal=url, peticiones=peticiones, **campos_http(rz),
                 n_registros=an["n_filas"], registro_mas_reciente=fecha,
                 antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc), detalles=detalles, errores=errores)
    if problemas:
        return ResultadoFuente(**comun, veredicto="MANUAL", motivo="PDF leído con problemas: " + "; ".join(problemas) + ".")
    return ResultadoFuente(
        **comun, veredicto="APTA CON FALLBACK",
        motivo=(f"{an['n_ubigeos_unicos']} distritos con nivel de peligro y/o riesgo, {len(an['departamentos'])} departamentos, "
                f"actualizado al {fecha} ({len(an['reparadas'])} filas reparadas). Depende de leer un PDF cuyo nombre cambia: "
                "fallback carga manual. Mezcla peligro y riesgo en una sola columna."),
    )
