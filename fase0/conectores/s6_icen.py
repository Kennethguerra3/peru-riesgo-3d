"""S6 · ICEN (Índice Costero El Niño) publicado por el IGP."""
from __future__ import annotations

from datetime import datetime, timezone

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import Esquema, ResultadoFuente
from parsers import parse_indice_texto

URL_HTTP = "http://met.igp.gob.pe/datos/ICEN.txt"
URL_HTTPS = "https://met.igp.gob.pe/datos/ICEN.txt"


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    with crear_cliente() as c:
        rs = pedir(c, URL_HTTPS)
        rh = pedir(c, URL_HTTP)
    peticiones += [rs.resumen(), rh.resumen()]
    detalles["https"] = {"status": rs.status, "error": rs.error, "ssl_valido": rs.ssl_valido}
    detalles["http"] = {"status": rh.status, "error": rh.error}
    principal = rs if rs.ok else rh
    if not principal.ok:
        return ResultadoFuente(id="S6", nombre="ICEN (IGP)", url_principal=URL_HTTP, peticiones=peticiones,
                               **campos_http(principal), veredicto="APTA CON FALLBACK",
                               motivo="Ni HTTP ni HTTPS respondieron. Fallback: S7 (RONI/Rnino34 de NOAA) y carga manual del ICEN desde el comunicado ENFEN.",
                               detalles=detalles, errores=[rs.error or "", rh.error or ""])
    texto = principal.texto()
    detalles["codificacion"] = principal.codificacion_detectada()
    res = parse_indice_texto(texto)
    regs = res["registros"]
    detalles.update(formato=res["formato"], encabezado=res["encabezado"], lineas_descartadas=res["lineas_descartadas"][:10])
    detalles["comentarios_cabecera"] = [l for l in texto.splitlines() if l.startswith("%")][:10]
    if ctx.guardar_fixtures:
        lineas = texto.splitlines()
        cab = [l for l in lineas if l.startswith("%")]
        datos = [l for l in lineas if l.strip() and not l.startswith("%")]
        ctx.fixture("icen_fragmento.txt", "\n".join(cab + datos[:12] + datos[-12:]) + "\n")
    if not regs:
        return ResultadoFuente(id="S6", nombre="ICEN (IGP)", url_principal=principal.url, peticiones=peticiones,
                               **campos_http(principal), veredicto="APTA CON FALLBACK", detalles=detalles,
                               motivo="Respondió, pero no se pudieron parsear registros. Fallback: S7.")
    ult = regs[-1]
    detalles["ultimo"] = ult.model_dump()
    detalles["primero"] = regs[0].model_dump()
    fecha = datetime(ult.anio, ult.mes or 1, 1, tzinfo=timezone.utc)
    motivo_base = f"{len(regs)} registros mensuales; último {ult.anio}-{ult.mes:02d} = {ult.valor}."
    if rs.ok:
        veredicto, motivo = "APTA", f"HTTPS OK. {motivo_base}"
    else:
        veredicto = "APTA CON FALLBACK"
        motivo = (f"Solo responde por HTTP (sin TLS); HTTPS falló: {rs.error}. {motivo_base} "
                  "Fallback: S7 (NOAA) y carga manual desde el comunicado ENFEN.")
    return ResultadoFuente(
        id="S6", nombre="ICEN (IGP)", url_principal=principal.url, peticiones=peticiones, **campos_http(principal),
        n_registros=len(regs), esquema=Esquema(esperado=["anio", "mes", "icen"], detectado=["yy", "mm", "ICEN"]),
        registro_mas_reciente=fecha.date().isoformat(), antiguedad_dias=antiguedad_dias(fecha, ctx.ahora_utc),
        veredicto=veredicto, motivo=motivo, detalles=detalles, errores=errores,
    )
