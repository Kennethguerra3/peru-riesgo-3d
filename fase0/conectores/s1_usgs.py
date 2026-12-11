"""S1 · USGS FDSN Event API (sismos en la caja de Perú, últimos 30 días)."""
from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import ValidationError

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente, UsgsConteo
from parsers import esquema_usgs, parse_usgs_geojson, resumir_usgs

BASE = "https://earthquake.usgs.gov/fdsnws/event/1"
CAJA = {"minlatitude": -18.5, "maxlatitude": 0, "minlongitude": -82, "maxlongitude": -68}


def validar(ctx: Contexto) -> ResultadoFuente:
    inicio = (ctx.ahora_utc - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S")
    params = {"format": "geojson", **CAJA, "orderby": "time", "starttime": inicio}
    errores: list[str] = []
    detalles: dict = {"starttime": inicio}
    with crear_cliente() as c:
        r = pedir(c, f"{BASE}/query", params=params)
        rc = pedir(c, f"{BASE}/count", params={k: v for k, v in params.items() if k != "orderby"})
    base = dict(id="S1", nombre="USGS FDSN Event API", url_principal=r.url,
                peticiones=[r.resumen(), rc.resumen()], **campos_http(r))

    if not r.ok:
        return ResultadoFuente(**base, veredicto="DESCARTADA", motivo=f"La consulta principal falló: {r.error}", errores=[r.error or ""])

    data = r.json()
    esquema = esquema_usgs(data)
    try:
        fc = parse_usgs_geojson(data)
    except ValidationError as e:
        esquema.errores_validacion = [str(x) for x in e.errors()[:20]]
        return ResultadoFuente(**base, esquema=esquema, veredicto="DESCARTADA",
                               motivo="El GeoJSON no cumple el modelo esperado", errores=[str(e)[:2000]])
    resumen = resumir_usgs(fc)
    detalles["resumen"] = resumen
    detalles["metadata"] = {k: data["metadata"].get(k) for k in ("generated", "title", "status", "api", "count")}

    conteo = None
    if rc.ok:
        try:
            conteo = UsgsConteo.model_validate(rc.json())
            detalles["count_endpoint"] = conteo.model_dump()
        except (ValueError, ValidationError) as e:
            errores.append(f"count: respuesta no esperada: {e}")
            detalles["count_endpoint_texto"] = rc.texto()[:300]
    else:
        errores.append(f"count falló: {rc.error}")

    if ctx.guardar_fixtures:
        fragmento = {**data, "features": data["features"][:3]}
        fragmento["_nota_fixture"] = "Fragmento real: solo los 3 primeros features de la respuesta."
        ctx.fixture("usgs_query_fragmento.json", fragmento)
        if rc.ok:
            ctx.fixture("usgs_count.json", rc.texto())

    mas_reciente = None
    if resumen.get("n_eventos"):
        mas_reciente = datetime.fromisoformat(resumen["mas_reciente"]["fecha_utc"])
    coincide = conteo is not None and conteo.count == len(fc.features)
    detalles["count_coincide_con_query"] = coincide
    veredicto = "APTA" if coincide else "APTA CON FALLBACK"
    motivo = (f"HTTP {r.status}, {len(fc.features)} eventos validados contra el modelo; "
              f"endpoint count={'%d' % conteo.count if conteo else 'no disponible'}.")
    if conteo is None:
        motivo += " El endpoint count no respondió como se esperaba."
    elif not coincide:
        motivo += " El endpoint count no coincide con query (puede deberse a un sismo nuevo entre ambas llamadas)."
    return ResultadoFuente(
        **base,
        n_registros=len(fc.features),
        esquema=esquema,
        registro_mas_reciente=mas_reciente.isoformat() if mas_reciente else None,
        antiguedad_dias=antiguedad_dias(mas_reciente, ctx.ahora_utc),
        veredicto=veredicto,
        motivo=motivo,
        detalles=detalles,
        errores=errores,
    )
