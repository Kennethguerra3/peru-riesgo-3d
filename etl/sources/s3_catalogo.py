"""S3 · Catálogo sísmico histórico del IGP (1960-2025) en la Plataforma Nacional de Datos Abiertos.

Es una carga única (`python -m etl.cargas_unicas --carga catalogo`), no un feed. El CSV se ubica igual
que en la Fase 0: `package_list` -> dataset `catalogo-sismico` -> recurso CSV. Se escribe en
`stg_sismos_catalogo` y se consolida contra `fact_sismos` año por año.

Columnas del CSV: ID, FECHA_UTC (AAAAMMDD), HORA_UTC (HHMMSS sin ceros a la izquierda), LATITUD,
LONGITUD, PROFUNDIDAD, MAGNITUD (y FECHA_CORTE, que no se usa).
"""
from __future__ import annotations

import csv
import io
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from etl.common.contexto import Contexto
from etl.common.errores import FuenteNoDisponible
from etl.common.lote import Lote
from etl.fase0_puente import analizar_csv, dkan, pedir
from etl.load.d1 import costo_por_fila
from etl.registro import texto_utc
from etl.transform.sismos import SismoFuente, consolidar, leer_umbrales
from etl.transform.ubigeo import indice_por_defecto

PATRON_DATASET = r"cat[aá]logo-s[ií]smico"
COLUMNAS_ESPERADAS = ("ID", "FECHA_UTC", "HORA_UTC", "LATITUD", "LONGITUD", "PROFUNDIDAD", "MAGNITUD")
COLUMNAS_STG = ("codigo", "fecha_utc", "lat", "lon", "prof_km", "mag", "mag_tipo")
AVISO_PARCIAL = "parcial"
AVISO_FORMATO = "El catálogo del IGP llegó vacío o con columnas distintas de las esperadas; no se escribió nada"


def descargar_catalogo(cliente) -> bytes:
    """Descarga el CSV del catálogo por la ficha DKAN del dataset (misma ruta que la Fase 0)."""
    resp, nombres = dkan.package_list(cliente)
    candidatos = dkan.filtrar(nombres, PATRON_DATASET)
    if not candidatos:
        detalle = resp.error if resp is not None and resp.error else "el dataset no figura en package_list"
        raise FuenteNoDisponible(f"No se encontró el catálogo sísmico del IGP: {detalle}")
    resp, paquete, error = dkan.package_show(cliente, candidatos[0])
    if paquete is None:
        raise FuenteNoDisponible(f"No se pudo leer la ficha del catálogo sísmico: {error}")
    csvs = [r for r in paquete.resources
            if r.url.strip() and ((r.format or "").lower().strip(".") == "csv" or r.url.lower().endswith(".csv"))]
    if not csvs:
        raise FuenteNoDisponible("La ficha del catálogo sísmico no tiene un recurso CSV")
    resp = pedir(cliente, csvs[0].url.strip())
    if not resp.ok or resp.contenido is None:
        raise FuenteNoDisponible(f"Falló la descarga del CSV del catálogo: {resp.error}")
    return resp.contenido


def _numero(texto: str | None) -> float | None:
    try:
        valor = float((texto or "").strip().replace(",", "."))
    except ValueError:
        return None
    return valor if math.isfinite(valor) else None


