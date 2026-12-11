"""S7 · NOAA CPC: RONI (trimestral móvil) y Rnino34 (mensual)."""
from __future__ import annotations

from datetime import datetime, timezone

from conectores.base import Contexto, antiguedad_dias, campos_http
from http_util import crear_cliente, pedir
from models import Esquema, ResultadoFuente
from parsers import mes_de_temporada, parse_indice_texto

URLS = {
    "RONI": "https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt",
    "Rnino34": "https://www.cpc.ncep.noaa.gov/data/indices/Rnino34.ascii.txt",
}


def validar(ctx: Contexto) -> ResultadoFuente:
    peticiones, errores, detalles = [], [], {}
    respuestas = {}
    with crear_cliente() as c:
        for nombre, url in URLS.items():
            respuestas[nombre] = pedir(c, url)
            peticiones.append(respuestas[nombre].resumen())
    fechas = []
    total = 0
    for nombre, r in respuestas.items():
        if not r.ok:
            errores.append(f"{nombre}: {r.error}")
            detalles[nombre] = {"status": r.status, "error": r.error}
            continue
        texto = r.texto()
        res = parse_indice_texto(texto)
        regs = res["registros"]
        ult = regs[-1] if regs else None
        detalles[nombre] = {"status": r.status, "formato": res["formato"], "encabezado": res["encabezado"],
                            "n_filas": len(regs), "lineas_descartadas": res["lineas_descartadas"][:10],
                            "primero": regs[0].model_dump() if regs else None,
                            "ultimo": ult.model_dump() if ult else None}
        total += len(regs)
        if ult:
            mes = ult.mes if ult.mes is not None else mes_de_temporada(ult.temporada)
            fechas.append(datetime(ult.anio, mes, 1, tzinfo=timezone.utc))
        if ctx.guardar_fixtures:
            lineas = [l for l in texto.splitlines() if l.strip()]
            ctx.fixture(f"noaa_{nombre.lower()}_fragmento.txt", "\n".join(lineas[:13] + lineas[-12:]) + "\n")
    r_roni = respuestas["RONI"]
    ok_roni = r_roni.ok and detalles.get("RONI", {}).get("n_filas", 0) > 0
    ok_n34 = respuestas["Rnino34"].ok and detalles.get("Rnino34", {}).get("n_filas", 0) > 0
    reciente = max(fechas) if fechas else None
    if ok_roni and ok_n34:
        veredicto, motivo = "APTA", (f"RONI ({detalles['RONI']['n_filas']} filas, formato {detalles['RONI']['formato']}) y "
                                     f"Rnino34 ({detalles['Rnino34']['n_filas']} filas, formato {detalles['Rnino34']['formato']}) parseados.")
    elif ok_roni or ok_n34:
        veredicto, motivo = "APTA CON FALLBACK", "Solo uno de los dos archivos respondió: " + "; ".join(errores)
    else:
        veredicto, motivo = "DESCARTADA", "Ninguno de los archivos respondió: " + "; ".join(errores)
    return ResultadoFuente(
        id="S7", nombre="NOAA CPC (RONI y Rnino34)", url_principal=URLS["RONI"], peticiones=peticiones, **campos_http(r_roni),
        n_registros=total, esquema=Esquema(esperado=["SEAS", "YR", "ANOM"],
                                          detectado=(detalles.get("RONI", {}).get("encabezado") or "").split()),
        registro_mas_reciente=reciente.date().isoformat() if reciente else None,
        antiguedad_dias=antiguedad_dias(reciente, ctx.ahora_utc), veredicto=veredicto, motivo=motivo,
        detalles=detalles, errores=errores,
    )
