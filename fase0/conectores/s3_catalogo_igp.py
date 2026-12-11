"""S3 · Catálogo sísmico del IGP en la Plataforma Nacional de Datos Abiertos."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone

from conectores import dkan
from conectores.base import Contexto, antiguedad_dias, campos_http, nombre_archivo_seguro
from http_util import crear_cliente, pedir
from models import Esquema, ResultadoFuente

FORMATOS_FECHA = ("%Y%m%d", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y")


def _parse_fecha(valor: str) -> datetime | None:
    v = valor.strip()
    for f in FORMATOS_FECHA:
        try:
            return datetime.strptime(v, f).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def analizar_csv(contenido: bytes) -> dict:
    """Encabezados, filas, codificación, separador y rango de fechas (si hay columna de fecha)."""
    try:
        texto, cod = contenido.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        texto, cod = contenido.decode("latin-1"), "latin-1"
    muestra = texto[:20000]
    try:
        dialecto = csv.Sniffer().sniff(muestra, delimiters=",;|\t")
        sep = dialecto.delimiter
    except csv.Error:
        sep = ","
    lector = csv.reader(io.StringIO(texto), delimiter=sep)
    filas = list(lector)
    encabezados = filas[0] if filas else []
    datos = [f for f in filas[1:] if any(x.strip() for x in f)]
    res = {"codificacion": cod, "separador": sep, "encabezados": encabezados, "n_filas": len(datos),
           "filas_con_columnas_distintas": sum(1 for f in datos if len(f) != len(encabezados)),
           "filas_con_primera_columna_vacia": sum(1 for f in datos if not f or not f[0].strip()),
           "primeras_filas": datos[:3], "ultimas_filas": datos[-2:]}
    # Columnas con pocos valores distintos (útil para detectar códigos o fechas de corte)
    pocos = {}
    for i, h in enumerate(encabezados):
        valores = {f[i] for f in datos if len(f) > i}
        if 0 < len(valores) <= 20:
            pocos[h] = sorted(valores)
    res["columnas_con_pocos_valores"] = pocos
    col_fecha = next((i for i, h in enumerate(encabezados) if re.search(r"fecha", h, re.I)), None)
    if col_fecha is not None:
        fechas = [d for d in (_parse_fecha(f[col_fecha]) for f in datos if len(f) > col_fecha) if d]
        res["columna_fecha"] = encabezados[col_fecha]
        res["fechas_parseadas"] = len(fechas)
        if fechas:
            res["fecha_min"] = min(fechas).date().isoformat()
            res["fecha_max"] = max(fechas).date().isoformat()
    return res


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    with crear_cliente() as c:
        # 1) La API CKAN package_search pedida en el encargo (y variantes)
        busquedas = {}
        for q in ("catalogo sismico", "sismico", "catálogo sísmico"):
            r = dkan.package_search(c, q)
            peticiones.append(r.resumen())
            busquedas[q] = {"status": r.status, "url_final": r.url_final, "content_type": r.content_type}
        detalles["package_search"] = busquedas
        detalles["nota_api"] = ("La plataforma es DKAN (Drupal 7): package_search no existe (404 con redirección), "
                                "pero package_list y package_show sí responden JSON.")
        # 2) package_list + filtro por nombre
        rl, nombres = dkan.package_list(c)
        if rl is not None:
            peticiones.append(rl.resumen())
        candidatos = dkan.filtrar(nombres, r"cat[aá]logo-s[ií]smico")
        detalles["package_list_total"] = len(nombres)
        detalles["datasets_candidatos"] = candidatos
        if not candidatos:
            return ResultadoFuente(id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)",
                                   url_principal=f"{dkan.API}/package_list", peticiones=peticiones,
                                   **(campos_http(rl) if rl else {}), veredicto="MANUAL",
                                   motivo="No se encontró el dataset en package_list.", detalles=detalles)
        rs, paquete, err = dkan.package_show(c, candidatos[0])
        peticiones.append(rs.resumen())
        if paquete is None:
            return ResultadoFuente(id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)", url_principal=rs.url,
                                   peticiones=peticiones, **campos_http(rs), veredicto="MANUAL",
                                   motivo=f"package_show falló: {err}", detalles=detalles)
        detalles["dataset"] = {"name": paquete.name, "title": paquete.title, "metadata_modified": paquete.metadata_modified,
                               "licencia": paquete.license_title,
                               "recursos": [r.model_dump() for r in paquete.resources]}
        detalles["recursos_sin_url"] = [x.name for x in paquete.resources if not x.url.strip()]
        csvs = [x for x in paquete.resources if x.url.strip() and ((x.format or "").lower().strip(".") == "csv" or x.url.lower().endswith(".csv"))]
        if not csvs:
            return ResultadoFuente(id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)", url_principal=rs.url,
                                   peticiones=peticiones, **campos_http(rs), veredicto="MANUAL",
                                   motivo="El dataset no tiene recurso CSV.", detalles=detalles)
        recurso = csvs[0]
        destino = ctx.dir_descargas / "s3" / nombre_archivo_seguro(recurso.url)
        rd = pedir(c, recurso.url, destino=destino)
        peticiones.append(rd.resumen())
    if not rd.ok:
        return ResultadoFuente(id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)", url_principal=recurso.url,
                               peticiones=peticiones, **campos_http(rd), veredicto="DESCARTADA",
                               motivo=f"La descarga del CSV falló: {rd.error}", detalles=detalles)
    contenido = destino.read_bytes()
    analisis = analizar_csv(contenido)
    detalles["csv"] = {k: v for k, v in analisis.items()}
    esperadas = {"FECHA_UTC", "HORA_UTC", "LATITUD", "LONGITUD", "PROFUNDIDAD", "MAGNITUD"}
    faltan = sorted(esperadas - {h.strip().upper() for h in analisis.get("encabezados") or []})
    if not analisis.get("n_filas") or faltan:
        return ResultadoFuente(id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)", url_principal=recurso.url,
                               peticiones=peticiones, **campos_http(rd), veredicto="DESCARTADA",
                               motivo=f"El archivo descargado no es el catálogo esperado (filas={analisis.get('n_filas')}, columnas faltantes={faltan}).",
                               detalles=detalles)
    detalles["archivo_local_ignorado_por_git"] = str(destino.relative_to(ctx.dir_base))
    if ctx.guardar_fixtures:
        lineas = contenido.decode(analisis["codificacion"].replace("utf-8", "utf-8-sig")).splitlines()
        ctx.fixture("igp_catalogo_fragmento.csv", "\n".join(lineas[:6] + lineas[-2:]) + "\n")
    fecha_max = datetime.fromisoformat(analisis["fecha_max"]).replace(tzinfo=timezone.utc) if analisis.get("fecha_max") else None
    esquema = Esquema(detectado=analisis["encabezados"])
    return ResultadoFuente(
        id="S3", nombre="IGP Catálogo sísmico (datosabiertos.gob.pe)", url_principal=recurso.url, peticiones=peticiones,
        **campos_http(rd), n_registros=analisis["n_filas"], esquema=esquema,
        registro_mas_reciente=fecha_max.isoformat() if fecha_max else None,
        antiguedad_dias=antiguedad_dias(fecha_max, ctx.ahora_utc),
        veredicto="APTA",
        motivo=(f"CSV descargado ({rd.tamano_bytes} bytes, {analisis['n_filas']} filas). Capa histórica estática "
                f"(título del dataset: '{paquete.title}'); se usa como base histórica, no como feed. "
                "La API package_search no existe; el acceso es por package_list/package_show."),
        detalles=detalles, errores=errores,
    )