def _fila(registro: dict[str, str]) -> dict | None:
    """Fila de `stg_sismos_catalogo` o None si la fecha, las coordenadas o la magnitud no se leen."""
    try:
        fecha = datetime.strptime(registro["FECHA_UTC"].strip() + registro["HORA_UTC"].strip().zfill(6),
                                  "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return None
    lat, lon, mag = _numero(registro["LATITUD"]), _numero(registro["LONGITUD"]), _numero(registro["MAGNITUD"])
    codigo = (registro["ID"] or "").strip()
    if not codigo or lat is None or lon is None or mag is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    # La profundidad ilegible o vacía queda en NULL: no se inventa.
    return {"codigo": codigo, "fecha_utc": texto_utc(fecha), "lat": lat, "lon": lon,
            "prof_km": _numero(registro["PROFUNDIDAD"]), "mag": mag, "mag_tipo": None}


def leer_catalogo(contenido: bytes) -> tuple[list[dict], int]:
    """Filas de `stg_sismos_catalogo` (ordenadas por fecha, un `codigo` una sola vez) y cuántas se descartaron.

    Con el cuerpo vacío o sin las columnas esperadas no hay filas ni descartes.
    """
    if not contenido.strip():
        return [], 0
    analisis = analizar_csv(contenido)
    texto = contenido.decode("utf-8-sig" if analisis["codificacion"] == "utf-8" else "latin-1")
    lector = csv.reader(io.StringIO(texto), delimiter=analisis["separador"])
    encabezados = [h.strip().upper() for h in next(lector, [])]
    if any(c not in encabezados for c in COLUMNAS_ESPERADAS):
        return [], 0
    posicion = {c: encabezados.index(c) for c in COLUMNAS_ESPERADAS}
    filas: dict[str, dict] = {}
    descartadas = 0
    for celdas in lector:
        if not any(c.strip() for c in celdas):
            continue
        registro = {c: celdas[i] if i < len(celdas) else "" for c, i in posicion.items()}
        fila = _fila(registro)
        if fila is None:
            descartadas += 1
        else:
            filas[fila["codigo"]] = fila
    return sorted(filas.values(), key=lambda f: (f["fecha_utc"], f["codigo"])), descartadas


def filas_catalogo(contenido: bytes) -> list[dict]:
    """Filas de `stg_sismos_catalogo` del CSV (sin las descartadas)."""
    return leer_catalogo(contenido)[0]


def a_sismo_fuente_catalogo(fila: dict) -> SismoFuente:
    """Convierte una fila de `stg_sismos_catalogo` en el registro que consume `consolidar`."""
    fecha = datetime.strptime(fila["fecha_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return SismoFuente("catalogo", fila["codigo"], fecha, float(fila["lat"]), float(fila["lon"]),
                       fila["prof_km"], fila["mag"], None)


def _fecha(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _pendientes_staging(ctx: Contexto, filas: list[dict]) -> list[dict]:
    """Filas del año que no están en `stg_sismos_catalogo` o difieren de lo guardado."""
    guardadas = {f["codigo"]: f for f in ctx.d1.consultar(
        "SELECT * FROM stg_sismos_catalogo WHERE fecha_utc >= ? AND fecha_utc <= ?",
        [filas[0]["fecha_utc"], filas[-1]["fecha_utc"]]).filas}
    return [f for f in filas if any(guardadas.get(f["codigo"], {}).get(c) != f[c] for c in COLUMNAS_STG)]


def _consolidar_anio(ctx: Contexto, filas: list[dict], idx, umbrales) -> list[dict]:
    """Filas de `fact_sismos` nuevas o cambiadas al consolidar el catálogo del año."""
    desde = texto_utc(_fecha(filas[0]["fecha_utc"]) - timedelta(days=1))
    hasta = texto_utc(_fecha(filas[-1]["fecha_utc"]) + timedelta(days=1))
    existentes = ctx.d1.consultar(
        "SELECT * FROM fact_sismos WHERE fecha_utc >= ? AND fecha_utc <= ? AND lat IS NOT NULL AND lon IS NOT NULL"
        " ORDER BY fecha_utc", [desde, hasta]).filas
    for f in existentes:
        f["lat"], f["lon"] = float(f["lat"]), float(f["lon"])
    cambiadas = consolidar([a_sismo_fuente_catalogo(f) for f in filas], existentes, idx, umbrales)
    actualizado = texto_utc(ctx.ahora_utc)
    for fila in cambiadas:
        fila["actualizado_utc"] = actualizado
    return cambiadas


def _lote(tabla: str, clave: list[str], filas: list[dict]) -> Lote:
    fecha = max(_fecha(f["fecha_utc"]) for f in filas)
    return Lote("S3", tabla, clave, filas, fecha_dato_utc=fecha)


def lotes_del_catalogo(ctx: Contexto, contenido: bytes, cupo: int | None = None) -> list[Lote]:
    """Lotes por año: primero `stg_sismos_catalogo` y luego `fact_sismos` de ese año.

    Solo se incluye lo que falta escribir (nuevo o cambiado), así una corrida repetida o una que
    continúa una parcial no gasta cuota. `cupo` se mide en escrituras de D1 (cada fila cuesta 1 más
    una por índice de su tabla, ver `costo_por_fila`); con él el último lote se recorta y queda con `aviso="parcial"`; la siguiente corrida sigue desde ahí.
    """
    filas, descartadas = leer_catalogo(contenido)
    avisos = []
    if descartadas:
        avisos.append(f"{descartadas} {'fila descartada' if descartadas == 1 else 'filas descartadas'} "
                      "por fecha, coordenadas o magnitud ilegibles")
    if not filas:
        # Cuerpo vacío, columnas cambiadas o ninguna fila legible: no se escribe nada.
        aviso = "; ".join([*avisos, "ninguna fila válida"]) if avisos else AVISO_FORMATO
        return [Lote("S3", "stg_sismos_catalogo", ["codigo"], [], aviso=aviso)]
    por_anio: dict[str, list[dict]] = defaultdict(list)
    for f in filas:
        por_anio[f["fecha_utc"][:4]].append(f)

    idx, umbrales = indice_por_defecto(), leer_umbrales(ctx.d1)
    lotes: list[Lote] = []
    restante = cupo
    parcial = False
    for anio in sorted(por_anio):
        del_anio = por_anio[anio]
        for tabla, clave, pendientes in (
            ("stg_sismos_catalogo", ["codigo"], _pendientes_staging(ctx, del_anio)),
            ("fact_sismos", ["sismo_id"], _consolidar_anio(ctx, del_anio, idx, umbrales)),
        ):
            if not pendientes:
                continue
            costo = costo_por_fila(tabla)
            if restante is not None and len(pendientes) * costo > restante:
                parcial = True
                pendientes = pendientes[:restante // costo]
            if pendientes:
                lotes.append(_lote(tabla, clave, pendientes))
                restante = None if restante is None else restante - len(pendientes) * costo
            if parcial:
                break
        if parcial:
            break
    if parcial:
        if not lotes:
            lotes.append(Lote("S3", "stg_sismos_catalogo", ["codigo"], []))
        lotes[-1].aviso = AVISO_PARCIAL
    if avisos:
        if not lotes:
            lotes.append(Lote("S3", "stg_sismos_catalogo", ["codigo"], []))
        lotes[0].aviso = "; ".join([*avisos, lotes[0].aviso] if lotes[0].aviso else avisos)
    return lotes


def extraer(ctx: Contexto, cupo: int | None = None) -> list[Lote]:
    """Extractor de la carga `catalogo`: descarga el CSV y arma los lotes (ver `lotes_del_catalogo`)."""
    return lotes_del_catalogo(ctx, descargar_catalogo(ctx.cliente), cupo)
