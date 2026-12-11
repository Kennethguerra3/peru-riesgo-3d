"""S15 · Dengue (CDC MINSA): sala situacional diaria y datos abiertos históricos.

La sala diaria (https://app7.dge.gob.pe/maps2/sala_diaria_dengue.html) es un flexdashboard
de R con los datos dentro del HTML: los botones de descarga llevan cada Excel en base64
(fetch('data:...;base64,...') seguido de a.download = '<archivo>.xlsx'). No hay API.
La fecha de corte solo está en el texto ("Acumulado al 10-12-2026  Hora de corte: 08:00").

El histórico (2000 a 2025, un caso por fila, con ubigeo y semana) está en datos abiertos
con licencia ODC-BY. Aquí solo se comprueba con HEAD y con la API CKAN: pesa más de 100 MB.
"""
from __future__ import annotations

import base64
import binascii
import html as html_lib
import io
import re
import unicodedata
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente

SALA = "https://app7.dge.gob.pe/maps2/sala_diaria_dengue.html"
DATASET_API = "https://www.datosabiertos.gob.pe/api/3/action/package_show"
DATASET_ID = "2c3b2955-6252-4b9d-abd3-caeb61ccda39"
MAX_SALA_BYTES = 60_000_000

# Columnas mínimas que el tablero necesita de cada Excel (comparadas sin tildes ni mayúsculas).
ESPERADOS = {
    "indicadores_dengue_diario.xlsx": ["departamento", "confirmados", "probables", "total de casos", "total de fallecidos"],
    "indicadores_dengue_diario_distrito.xlsx": ["departamento", "provincia", "distrito", "casos", "fallecidos"],
    "casos_dengue_forma_clinica.xlsx": ["departamento", "provincia", "distrito", "grave", "total"],
    "defunciones_dengue.xlsx": ["departamento", "provincia", "distrito", "fecha_def"],
}

_PATRON_XLSX = re.compile(
    r"fetch\((?:&#39;|')data:([^;]+);base64,([A-Za-z0-9+/=]+)(?:&#39;|')\).{0,800}?"
    r"\.download\s*=\s*(?:&#39;|')([^&'\"]+\.xlsx)(?:&#39;|')",
    re.S,
)
_PATRON_CORTE = re.compile(r"Acumulado al\s+(\d{2})-(\d{2})-(\d{4})(?:\s+Hora de corte:\s*(\d{1,2}:\d{2}))?", re.I)
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes, sin asteriscos ni espacios repetidos (para comparar encabezados)."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t.replace("*", "")).strip().lower()


def extraer_excels(html: str) -> dict[str, bytes]:
    """Excel incrustados en base64 en los botones de descarga, por nombre de archivo."""
    salida: dict[str, bytes] = {}
    for m in _PATRON_XLSX.finditer(html):
        mime, b64, nombre = m.groups()
        try:
            salida[nombre] = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            continue
    return salida


def fecha_corte(html: str) -> dict | None:
    m = _PATRON_CORTE.search(html_lib.unescape(html))
    if not m:
        return None
    d, mes, a, hora = m.groups()
    return {"fecha": f"{a}-{mes}-{d}", "hora": hora, "literal": m.group(0)}


