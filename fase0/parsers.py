"""Parsers puros (sin red) para las respuestas de cada fuente.

Se prueban con fixtures reales en fase0/tests/fixtures/.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from models import (
    CAMPOS_USGS_PROPERTIES,
    ArcgisError,
    ArcgisLayerInfo,
    Esquema,
    IgpSismoReportado,
    RegistroIndice,
    UsgsFeatureCollection,
)

ZONA_LIMA = ZoneInfo("America/Lima")


# ------------------------------------------------------------------ utilidades
def nombre_tipo(v: Any) -> str:
    if v is None:
        return "null"
    return {bool: "bool", int: "int", float: "float", str: "str", list: "list", dict: "dict"}.get(type(v), type(v).__name__)


def comparar_esquema(esperado: list[str], registro: dict[str, Any]) -> Esquema:
    """Compara los campos esperados con los de un registro real."""
    detectado = list(registro.keys())
    return Esquema(
        esperado=list(esperado),
        detectado=detectado,
        faltantes=[c for c in esperado if c not in registro],
        extra=[c for c in detectado if c not in esperado],
        tipos={k: nombre_tipo(v) for k, v in registro.items()},
    )


def tipos_union(registros: list[dict[str, Any]]) -> dict[str, str]:
    """Tipos observados por campo en varios registros (p. ej. 'float|null')."""
    tipos: dict[str, set[str]] = {}
    for r in registros:
        for k, v in r.items():
            tipos.setdefault(k, set()).add(nombre_tipo(v))
    return {k: "|".join(sorted(v)) for k, v in tipos.items()}


def sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


# ------------------------------------------------------------------ S1 USGS
def parse_usgs_geojson(data: dict[str, Any]) -> UsgsFeatureCollection:
    return UsgsFeatureCollection.model_validate(data)


def resumir_usgs(fc: UsgsFeatureCollection) -> dict[str, Any]:
    n = len(fc.features)
    if n == 0:
        return {"n_eventos": 0}
    reciente = max(fc.features, key=lambda f: f.properties.time)
    t_utc = datetime.fromtimestamp(reciente.properties.time / 1000, tz=timezone.utc)
    mags = [f.properties.mag for f in fc.features if f.properties.mag is not None]
    return {
        "n_eventos": n,
        "mas_reciente": {
            "id": reciente.id,
            "fecha_utc": t_utc.isoformat(),
            "fecha_lima": t_utc.astimezone(ZONA_LIMA).isoformat(),
            "mag": reciente.properties.mag,
            "magType": reciente.properties.magType,
            "place": reciente.properties.place,
            "profundidad_km": reciente.geometry.coordinates[2],
        },
        "magnitud_min": min(mags) if mags else None,
        "magnitud_max": max(mags) if mags else None,
        "eventos_sin_magnitud": n - len(mags),
        "tipos_evento": sorted({f.properties.type for f in fc.features}),
        "magTypes": sorted({f.properties.magType or "null" for f in fc.features}),
        "status": sorted({f.properties.status for f in fc.features}),
    }


def esquema_usgs(data: dict[str, Any]) -> Esquema:
    feats = data.get("features") or []
    props = [f.get("properties", {}) for f in feats]
    detectados: list[str] = []
    for p in props:
        for k in p:
            if k not in detectados:
                detectados.append(k)
    esp = CAMPOS_USGS_PROPERTIES
    return Esquema(
        esperado=[f"properties.{c}" for c in esp] + ["geometry.coordinates", "id"],
        detectado=[f"properties.{c}" for c in detectados],
        faltantes=[f"properties.{c}" for c in esp if props and not all(c in p for p in props)],
        extra=[f"properties.{c}" for c in detectados if c not in esp],
        tipos={f"properties.{k}": v for k, v in tipos_union(props).items()},
    )


# ------------------------------------------------------------------ S2 IGP
def fecha_hora_utc_igp(s: IgpSismoReportado) -> datetime:
    """Combina fecha_utc (solo fecha válida) con hora_utc (solo hora válida, fecha 1970-01-01)."""
    return datetime.combine(s.fecha_utc.date(), s.hora_utc.time(), tzinfo=timezone.utc)


PATRON_RUTA_BACKEND = re.compile(r'replace\(/\\/\+\$/,""\)\}(/[^`]+)`')
# Funciones del tipo `async function L({baseUrl:i, query:r="ultimo-sismo"})` o `path:s="ultimo-sismo/inicio"`.
PATRON_RUTA_POR_DEFECTO = re.compile(r'(?:path|query):\w+="([a-z0-9\-/]+)"')
PATRON_CONFIG_NUXT = re.compile(r'PATH_BACKEND:"([^"]*)"')


def extraer_rutas_backend(js: str) -> list[str]:
    """Rutas de API construidas como `${baseUrl}/ruta` dentro de un bundle JS."""
    rutas = [r for r in PATRON_RUTA_BACKEND.findall(js) if not r.startswith("/${")]
    rutas += ["/" + r for r in PATRON_RUTA_POR_DEFECTO.findall(js)]
    return sorted(set(rutas))


def extraer_strings_interes(js: str) -> list[str]:
    """Strings con 'api', 'http', '.json' o 'sismo' (búsqueda pedida en la Fase 0)."""
    patron = re.compile(r'["\'`]([^"\'`\s]{0,120}(?:api|http|\.json|sismo)[^"\'`\s]{0,120})["\'`]', re.I)
    return sorted(set(patron.findall(js)))


# ------------------------------------------------------------------ S6/S7 índices
TEMPORADAS = ["DJF", "JFM", "FMA", "MAM", "AMJ", "MJJ", "JJA", "JAS", "ASO", "SON", "OND", "NDJ"]


def parse_indice_texto(texto: str) -> dict[str, Any]:
    """Detecta y parsea series de índices en texto plano.

    Formatos reconocidos (vistos en respuestas reales):
    - 'SEAS YR ANOM'  (RONI de NOAA CPC: trimestre móvil, año, anomalía)
    - 'YR MTH ANOM'   (Rnino34 de NOAA CPC: año, mes, anomalía)
    - '% yy mm ICEN'  (ICEN del IGP: comentarios con '%', año, mes, valor)
    """
    registros: list[RegistroIndice] = []
    encabezado: str | None = None
    formato: str | None = None
    descartadas: list[str] = []
    for linea in texto.splitlines():
        s = linea.strip()
        if not s:
            continue
        partes = s.split()
        if s.startswith("%"):
            cuerpo = s.lstrip("%").strip()
            if re.match(r"(?i)^yy\s+mm\s+\w+", cuerpo):
                encabezado, formato = cuerpo, "anio_mes_valor (ICEN)"
            continue
        if encabezado is None and all(not re.match(r"^-?\d", p) for p in partes):
            encabezado = s
            cab = [p.upper() for p in partes]
            if cab[:3] == ["SEAS", "YR", "ANOM"]:
                formato = "temporada_anio_anomalia (SEAS YR ANOM)"
            elif cab[:3] == ["YR", "MTH", "ANOM"]:
                formato = "anio_mes_anomalia (YR MTH ANOM)"
            else:
                formato = f"desconocido: {s}"
            continue
        try:
            if len(partes) == 3 and partes[0].upper() in TEMPORADAS:
                registros.append(RegistroIndice(temporada=partes[0].upper(), anio=int(partes[1]), valor=float(partes[2])))
            elif len(partes) == 3:
                mes = int(partes[1])
                if not 1 <= mes <= 12:
                    raise ValueError(f"mes fuera de rango: {mes}")
                registros.append(RegistroIndice(anio=int(partes[0]), mes=mes, valor=float(partes[2])))
            else:
                descartadas.append(s)
        except ValueError:
            descartadas.append(s)
    if formato is None and registros and registros[0].mes is not None:
        formato = "anio_mes_valor (sin encabezado)"
    return {"formato": formato, "encabezado": encabezado, "registros": registros, "lineas_descartadas": descartadas}


def mes_de_temporada(temporada: str) -> int:
    """Mes central del trimestre móvil (DJF -> 1 (enero), JFM -> 2, ...)."""
    return TEMPORADAS.index(temporada) + 1


# ------------------------------------------------------------------ S8 ENFEN
# Orden: de lo más específico a lo más general. Se toleran tildes y mayúsculas.
ESTADOS_ENFEN = [
    ("Alerta de La Niña costera", r"alerta\s+de\s+la\s+ni[nñ]a\s+costera"),
    ("Vigilancia de La Niña costera", r"vigilancia\s+de\s+la\s+ni[nñ]a\s+costera"),
    ("Alerta de El Niño costero", r"alerta\s+de\s+el\s+ni[nñ]o\s+costero"),
    ("Vigilancia de El Niño costero", r"vigilancia\s+de\s+el\s+ni[nñ]o\s+costero"),
    ("No activo", r"\bno\s+activo\b"),
]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]


def detectar_estado_enfen(texto: str) -> dict[str, Any] | None:
    """Busca el estado del sistema de alerta y devuelve la línea literal donde aparece.

    Se elige la coincidencia que aparece PRIMERO en el texto (el estado va en la
    cabecera del comunicado); si dos patrones coinciden en la misma posición
    gana el más específico.
    """
    mejor: tuple[int, str, re.Match[str]] | None = None
    for nombre, patron in ESTADOS_ENFEN:
        m = re.search(patron, texto, re.I)
        if m and (mejor is None or m.start() < mejor[0]):
            mejor = (m.start(), nombre, m)
    if mejor is None:
        return None
    pos, nombre, m = mejor
    ini = texto.rfind("\n", 0, pos) + 1
    fin = texto.find("\n", m.end())
    linea = texto[ini: fin if fin != -1 else len(texto)].strip()
    return {"estado": nombre, "coincidencia": m.group(0), "frase_literal": linea}


def extraer_cabecera_comunicado(texto: str) -> dict[str, Any]:
    """Número y fecha del comunicado oficial ENFEN."""
    res: dict[str, Any] = {"numero": None, "anio": None, "fecha": None, "fecha_literal": None}
    m = re.search(r"COMUNICADO\s+OFICIAL\s+ENFEN\s*N\s*[°º.o]?\s*(\d+)\s*[-–]\s*(\d{4})", texto, re.I)
    if m:
        res["numero"], res["anio"] = int(m.group(1)), int(m.group(2))
        res["numero_literal"] = m.group(0)
    patron_fecha = r"(\d{1,2})\s+(?:de\s+)?(" + "|".join(MESES) + r"|setiembre)\s+(?:de(?:l)?\s+)?(\d{4})"
    f = re.search(patron_fecha, texto[m.end():] if m else texto, re.I)
    if f:
        mes_txt = f.group(2).lower().replace("setiembre", "septiembre")
        res["fecha"] = f"{int(f.group(3)):04d}-{MESES.index(mes_txt) + 1:02d}-{int(f.group(1)):02d}"
        res["fecha_literal"] = f.group(0)
    return res


def fecha_de_enlace_senamhi(texto_enlace: str) -> str | None:
    """Convierte '30 Noviembre - 2026' (texto del enlace en SENAMHI) a '2026-11-30'."""
    t = re.sub(r"\s+", " ", texto_enlace).strip().lower().replace("setiembre", "septiembre")
    m = re.match(r"(\d{1,2})\s+(" + "|".join(MESES) + r")\s*-\s*(\d{4})", t)
    if not m:
        return None
    return f"{int(m.group(3)):04d}-{MESES.index(m.group(2)) + 1:02d}-{int(m.group(1)):02d}"


# ------------------------------------------------------------------ S4 ArcGIS
class ErrorArcgis(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(f"ArcGIS {code}: {message}")
        self.code = code
        self.message = message


def revisar_error_arcgis(data: Any) -> None:
    """ArcGIS devuelve errores con HTTP 200 y cuerpo {'error': {...}}."""
    if isinstance(data, dict) and "error" in data:
        try:
            e = ArcgisError.model_validate(data)
            raise ErrorArcgis(e.error.code, e.error.message)
        except ValidationError:
            raise ErrorArcgis(-1, str(data["error"]))


def parse_arcgis_layer(data: dict[str, Any]) -> ArcgisLayerInfo:
    revisar_error_arcgis(data)
    return ArcgisLayerInfo.model_validate(data)


def resumen_capa(capa: ArcgisLayerInfo) -> dict[str, Any]:
    return {
        "id": capa.id,
        "nombre": capa.name,
        "tipo": capa.type,
        "geometria": capa.geometryType,
        "capabilities": capa.capabilities,
        "soporta_query": capa.soporta_query,
        "maxRecordCount": capa.maxRecordCount,
        "supportedQueryFormats": capa.supportedQueryFormats,
        "soporta_geojson": capa.soporta_geojson,
        "wkid": capa.wkid,
        "campos": [f"{c.name}:{c.type}" for c in (capa.fields or [])],
    }


DEPARTAMENTOS = [
    "Amazonas", "Áncash", "Apurímac", "Arequipa", "Ayacucho", "Cajamarca", "Callao", "Cusco",
    "Huancavelica", "Huánuco", "Ica", "Junín", "La Libertad", "Lambayeque", "Lima", "Loreto",
    "Madre de Dios", "Moquegua", "Pasco", "Piura", "Puno", "San Martín", "Tacna", "Tumbes", "Ucayali",
]


def departamentos_en_texto(texto: str) -> list[str]:
    """Departamentos mencionados en un nombre de capa o servicio (sin tildes, sin mayúsculas)."""
    t = sin_acentos(texto).lower().replace("_", " ")
    encontrados = []
    for d in DEPARTAMENTOS:
        clave = sin_acentos(d).lower()
        if re.search(r"(?<![a-z])" + re.escape(clave) + r"(?![a-z])", t):
            encontrados.append(d)
    return encontrados


PATRON_RIESGO = re.compile(r"riesgo|peligro|susceptib|vulnerab|amenaza|inundac|sism|tsunami|huaico|movimiento", re.I)


def extraer_servicios_arcgis(js: str) -> list[str]:
    """Rutas de servicios ArcGIS (Map/Feature/ImageServer) referenciadas en un JS de visor."""
    patron = re.compile(r"([A-Za-z0-9_./\-]*/[A-Za-z0-9_\-]+/(?:MapServer|FeatureServer|ImageServer))")
    salida = set()
    for m in patron.findall(js):
        # Se descartan servicios de otros servidores (p. ej. ANA); solo interesa SIGRID.
        if re.search(r"[a-z0-9\-]+\.(?:gob\.pe|com|org|net)", m, re.I) and "sigrid.cenepred.gob.pe" not in m:
            continue
        idx = m.find("rest/services")
        ruta = m[idx + len("rest/services"):] if idx >= 0 else m
        if not ruta.startswith("/"):
            ruta = "/" + ruta
        salida.add(ruta)
    return sorted(salida)
