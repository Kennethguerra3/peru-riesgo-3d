"""S16 · DHN (Marina de Guerra): tablero FEN-SAT con la temperatura del mar diaria.

https://www.naylamp.dhn.mil.pe/monitoreo/monitoreonino.php carga dos JSON propios:
- data/kpis_oceano.json: TSM y anomalía diarias de las regiones Niño 1+2 y Niño 3.4
  (Copernicus Marine OSTIA L4 NRT, procesado por la DHN).
- data/enfen_comunicados.json: copia de los comunicados ENFEN.
No envían CORS. Se exige que el último dato diario tenga a lo sumo MAX_DIAS de antigüedad:
un archivo que dejó de actualizarse no sirve como "dato del día".
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import ResultadoFuente

BASE = "https://www.naylamp.dhn.mil.pe/monitoreo/"
PAGINA = BASE + "monitoreonino.php"
KPIS = BASE + "data/kpis_oceano.json"
COMUNICADOS = BASE + "data/enfen_comunicados.json"
MAX_DIAS = 7
REGIONES = ("nino12", "nino34")
SERIES = ("tsm", "atsm")


def resumir_kpis(data: dict) -> dict:
    """Por región: número de días, primera y última fecha y último valor de cada serie."""
    salida = {"generado": data.get("generado"), "fuente": data.get("fuente"), "regiones": {}, "faltantes": []}
    regiones = data.get("regiones") or {}
    for reg in REGIONES:
        r = regiones.get(reg)
        if not isinstance(r, dict):
            salida["faltantes"].append(reg)
            continue
        info = {}
        for s in SERIES:
            serie = r.get(s)
            if not isinstance(serie, list) or not serie:
                salida["faltantes"].append(f"{reg}.{s}")
                continue
            fechas = sorted(p["fecha"] for p in serie if isinstance(p, dict) and p.get("fecha"))
            ult = max((p for p in serie if isinstance(p, dict) and p.get("fecha")), key=lambda p: p["fecha"])
            info[s] = {"n": len(serie), "desde": fechas[0], "hasta": fechas[-1], "ultimo": ult.get("valor")}
        salida["regiones"][reg] = info
    return salida


def ultima_fecha(resumen: dict) -> str | None:
    fechas = [s["hasta"] for r in resumen["regiones"].values() for s in r.values()]
    return max(fechas) if fechas else None


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    nombre = "DHN · FEN-SAT (temperatura del mar diaria)"
    with crear_cliente() as c:
        rk = pedir(c, KPIS)
        rc = pedir(c, COMUNICADOS)
    peticiones += [rk.resumen(), rc.resumen()]
    detalles["cors"] = rk.headers.get("access-control-allow-origin")
    detalles["last_modified"] = {"kpis": rk.headers.get("last-modified"), "comunicados": rc.headers.get("last-modified")}
    comun = dict(id="S16", nombre=nombre, url_principal=KPIS, peticiones=peticiones, **campos_http(rk))
    if not rk.ok:
        return ResultadoFuente(**comun, veredicto="MANUAL", detalles=detalles,
                               motivo=f"kpis_oceano.json no respondió: {rk.error}. Fallback: S6 (ICEN mensual).")
    try:
        data = rk.json()
        resumen = resumir_kpis(data)
    except (json.JSONDecodeError, AttributeError, KeyError, TypeError) as e:
        return ResultadoFuente(**comun, veredicto="MANUAL", detalles=detalles,
                               motivo=f"Cambió el formato de kpis_oceano.json: {e}. Fallback: S6 (ICEN mensual).")
    detalles["kpis"] = resumen
    if rc.ok:
        try:
            com = rc.json().get("comunicados") or []
            detalles["comunicados"] = {"n": len(com), "ultimo": {k: com[0].get(k) for k in ("numero", "fecha", "estadoLabel")} if com else None}
        except (json.JSONDecodeError, AttributeError) as e:
            errores.append(f"enfen_comunicados.json: {e}")
    else:
        errores.append(f"enfen_comunicados.json: {rc.error}")
    if ctx.guardar_fixtures:
        recorte = {"generado": data.get("generado"), "fuente": data.get("fuente"), "regiones": {
            reg: {s: (data["regiones"][reg].get(s) or [])[-5:] for s in SERIES}
            for reg in REGIONES if reg in (data.get("regiones") or {})}}
        ctx.fixture("dhn_kpis_fragmento.json", recorte)
    fecha = ultima_fecha(resumen)
    fdt = datetime.fromisoformat(fecha).replace(tzinfo=timezone.utc) if fecha else None
    edad = antiguedad_dias(fdt, ctx.ahora_utc)
    comun.update(n_registros=sum(s["n"] for r in resumen["regiones"].values() for s in r.values()),
                 registro_mas_reciente=fecha, antiguedad_dias=edad, detalles=detalles, errores=errores)
    if resumen["faltantes"]:
        return ResultadoFuente(**comun, veredicto="MANUAL",
                               motivo=f"Faltan series {resumen['faltantes']}. Fallback: S6 (ICEN mensual).")
    if edad is None or edad > MAX_DIAS:
        return ResultadoFuente(**comun, veredicto="MANUAL",
                               motivo=(f"Los datos responden, pero el último día es {fecha} ({edad} días): el archivo no se "
                                       f"actualiza (límite {MAX_DIAS} días). No sirve como dato del día; fallback S6 (ICEN) "
                                       "o leer OSTIA directamente (requiere cuenta de Copernicus Marine)."))
    return ResultadoFuente(**comun, veredicto="APTA CON FALLBACK",
                           motivo=(f"TSM diaria Niño 1+2 y 3.4 hasta {fecha} ({edad} días). Archivos propios de la DHN, "
                                   "sin API documentada: fallback S6 (ICEN mensual)."))
