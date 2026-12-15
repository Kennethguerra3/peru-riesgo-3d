"""Sala situacional diaria de dengue del CDC MINSA en su versión Shiny (la usa S15).

Desde el 13/12/2026 `sala_diaria_dengue.html` solo redirige a esta aplicación, que entrega cada tabla con su
botón «Descargar» en Excel. La aplicación habla por SockJS: aquí se usa su transporte `xhr` (peticiones HTTP
normales) para pedir los dos botones de la pestaña Indicadores, departamentos y distritos, y la nota al pie
con la fecha de corte. No se pide ninguna otra tabla; ninguna de las dos trae filas por persona.
"""
from __future__ import annotations

import json
import random
import re
import string
import time
from dataclasses import dataclass

import httpx

from etl.common.errores import FuenteNoDisponible
from etl.fase0_puente import pedir

SALA_SHINY = "https://app7.dge.gob.pe/maps2/shiny_sala_diaria_web/"
MAX_EXCEL_BYTES = 5_000_000
ESPERA_SALIDAS_S = 90.0
ESPERA_PETICION_S = 45.0   # el servidor manda un latido cada 25 s si no tiene nada que entregar

BOTON_DEPARTAMENTOS, BOTON_DISTRITOS = "tab-dl_tbl_dep", "tab-dl_tbl_dis"
NOTA_DEPARTAMENTOS, NOTA_DISTRITOS = "tab-foot_tbl_dep", "tab-foot_tbl_dis"
ENFERMEDAD, AMBITO = "tab-ctx_enf", "tab-ctx_ambito"
SALIDAS = (BOTON_DEPARTAMENTOS, BOTON_DISTRITOS, NOTA_DEPARTAMENTOS, NOTA_DISTRITOS, ENFERMEDAD, AMBITO)

MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
         "setiembre": 9, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_RE_CORTE = re.compile(r"Hasta el\s+(\d{1,2})\s+de\s+([a-z]+)\s+del?\s+(\d{4})(?:\s+Hora de corte:\s*(\d{1,2}:\d{2}))?", re.I)
_RE_DESCARGA = re.compile(r"session/[0-9a-f]+/download/(tab-dl_tbl_(?:dep|dis))\?w=")


@dataclass(frozen=True)
class SalaShiny:
    corte: dict              # {"fecha": "AAAA-MM-DD", "hora": "HH:MM" o None}, como `fecha_corte` de la fase 0
    departamentos: bytes
    distritos: bytes


def corte_de_la_nota(nota: str) -> dict | None:
    """Fecha y hora de corte de la nota al pie («Hasta el 14 de diciembre del 2026  Hora de corte: 08:00»)."""
    m = _RE_CORTE.search(nota)
    mes = MESES.get(m.group(2).lower()) if m else None
    if not m or mes is None:
        return None
    return {"fecha": f"{m.group(3)}-{mes:02d}-{int(m.group(1)):02d}", "hora": m.group(4)}


def _azar(n: int) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def _entradas() -> dict:
    """Estado inicial que manda el navegador al abrir la sala en Indicadores, con dengue y todo el país."""
    url = httpx.URL(SALA_SHINY)
    datos = {"tab-sel_enf": "DENGUE", "tab-tabs_main": "Indicadores", "tab-pills_indicadores": "pill_dep",
             "tab-run:shiny.action": 0, "tab-sel_dep": "TODOS", "tab-sel_prov": "TODAS", "tab-sel_dist": "TODOS",
             "tab-sel_ambito": "DEP", ".clientdata_url_protocol": "https:", ".clientdata_url_hostname": url.host,
             ".clientdata_url_port": "", ".clientdata_url_pathname": url.path, ".clientdata_url_search": "?enf=dengue",
             ".clientdata_url_hash_initial": "", ".clientdata_url_hash": "", ".clientdata_singletons": "",
             ".clientdata_pixelratio": 1}
    datos.update({f".clientdata_output_{s}_hidden": False for s in SALIDAS})
    return datos


