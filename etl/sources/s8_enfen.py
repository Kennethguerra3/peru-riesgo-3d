"""S8 · Estado del sistema de alerta ENFEN -> `fact_estado_enfen`.

Camino 1: API WordPress de ENFEN (`fuente="enfen_api"`). Camino 2: el comunicado en PDF más reciente
enlazado en la página de El Niño de SENAMHI (`fuente="senamhi_pdf"`). Se consultan los dos: el PDF
agrega el último comunicado cuando la API no lo trae con estado. Si la API responde 403, con el desafío
de Cloudflare, con otro error o sin ningún comunicado con estado válido, solo cuenta el PDF. Nunca se
intenta pasar el desafío.
Si no respondió ninguno, la fuente queda en `fallo_fuente`; si la API respondió y ninguno dio estado, `sin_datos`. Un estado que no figura en
`ESTADOS_ENFEN` no se inventa: la fila se descarta y se cuenta en el aviso.
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timezone

from etl.common.contexto import Contexto
from etl.common.descarga import MB, ErrorDescarga, descargar
from etl.common.errores import FormatoCambiado, FuenteNoDisponible
from etl.common.lote import Lote
from etl.fase0_puente import (
    ENFEN_API, ENFEN_PARAMS, ESTADOS_ENFEN, PAGINA_SENAMHI_ENFEN, comunicados_enfen,
    detectar_estado_enfen, enlaces_comunicados, es_desafio_cloudflare, extraer_cabecera_comunicado,
)

ESTADOS_VALIDOS = frozenset(nombre for nombre, _ in ESTADOS_ENFEN)
AVISO_FORMATO = "La API de ENFEN respondió vacío o con un formato inesperado; no se escribió nada"
MAX_JSON_BYTES = 5 * MB
MAX_PAGINA_BYTES = 5 * MB
MAX_PDF_BYTES = 20 * MB


def _texto_pdf(contenido: bytes) -> str:
    """Texto de todas las páginas del PDF."""
    import pdfplumber
    with pdfplumber.open(io.BytesIO(contenido)) as pdf:
        return "\n".join(pagina.extract_text() or "" for pagina in pdf.pages)


def _utc(fecha: str) -> datetime:
    return datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def _fila(anio, numero, fecha, estado, url, fuente) -> dict:
    return {"anio": anio, "numero": numero, "fecha": fecha, "estado": estado["estado"],
            "frase_literal": estado["frase_literal"], "url": url, "fuente": fuente}


def _lote(filas: list[dict], descartadas: int, aviso_vacio: str, avisos: list[str]) -> Lote:
    if descartadas:
        avisos.append(f"{descartadas} comunicado(s) descartado(s) por no tener número, fecha o un estado reconocido")
    if not filas:
        avisos.insert(0, aviso_vacio)
    fecha = max((_utc(f["fecha"]) for f in filas if f["fecha"]), default=None)
    return Lote("S8", "fact_estado_enfen", ["anio", "numero"], filas, fecha_dato_utc=fecha,
                aviso="; ".join(avisos) or None)


def _por_api(ctx: Contexto) -> tuple[Lote | None, str]:
    """Camino 1. Devuelve (lote, motivo) si la API respondió (el lote puede quedar sin filas) o (None, motivo) si no."""
    try:
        resp = descargar(ctx.cliente, ENFEN_API, params=ENFEN_PARAMS, max_bytes=MAX_JSON_BYTES, exigir_exito=False)
    except ErrorDescarga as exc:
        causa = "respuesta demasiado grande" if exc.excede_tamano else "error de red"
        return None, f"La API de ENFEN no estuvo disponible ({causa})"
    if not resp.ok:
        if es_desafio_cloudflare(resp.status, resp.headers, resp.texto()):
            return None, f"La API de ENFEN no estuvo disponible (HTTP {resp.status} con desafío de Cloudflare)"
        return None, f"La API de ENFEN no estuvo disponible (HTTP {resp.status})"
    try:
        comunicados = comunicados_enfen(json.loads(resp.texto()))
    except (ValueError, AttributeError, TypeError):
        comunicados = []
    filas, vistos, descartadas = [], set(), 0
    for c in comunicados:
        estado = c["estado"]
        if not (c["numero"] and c["anio"] and c["fecha"] and estado and estado["estado"] in ESTADOS_VALIDOS):
            descartadas += 1
        elif (c["anio"], c["numero"]) not in vistos:
            vistos.add((c["anio"], c["numero"]))
            filas.append(_fila(c["anio"], c["numero"], c["fecha"], estado, c["url"], "enfen_api"))
    return _lote(filas, descartadas, AVISO_FORMATO, []), "La API de ENFEN no traía un estado válido"


def _por_senamhi(ctx: Contexto, antecedente: str) -> Lote:
    """Camino 2: el comunicado más reciente enlazado en SENAMHI. Si falla, `FuenteNoDisponible`."""
    try:
        pagina = descargar(ctx.cliente, PAGINA_SENAMHI_ENFEN, max_bytes=MAX_PAGINA_BYTES)
    except ErrorDescarga as exc:
        raise FuenteNoDisponible(f"{antecedente} y la página de SENAMHI falló: {exc}") from exc
    enlaces = [e for e in enlaces_comunicados(pagina.texto(), pagina.url_final or PAGINA_SENAMHI_ENFEN) if e["fecha_enlace"]]
    if not enlaces:
        raise FormatoCambiado(f"{antecedente} y SENAMHI no trae enlaces a comunicados con fecha")
    ultimo = max(enlaces, key=lambda e: e["fecha_enlace"])
    try:
        pdf = descargar(ctx.cliente, ultimo["url"], max_bytes=MAX_PDF_BYTES)
    except ErrorDescarga as exc:
        raise FuenteNoDisponible(f"{antecedente} y el PDF de SENAMHI falló: {exc}") from exc
    try:
        texto = _texto_pdf(pdf.contenido)
    except Exception as exc:  # un PDF ilegible equivale a una fuente caída
        raise FormatoCambiado(f"{antecedente} y no se pudo leer el PDF de SENAMHI: {type(exc).__name__}") from exc
    cab = extraer_cabecera_comunicado(texto)
    estado = detectar_estado_enfen(texto)
    fecha = cab.get("fecha") or ultimo["fecha_enlace"]
    try:
        _utc(fecha)
    except ValueError as exc:  # p. ej. "31 noviembre": el PDF cambió o trae una errata
        raise FormatoCambiado(f"{antecedente} y el PDF de SENAMHI trae una fecha imposible ({fecha})") from exc
    filas, descartadas = [], 0
    if cab.get("numero") and cab.get("anio") and fecha and estado and estado["estado"] in ESTADOS_VALIDOS:
        filas.append(_fila(cab["anio"], cab["numero"], fecha, estado, ultimo["url"], "senamhi_pdf"))
    else:
        descartadas = 1
    return _lote(filas, descartadas, "El PDF de SENAMHI no trae un estado reconocible; no se escribió nada",
                 [f"{antecedente}; se usó el respaldo de SENAMHI"])


def _completar_con_senamhi(ctx: Contexto, lote_api: Lote) -> Lote:
    """Filas de la API más el comunicado del PDF de SENAMHI si la API no lo trae con estado.

    Desde el comunicado N°18-2026 la entrada de la API ya no dice el estado de alerta (solo el PDF),
    y el N°21-2026 no figura en la API: sin este paso el estado se quedaba en el N°17. Si SENAMHI
    falla, se conservan las filas de la API con un aviso.

    Límite conocido: solo se lee el PDF más reciente. Los comunicados que la API trae sin estado y que
    ya no son el último (N°18 a N°20 de 2026) quedan fuera del historial y siguen contando en el aviso
    de descartados.
    """
    avisos = [lote_api.aviso] if lote_api.aviso else []
    claves = {(f["anio"], f["numero"]) for f in lote_api.filas}
    try:
        lote_pdf = _por_senamhi(ctx, "La API de ENFEN respondió")
    except Exception as exc:  # noqa: BLE001  SENAMHI es complemento: cualquier fallo deja la API con aviso
        # (incluida una fecha imposible en el PDF, que `_por_senamhi` convierte en FormatoCambiado)
        detalle = str(exc) if isinstance(exc, FuenteNoDisponible) else f"{type(exc).__name__}: {exc}"
        avisos.append(f"No se pudo revisar el último comunicado en SENAMHI: {detalle}")
        lote_api.aviso = "; ".join(avisos)
        return lote_api
    nuevas = [f for f in lote_pdf.filas if (f["anio"], f["numero"]) not in claves]
    if not lote_pdf.filas:
        avisos.append("El PDF de SENAMHI no trae un estado reconocible")
    for f in nuevas:
        avisos.append(f"El comunicado N°{f['numero']}-{f['anio']} salió del PDF de SENAMHI: la API de ENFEN no lo trae con estado")
    filas = lote_api.filas + nuevas
    fecha = max((_utc(f["fecha"]) for f in filas if f["fecha"]), default=None)
    return Lote("S8", "fact_estado_enfen", ["anio", "numero"], filas, fecha_dato_utc=fecha,
                aviso="; ".join(avisos) or None)


def extraer(ctx: Contexto) -> list[Lote]:
    """API de ENFEN completada con el último comunicado en PDF de SENAMHI.

    Si la API no responde o ningún comunicado trae un estado válido, solo cuenta el PDF de SENAMHI.
    Si la API respondió pero SENAMHI falla, queda el lote de la API (vacío da `sin_datos`); si no
    respondió ninguno de los dos, sube `FuenteNoDisponible` (`fallo_fuente`).
    """
    lote_api, motivo = _por_api(ctx)
    if lote_api is not None and lote_api.filas:
        return [_completar_con_senamhi(ctx, lote_api)]
    try:
        return [_por_senamhi(ctx, motivo)]
    except FuenteNoDisponible as exc:
        if lote_api is None:
            raise
        lote_api.aviso = f"{lote_api.aviso}; {exc}"
        return [lote_api]
