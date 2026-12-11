"""S14 · OpenWeatherMap: pronóstico de 5 días cada 3 h (plan gratuito), respaldo de S12.

Clave: variable OPENWEATHER_KEY (entorno o HKCU\\Environment). Va en la URL (parámetro appid):
solo la usa el ETL. Licencia ODbL con atribución obligatoria ("Weather data provided by
OpenWeather", enlace y logo). Las alertas necesitan la suscripción One Call y Perú no figura
entre sus emisores, así que aquí solo se comprueba si One Call responde, sin depender de ello.
Las claves nuevas pueden tardar hasta unas horas en activarse (HTTP 401 mientras tanto).
"""
from __future__ import annotations

from datetime import datetime, timezone

from conectores.base import Contexto, campos_http, leer_clave, quitar_secreto
from conectores.s12_weatherapi import PUNTOS
from http_util import crear_cliente, pedir
from models import ResultadoFuente

BASE = "https://api.openweathermap.org/data/2.5"
ONECALL = "https://api.openweathermap.org/data/3.0/onecall"
NOMBRE = "OpenWeatherMap · Pronóstico 5 días / 3 h (plan gratuito)"


def resumir_forecast5(data: dict) -> dict:
    lista = data.get("list") or []
    ciudad = data.get("city") or {}
    con_lluvia = [x for x in lista if (x.get("rain") or {}).get("3h") is not None]
    dts = [x.get("dt") for x in lista if isinstance(x.get("dt"), int)]
    return {
        "pais": ciudad.get("country"),
        "ciudad": ciudad.get("name"),
        "n_pasos": len(lista),
        "pasos_con_lluvia": len(con_lluvia),
        "lluvia_mm_total": round(sum(x["rain"]["3h"] for x in con_lluvia), 2),
        "sin_pop": sum(1 for x in lista if "pop" not in x),
        "desde_utc": datetime.fromtimestamp(min(dts), timezone.utc).isoformat() if dts else None,
        "hasta_utc": datetime.fromtimestamp(max(dts), timezone.utc).isoformat() if dts else None,
    }


def validar(ctx: Contexto) -> ResultadoFuente:
    clave = leer_clave("OPENWEATHER_KEY")
    if not clave:
        return ResultadoFuente(id="S14", nombre=NOMBRE, url_principal=BASE, veredicto="MANUAL",
                               motivo="Falta la clave OPENWEATHER_KEY (entorno o registro de Windows).")
    peticiones, errores, detalles = [], [], {"puntos": {}}
    primera = None
    with crear_cliente() as c:
        for nombre, (lat, lon) in PUNTOS.items():
            r = pedir(c, f"{BASE}/forecast", params={"lat": lat, "lon": lon, "appid": clave, "units": "metric"})
            peticiones.append(r.resumen())
            primera = primera or r
            if not r.ok:
                errores.append(f"{nombre}: {r.error} {r.texto()[:300]}")
                if r.status == 401:
                    break  # clave no activa: no gastar más llamadas
                continue
            data = r.json()
            detalles["puntos"][nombre] = resumir_forecast5(data)
            if ctx.guardar_fixtures and nombre == "Piura":
                ctx.fixture("openweather_forecast5_fragmento.json",
                            {"cod": data.get("cod"), "cnt": data.get("cnt"), "city": data.get("city"), "list": data.get("list", [])[:4]})
        if detalles["puntos"]:
            lat, lon = PUNTOS["Lima"]
            ro = pedir(c, ONECALL, params={"lat": lat, "lon": lon, "appid": clave, "exclude": "minutely,hourly,daily"})
            peticiones.append(ro.resumen())
            detalles["onecall_3"] = {"status": ro.status,
                                     "nota": "Suscripción One Call activa" if ro.ok else "Sin suscripción One Call (esperado en el plan gratis)"}
    puntos = detalles["puntos"]
    problemas = []
    if len(puntos) != len(PUNTOS):
        problemas.append(f"respondieron {len(puntos)} de {len(PUNTOS)} puntos")
    for n, p in puntos.items():
        if p["pais"] != "PE":
            problemas.append(f"{n}: país '{p['pais']}'")
        if p["n_pasos"] < 39:
            problemas.append(f"{n}: {p['n_pasos']} pasos de 3 h")
        if p["sin_pop"]:
            problemas.append(f"{n}: {p['sin_pop']} pasos sin probabilidad de lluvia")
    comun = dict(id="S14", nombre=NOMBRE, url_principal=f"{BASE}/forecast", **campos_http(primera),
                 n_registros=sum(p["n_pasos"] for p in puntos.values()),
                 registro_mas_reciente=max((p["desde_utc"] for p in puntos.values() if p["desde_utc"]), default=None))
    if primera is not None and primera.status == 401:
        res = ResultadoFuente(**comun, peticiones=peticiones, detalles=detalles, errores=errores, veredicto="MANUAL",
                              motivo="La clave respondió 401: si es nueva, OpenWeather puede tardar unas horas en activarla. Repetir luego.")
    elif problemas:
        res = ResultadoFuente(**comun, peticiones=peticiones, detalles=detalles, errores=errores, veredicto="MANUAL",
                              motivo="OpenWeather respondió con problemas: " + "; ".join(problemas) + ".")
    else:
        res = ResultadoFuente(
            **comun, peticiones=peticiones, detalles=detalles, errores=errores, veredicto="APTA",
            motivo=(f"{len(puntos)} puntos de Perú con 5 días cada 3 h (lluvia en mm cuando la hay y probabilidad). "
                    "Licencia ODbL con atribución; sin alertas para Perú. Respaldo de S12."))
    return ResultadoFuente(**quitar_secreto(res.model_dump(), clave))