def _post(cliente: httpx.Client, url: str, cuerpo: str = "") -> str:
    try:
        r = cliente.post(url, content=cuerpo.encode(), headers={"Content-Type": "text/plain"}, timeout=ESPERA_PETICION_S)
    except httpx.HTTPError as e:
        raise FuenteNoDisponible(f"La sala nueva de dengue no respondió: {type(e).__name__}") from e
    if r.status_code not in (200, 204):
        raise FuenteNoDisponible(f"La sala nueva de dengue respondió HTTP {r.status_code}")
    return r.text.strip()


def _salidas(cliente: httpx.Client) -> dict[str, object] | str:
    """Valores de `SALIDAS` que entrega la sala, o un texto con el motivo si no los entrega."""
    sesion = f"{SALA_SHINY}__sockjs__/n={_azar(18)}/{random.randint(0, 999):03d}/{_azar(8)}"
    if _post(cliente, f"{sesion}/xhr") != "o":
        return "La sala nueva de dengue no abrió la sesión; no se escribió nada"
    inicio = json.dumps({"method": "init", "data": _entradas()})
    for n, mensaje in enumerate(("0|o|", f"0|m|{inicio}")):
        _post(cliente, f"{sesion}/xhr_send", json.dumps([f"{n:X}#{mensaje}"]))
    valores: dict[str, object] = {}
    limite = time.monotonic() + ESPERA_SALIDAS_S
    while time.monotonic() < limite:
        trama = _post(cliente, f"{sesion}/xhr")
        if trama == "h":
            continue
        try:
            mensajes = json.loads(trama[1:]) if trama.startswith("a") else None
            if mensajes is None:
                break   # la sala cerró la sesión («c[...]») o respondió otra cosa
            for mensaje in mensajes:
                if "|m|" in mensaje:
                    valores.update(json.loads(mensaje.split("|m|", 1)[1]).get("values") or {})
        except (ValueError, TypeError, AttributeError):
            return "La sala nueva de dengue respondió con un formato inesperado; no se escribió nada"
        if all(s in valores for s in SALIDAS):
            return valores
    faltan = ", ".join(s for s in SALIDAS if s not in valores)
    return f"La sala nueva de dengue no entregó: {faltan}; no se escribió nada"


def _excel(cliente: httpx.Client, boton: str, ruta: object) -> bytes | None:
    """El Excel del botón; None si la dirección no es la de ese botón."""
    m = _RE_DESCARGA.fullmatch(str(ruta))
    if not m or m.group(1) != boton:
        return None
    r = pedir(cliente, SALA_SHINY + m.group(0), max_bytes_memoria=MAX_EXCEL_BYTES)
    if not r.ok:
        raise FuenteNoDisponible(f"La sala nueva de dengue no entregó el Excel de {boton}: {r.error}")
    return r.contenido


def leer_sala(cliente: httpx.Client) -> SalaShiny | str:
    """Corte y Excel de departamentos y distritos, o un texto con el motivo si la sala vino vacía o cambió.

    Sube `FuenteNoDisponible` si no responde. Comprueba que lo entregado sea dengue de todo el Perú y que las
    dos tablas tengan el mismo corte: sin eso no se usa nada.
    """
    valores = _salidas(cliente)
    if isinstance(valores, str):
        return valores
    contexto = f"{valores[ENFERMEDAD]} {valores[AMBITO]}".lower()
    if "dengue" not in contexto or "perú" not in contexto:
        return "La sala nueva no mostró dengue de todo el Perú; no se escribió nada"
    cortes = [corte_de_la_nota(str(valores[n])) for n in (NOTA_DEPARTAMENTOS, NOTA_DISTRITOS)]
    if cortes[0] is None or cortes[0] != cortes[1]:
        return "La sala nueva de dengue no trae la misma fecha de corte en sus dos tablas; no se escribió nada"
    excels = [_excel(cliente, b, valores[b]) for b in (BOTON_DEPARTAMENTOS, BOTON_DISTRITOS)]
    if None in excels:
        return "La sala nueva de dengue cambió la dirección de sus descargas; no se escribió nada"
    return SalaShiny(cortes[0], *excels)
