"""S12 · WeatherAPI.com: pronóstico de lluvia por punto (plan gratuito: 3 días, historial de 1 día).

Clave: variable WEATHERAPI_KEY (entorno o HKCU\\Environment). Va en la URL (parámetro key):
solo la usa el ETL, nunca el HTML ni el visual. Términos del plan gratis: atribución
obligatoria ("Powered by WeatherAPI.com"), caché de pronóstico ≤ 24 h y de condiciones
actuales ≤ 60 min; el historial puede guardarse.
"""
from __future__ import annotations

from datetime import timedelta

from conectores.base import Contexto, campos_http, leer_clave, quitar_secreto
from http_util import crear_cliente, pedir
from models import ResultadoFuente
from parsers import ZONA_LIMA

BASE = "https://api.weatherapi.com/v1"
# Puntos de prueba (capitales de departamento con exposición a lluvias por El Niño y Lima).
PUNTOS = {"Tumbes": (-3.5669, -80.4515), "Piura": (-5.1945, -80.6328), "Lima": (-12.0464, -77.0428), "Cusco": (-13.5320, -71.9675)}
CAMPOS_DIA = ["totalprecip_mm", "daily_chance_of_rain", "maxtemp_c", "mintemp_c", "maxwind_kph"]
CAMPOS_HORA = ["time_epoch", "precip_mm", "chance_of_rain", "temp_c", "wind_kph"]
NOMBRE = "WeatherAPI.com · Pronóstico de lluvia (plan gratuito)"


def resumir_pronostico(data: dict) -> dict:
    dias = (data.get("forecast") or {}).get("forecastday") or []
    loc = data.get("location") or {}
    return {
        "pais": loc.get("country"),
        "localidad": loc.get("name"),
        "region": loc.get("region"),
        "n_dias": len(dias),
        "horas_por_dia": [len(d.get("hour") or []) for d in dias],
        "faltan_dia": sorted({c for d in dias for c in CAMPOS_DIA if c not in (d.get("day") or {})}),
        "faltan_hora": sorted({c for d in dias for h in (d.get("hour") or []) for c in CAMPOS_HORA if c not in h}),
        "lluvia_mm_por_dia": {d.get("date"): (d.get("day") or {}).get("totalprecip_mm") for d in dias},
        "prob_lluvia_por_dia": {d.get("date"): (d.get("day") or {}).get("daily_chance_of_rain") for d in dias},
        "n_alertas": len(((data.get("alerts") or {}).get("alert")) or []),
        "actualizado": (data.get("current") or {}).get("last_updated"),
    }


def validar(ctx: Contexto) -> ResultadoFuente:
    clave = leer_clave("WEATHERAPI_KEY")
    if not clave:
        return ResultadoFuente(id="S12", nombre=NOMBRE, url_principal=BASE, veredicto="MANUAL",
                               motivo="Falta la clave WEATHERAPI_KEY (entorno o registro de Windows).")
    peticiones, errores, detalles = [], [], {"puntos": {}}
    primera = None
    with crear_cliente() as c:
        for nombre, (lat, lon) in PUNTOS.items():
            r = pedir(c, f"{BASE}/forecast.json", params={"key": clave, "q": f"{lat},{lon}", "days": 3, "alerts": "yes", "aqi": "no"})
            peticiones.append(r.resumen())
            primera = primera or r
            if not r.ok:
                errores.append(f"{nombre}: {r.error} {r.texto()[:300]}")
                continue
            data = r.json()
            detalles["puntos"][nombre] = resumir_pronostico(data)
            if ctx.guardar_fixtures and nombre == "Piura":
                dia0 = dict(data["forecast"]["forecastday"][0])
                dia0["hour"] = dia0.get("hour", [])[:3]
                ctx.fixture("weatherapi_forecast_fragmento.json",
                            {"location": data.get("location"), "current": data.get("current"),
                             "forecast": {"forecastday": [dia0]}, "alerts": data.get("alerts")})
        ayer = (ctx.ahora_utc.astimezone(ZONA_LIMA) - timedelta(days=1)).date().isoformat()
        lat, lon = PUNTOS["Piura"]
        rh = pedir(c, f"{BASE}/history.json", params={"key": clave, "q": f"{lat},{lon}", "dt": ayer})
        peticiones.append(rh.resumen())
        if rh.ok:
            dias = (rh.json().get("forecast") or {}).get("forecastday") or []
            detalles["historial_ayer_piura"] = {"fecha": ayer, "n_dias": len(dias),
                                                "lluvia_mm": (dias[0].get("day") or {}).get("totalprecip_mm") if dias else None}
        else:
            errores.append(f"Historial {ayer}: {rh.error} {rh.texto()[:300]}")
    detalles["cuota"] = {"plan_gratis": "100 000 llamadas/mes", "llamadas_esta_validacion": len(peticiones)}
    puntos = detalles["puntos"]
    problemas = []
    if len(puntos) != len(PUNTOS):
        problemas.append(f"respondieron {len(puntos)} de {len(PUNTOS)} puntos")
    for n, p in puntos.items():
        if p["pais"] != "Peru":
            problemas.append(f"{n}: país '{p['pais']}'")
        if p["n_dias"] < 3:
            problemas.append(f"{n}: {p['n_dias']} días de pronóstico")
        if p["faltan_dia"] or p["faltan_hora"]:
            problemas.append(f"{n}: faltan campos {p['faltan_dia'] + p['faltan_hora']}")
    comun = dict(id="S12", nombre=NOMBRE, url_principal=f"{BASE}/forecast.json", **campos_http(primera),
                 n_registros=sum(p["n_dias"] for p in puntos.values()),
                 registro_mas_reciente=max((p["actualizado"] for p in puntos.values() if p["actualizado"]), default=None))
    if problemas:
        res = ResultadoFuente(**comun, peticiones=peticiones, detalles=detalles, errores=errores, veredicto="MANUAL",
                              motivo="WeatherAPI respondió con problemas: " + "; ".join(problemas) + ".")
    else:
        alertas = sum(p["n_alertas"] for p in puntos.values())
        res = ResultadoFuente(
            **comun, peticiones=peticiones, detalles=detalles, errores=errores, veredicto="APTA",
            motivo=(f"{len(puntos)} puntos de Perú con 3 días de lluvia (mm y probabilidad) y 24 h por día; "
                    f"{alertas} alertas en los puntos probados. Condiciones: atribución visible, pronóstico en caché ≤ 24 h, "
                    "clave solo en el ETL."))
    # Defensa en profundidad: ningún texto del resultado puede llevar la clave.
    return ResultadoFuente(**quitar_secreto(res.model_dump(), clave))
