"""S12 (WeatherAPI) y S14 (OpenWeather) · pronóstico de lluvia por punto -> `fact_pronostico_lluvia`.

Cada fuente tiene su propio paso. Por cada punto se guarda una fila por hora (S12) o por paso de 3 horas
(S14) con la lluvia en mm y la probabilidad de lluvia en porcentaje (0 a 100).

- Cada lote lleva un `al_escribir` que borra, de ese punto y esa fuente, las horas que la descarga actual ya
  no trae: el pronóstico vigente se reemplaza y repetir la corrida escribe y borra 0 filas.
- Si la descarga falla, viene vacía o con otro formato, el lote queda sin filas y no se borra nada.
- Límite de caché de WeatherAPI: su pronóstico no puede conservarse más de 24 horas. `extraer_weatherapi`
  borra al empezar, en cada corrida, las filas de S12 extraídas hace más de 24 horas, aunque después la
  descarga falle o venga vacía (`al_escribir` no sirve para eso: solo se llama si el lote trae filas). Ese
  borrado se cuenta en `escrituras_d1` porque corre dentro del paso. S14 no tiene ese límite.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Callable

from etl.common.config import secreto
from etl.common.contexto import Contexto
from etl.common.descarga import MB, ErrorDescarga, descargar, es_fallo_de_red
from etl.common.errores import FuenteNoDisponible
from etl.common.logs import limpiar_texto
from etl.common.lote import Lote
from etl.fase0_puente import BASE_OPENWEATHER, BASE_WEATHERAPI, PUNTOS_PRONOSTICO, resumir_forecast5, resumir_pronostico
from etl.load.d1 import MAX_PARAMETROS, BaseD1
from etl.registro import texto_utc

TABLA = "fact_pronostico_lluvia"
CLAVE = ["fuente", "punto", "fecha_hora_utc"]
SIN_COMPARAR = ("actualizado_utc", "extraido_utc")
HORAS_CACHE_S12 = 24
MAX_BYTES = 5 * MB
# Lo que pueden lanzar las funciones de la Fase 0 con una respuesta de formato raro (incluida una época fuera de rango).
ERRORES_FORMATO = (AttributeError, TypeError, KeyError, ValueError, OverflowError, OSError)
AVISO_FORMATO = "respuesta vacía o con un formato inesperado; no se escribió nada"


def _numero(valor) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        return None
    return float(valor)


def _hora_utc(epoch) -> str | None:
    if isinstance(epoch, bool) or not isinstance(epoch, int):
        return None
    try:
        return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):  # una época fuera de rango no es una hora legible
        return None


def _filas_weatherapi(data, punto: str, extraido: str) -> list[dict]:
    """Una fila por hora de los 3 días de pronóstico. Sin las claves esperadas devuelve []."""
    try:
        resumen = resumir_pronostico(data)
        if resumen["pais"] != "Peru" or resumen["n_dias"] == 0 or resumen["faltan_hora"]:
            return []
        horas = [h for d in data["forecast"]["forecastday"] for h in d["hour"]]
    except ERRORES_FORMATO:
        return []
    filas: dict[str, dict] = {}
    for h in horas:
        hora = _hora_utc(h.get("time_epoch")) if isinstance(h, dict) else None
        if hora:
            filas[hora] = {"fuente": "S12", "punto": punto, "fecha_hora_utc": hora, "precip_mm": _numero(h.get("precip_mm")),
                           "prob_lluvia": _numero(h.get("chance_of_rain")), "extraido_utc": extraido}
    return list(filas.values())


def _filas_openweather(data, punto: str, extraido: str) -> list[dict]:
    """Una fila por paso de 3 h. Sin lluvia la API no trae `rain`: se guarda 0 mm. `pop` (0 a 1) pasa a porcentaje."""
    try:
        resumen = resumir_forecast5(data)
        if resumen["pais"] != "PE" or resumen["n_pasos"] == 0:
            return []
        pasos = list(data["list"])
    except ERRORES_FORMATO:
        return []
    filas: dict[str, dict] = {}
    for p in pasos:
        hora = _hora_utc(p.get("dt")) if isinstance(p, dict) else None
        if not hora:
            continue
        rain = p.get("rain") or {}
        lluvia = rain.get("3h", 0.0) if isinstance(rain, dict) else None
        pop = _numero(p.get("pop"))
        filas[hora] = {"fuente": "S14", "punto": punto, "fecha_hora_utc": hora, "precip_mm": _numero(lluvia),
                       "prob_lluvia": None if pop is None else round(pop * 100, 1), "extraido_utc": extraido}
    return list(filas.values())


def _borrar_ausentes(d1: BaseD1, fuente: str, punto: str, horas_actuales: set[str]) -> None:
    """Borra de la fuente y el punto las horas que la descarga actual ya no trae (en grupos que respetan el límite de parámetros)."""
    existentes = d1.consultar(f"SELECT fecha_hora_utc FROM {TABLA} WHERE fuente = ? AND punto = ?", [fuente, punto]).filas
    sobran = [f["fecha_hora_utc"] for f in existentes if f["fecha_hora_utc"] not in horas_actuales]
    por_grupo = MAX_PARAMETROS - 2
    for i in range(0, len(sobran), por_grupo):
        grupo = sobran[i:i + por_grupo]
        marcas = ", ".join("?" for _ in grupo)
        d1.consultar(f"DELETE FROM {TABLA} WHERE fuente = ? AND punto = ? AND fecha_hora_utc IN ({marcas})", [fuente, punto, *grupo])


def _lote(fuente: str, punto: str, filas: list[dict], ahora: datetime, aviso: str | None) -> Lote:
    horas = {f["fecha_hora_utc"] for f in filas}
    return Lote(fuente, TABLA, CLAVE, filas, fecha_dato_utc=ahora if filas else None, columnas_sin_comparar=SIN_COMPARAR,
                aviso=aviso, al_escribir=lambda d1: _borrar_ausentes(d1, fuente, punto, horas))


def _por_punto(ctx: Contexto, fuente: str, variable: str, url: str, params: Callable[[str, float, float], dict],
               filas_de: Callable[[object, str, str], list[dict]]) -> list[Lote]:
    """Un lote por punto. Si ningún punto respondió, `FuenteNoDisponible`; si alguno falla, los demás siguen."""
    clave = secreto(variable)
    if not clave:
        raise FuenteNoDisponible(f"Falta la variable de entorno {variable}")
    extraido = texto_utc(ctx.ahora_utc)
    lotes, respondio = [], False
    errores: list[str] = []
    for punto, (lat, lon) in PUNTOS_PRONOSTICO.items():
        try:
            resp = descargar(ctx.cliente, url, params=params(clave, lat, lon), max_bytes=MAX_BYTES)
        except ErrorDescarga as exc:
            error = limpiar_texto(f"{punto}: {exc}")
            errores.append(error)
            lotes.append(Lote(fuente, TABLA, CLAVE, [], columnas_sin_comparar=SIN_COMPARAR, aviso=error))
            if exc.status in (401, 403) or es_fallo_de_red(exc):
                break  # clave inválida o sin activar, o red caída: no gastar más llamadas (cada intento tarda hasta 127 s)
            continue
        respondio = True
        try:
            data = json.loads(resp.texto())
        except ValueError:
            data = None
        filas = filas_de(data, punto, extraido)
        lotes.append(_lote(fuente, punto, filas, ctx.ahora_utc, None if filas else f"{punto}: {AVISO_FORMATO}"))
    if not respondio:
        raise FuenteNoDisponible("; ".join(errores))
    return lotes


def _purgar_s12_vencido(ctx: Contexto) -> None:
    """Borra el pronóstico de S12 extraído hace más de 24 horas (o sin fecha de extracción)."""
    corte = texto_utc(ctx.ahora_utc - timedelta(hours=HORAS_CACHE_S12))
    ctx.d1.consultar(f"DELETE FROM {TABLA} WHERE fuente = ? AND (extraido_utc IS NULL OR extraido_utc < ?)", ["S12", corte])


def extraer_weatherapi(ctx: Contexto) -> list[Lote]:
    """S12: 3 días por hora en cada punto. Antes de descargar aplica el límite de caché de 24 horas."""
    _purgar_s12_vencido(ctx)
    return _por_punto(
        ctx, "S12", "WEATHERAPI_KEY", f"{BASE_WEATHERAPI}/forecast.json",
        lambda clave, lat, lon: {"key": clave, "q": f"{lat},{lon}", "days": 3, "alerts": "no", "aqi": "no"},
        _filas_weatherapi)


def extraer_openweather(ctx: Contexto) -> list[Lote]:
    """S14: 5 días cada 3 horas en cada punto (respaldo de S12)."""
    return _por_punto(
        ctx, "S14", "OPENWEATHER_KEY", f"{BASE_OPENWEATHER}/forecast",
        lambda clave, lat, lon: {"lat": lat, "lon": lon, "appid": clave, "units": "metric"},
        _filas_openweather)