def leer_xlsx(contenido: bytes) -> list[list[str]]:
    """Filas de la primera hoja de un .xlsx como texto (sin dependencias externas)."""
    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
        compartidas: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            raiz = ET.fromstring(z.read("xl/sharedStrings.xml"))
            compartidas = ["".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")) for si in raiz.findall("m:si", _NS)]
        hojas = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        if not hojas:
            return []
        raiz = ET.fromstring(z.read(hojas[0]))
    filas = []
    for fila in raiz.iter(f"{{{_NS['m']}}}row"):
        valores: dict[int, str] = {}
        for celda in fila.findall("m:c", _NS):
            ref = celda.get("r", "")
            letras = re.match(r"[A-Z]+", ref)
            col = 0
            for ch in letras.group(0) if letras else "":
                col = col * 26 + (ord(ch) - 64)
            tipo = celda.get("t")
            v = celda.find("m:v", _NS)
            if tipo == "s" and v is not None:
                texto = compartidas[int(v.text)]
            elif tipo == "inlineStr":
                texto = "".join(t.text or "" for t in celda.iter(f"{{{_NS['m']}}}t"))
            else:
                texto = v.text if v is not None and v.text is not None else ""
            valores[(col or len(valores) + 1) - 1] = texto
        if valores:
            filas.append([valores.get(i, "") for i in range(max(valores) + 1)])
    return filas


def resumir_excel(nombre: str, filas: list[list[str]]) -> dict:
    """Encabezado, número de filas de datos y columnas esperadas que faltan."""
    if not filas:
        return {"n_filas": 0, "encabezado": [], "faltantes": ESPERADOS.get(nombre, [])}
    encabezado = [normalizar(c) for c in filas[0]]
    faltantes = [c for c in ESPERADOS.get(nombre, []) if c not in encabezado]
    return {"n_filas": len(filas) - 1, "encabezado": filas[0], "faltantes": faltantes}


def _es_fila_total(fila: list[str]) -> bool:
    return any(normalizar(c) in ("total", "total general", "peru") for c in fila[:3])


def totales_departamento(filas: list[list[str]], columnas=("confirmados", "probables", "total de casos", "total de fallecidos")) -> dict:
    """Suma de los departamentos, fila TOTAL publicada y si coinciden, por columna."""
    salida: dict = {}
    if not filas:
        return salida
    enc = [normalizar(c) for c in filas[0]]
    total = next((f for f in filas[1:] if _es_fila_total(f)), None)
    for col in columnas:
        if col not in enc:
            continue
        i, suma = enc.index(col), 0.0
        for f in filas[1:]:
            if i < len(f) and not _es_fila_total(f):
                try:
                    suma += float(str(f[i]).replace(",", ""))
                except ValueError:
                    pass
        publicado = float(total[i]) if total and i < len(total) and str(total[i]).replace(".", "", 1).isdigit() else None
        salida[col] = {"suma": suma, "fila_total": publicado, "coincide": publicado is not None and abs(publicado - suma) < 0.5}
    return salida


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    nombre = "CDC MINSA · Dengue (sala situacional diaria y datos abiertos)"
    with crear_cliente() as c:
        rs = pedir(c, SALA, max_bytes_memoria=MAX_SALA_BYTES)
        peticiones.append(rs.resumen())
        rd = pedir(c, DATASET_API, params={"id": DATASET_ID})
        peticiones.append(rd.resumen())
        recurso = None
        if rd.ok:
            try:
                res = rd.json().get("result")
                res = res[0] if isinstance(res, list) and res else res
                recursos = (res or {}).get("resources") or []
                detalles["historico"] = {"licencia": (res or {}).get("license_title"),
                                         "modificado": (res or {}).get("metadata_modified"),
                                         "recursos": [{"url": r.get("url"), "formato": r.get("format")} for r in recursos]}
                recurso = next((r.get("url") for r in recursos if str(r.get("format", "")).lower() == "csv"), None)
            except (ValueError, AttributeError) as e:
                errores.append(f"API de datos abiertos: respuesta inesperada ({e})")
        else:
            errores.append(f"API de datos abiertos: {rd.error}")
        if recurso:
            rh = pedir(c, recurso, metodo="HEAD")
            peticiones.append(rh.resumen())
            detalles.setdefault("historico", {})["csv"] = {"url": recurso, "status": rh.status, "bytes": rh.tamano_bytes,
                                                          "last_modified": rh.headers.get("last-modified")}
    detalles["sala_cors"] = rs.headers.get("access-control-allow-origin")
    comun = dict(id="S15", nombre=nombre, url_principal=SALA, peticiones=peticiones, **campos_http(rs))
    if not rs.ok:
        return ResultadoFuente(**comun, veredicto="MANUAL", detalles=detalles, errores=errores,
                               motivo=f"La sala diaria no respondió completa: {rs.error}. Fallback: solo histórico de datos abiertos.")
    html = rs.texto()
    corte = fecha_corte(html)
    excels = extraer_excels(html)
    detalles["corte"] = corte
    detalles["excels"] = {}
    tablas = {}
    for nom, contenido in excels.items():
        try:
            tablas[nom] = leer_xlsx(contenido)
            detalles["excels"][nom] = resumir_excel(nom, tablas[nom]) | {"bytes": len(contenido)}
        except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError) as e:
            errores.append(f"{nom}: no se pudo leer ({e})")
    if ctx.guardar_fixtures and tablas:
        # Defunciones: solo la cabecera. Sus filas describen a personas (edad, sexo, distrito, fecha)
        # y el repositorio es público; el resto de tablas ya vienen agregadas.
        fragmento = {n: (f[:1] if n == "defunciones_dengue.xlsx" else f[:6]) for n, f in tablas.items()}
        ctx.fixture("dengue_sala_fragmento.json", {"corte": corte, "tablas": fragmento})
    faltan_archivos = [n for n in ESPERADOS if n not in tablas]
    faltan_columnas = {n: d["faltantes"] for n, d in detalles["excels"].items() if d.get("faltantes")}
    fecha = corte["fecha"] if corte else None
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    dep = tablas.get("indicadores_dengue_diario.xlsx", [])
    detalles["totales_departamentos"] = totales_departamento(dep)
    descuadres = [c for c, v in detalles["totales_departamentos"].items() if not v["coincide"]]
    if descuadres:
        errores.append(f"La suma por departamento no coincide con la fila TOTAL en {descuadres}.")
    comun.update(n_registros=sum(d.get("n_filas", 0) for d in detalles["excels"].values()),
                 registro_mas_reciente=fecha, antiguedad_dias=antiguedad_dias(fdt, ctx.ahora_utc),
                 detalles=detalles, errores=errores)
    if faltan_archivos or faltan_columnas or not corte or descuadres:
        return ResultadoFuente(**comun, veredicto="MANUAL",
                               motivo=(f"Cambió el formato de la sala: faltan archivos {faltan_archivos}, columnas "
                                       f"{faltan_columnas}, fecha de corte {'sí' if corte else 'no encontrada'}, "
                                       f"descuadre de totales {descuadres}. "
                                       "Fallback: histórico de datos abiertos y carga manual."))
    n_dist = detalles["excels"]["indicadores_dengue_diario_distrito.xlsx"]["n_filas"]
    hist = detalles.get("historico", {}).get("csv", {})
    return ResultadoFuente(
        **comun, veredicto="APTA CON FALLBACK",
        motivo=(f"Sala al {fecha} {corte.get('hora') or ''}: 4 Excel incrustados, {n_dist} filas por distrito "
                f"(sin ubigeo: cruce por nombre). Histórico CSV: HTTP {hist.get('status')}, {hist.get('bytes')} bytes. "
                "Depende de raspar el HTML (no hay API): fallback carga manual."),
    )
