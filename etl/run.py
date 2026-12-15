"""Ejecutor de grupos de fuentes: `python -m etl.run --grupo <nombre>`."""
from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone

import httpx

from etl.common.config import secreto
from etl.common.contexto import Contexto, Extractor
from etl.common.errores import DescuadreTotales, FuenteNoDisponible
from etl.common.logs import limpiar_texto, log_evento
from etl.fase0_puente import crear_cliente
from etl.load.d1 import aplicar_esquema, upsert
from etl.load.fabrica import abrir_base, leer_variables, mensaje_faltantes
from etl.registro import actualizar_salud, purgar_etl_runs, registrar_corrida, texto_utc
from etl.sources import pronostico, s1_usgs, s2_igp, s4b_fondes, s6_icen, s7_noaa, s8_enfen, s13_senamhi, s15_dengue, s16_dhn, sismos
from etl.sources.s11_limites import extraer_dim_ubigeo

# Cada tarea siguiente registra aquí sus fuentes como (nombre de la fuente, extractor).
# Los pasos de un grupo corren en el orden de la lista.
GRUPOS: dict[str, list[tuple[str, Extractor]]] = {
    "sismos": [("S1", s1_usgs.extraer), ("S2", s2_igp.extraer), ("SISMOS", sismos.extraer)],
    "cada6h": [("S12", pronostico.extraer_weatherapi), ("S14", pronostico.extraer_openweather)],
    # SENAMHI no responde desde los servidores de GitHub (ConnectTimeout en todas las corridas del
    # 2026-12-11) y sí desde Railway: este grupo lo corre el servicio `senamhi` de Railway cada
    # 3 horas, no GitHub Actions. Conserva el nombre de cuando lo corría una PC (hasta el 14/12/2026).
    # S8 también va aquí: desde el N°18-2026 el estado de alerta solo está en el PDF que enlaza SENAMHI.
    # Si la API de ENFEN responde 403 con Cloudflare, S8 usa solo el PDF y no se intenta
    # pasar el desafío. Antes S8 corría en GitHub (grupo `cada12h`) y se quedaba en el N°17.
    "senamhi_pc": [("S13", s13_senamhi.extraer), ("S8", s8_enfen.extraer)],
    # RETENCION no es una fuente: borra las filas de `etl_runs` de más de 30 días.
    "diario": [("S6", s6_icen.extraer), ("S7", s7_noaa.extraer), ("S15", s15_dengue.extraer),
               ("S16", s16_dhn.extraer), ("RETENCION", purgar_etl_runs)],
    "semanal": [("S11", extraer_dim_ubigeo), ("S4b", s4b_fondes.extraer)],
}

MAX_ERROR = 500


def _texto_error(texto: str) -> str:
    """Oculta secretos y corta a 500 caracteres (primero se limpia, para no partir un secreto)."""
    return limpiar_texto(texto)[:MAX_ERROR]


def _ejecutar_paso(fuente: str, extractor: Extractor, ctx: Contexto) -> dict:
    """Corre un paso y devuelve el resultado: estado, filas, error, fecha del dato y código de salida."""
    res = {"estado": "ok", "leidas": 0, "escritas": 0, "error": None, "fecha": None, "codigo": 0, "escrituras_d1": 0}
    antes = getattr(ctx.d1, "escrituras_d1", 0)
    try:
        lotes = extractor(ctx)
        avisos = []
        fechas = []
        mantenimiento = False
        for lote in lotes:
            res["leidas"] += len(lote.filas)
            res["escritas"] += upsert(ctx.d1, lote)
            if lote.filas_borradas is not None:   # paso que solo borra (p. ej. RETENCION)
                mantenimiento = True
                res["escritas"] += lote.filas_borradas
            if lote.sin_novedad:   # la fuente respondió bien y no tiene registros nuevos
                mantenimiento = True
            if lote.filas and lote.al_escribir:
                lote.al_escribir(ctx.d1)
            if lote.aviso:
                avisos.append(lote.aviso)
            if lote.fecha_dato_utc:
                fechas.append(lote.fecha_dato_utc)
        if res["leidas"] == 0 and not mantenimiento:
            res["estado"] = "sin_datos"
        else:
            res["fecha"] = max(fechas, key=lambda f: f if f.tzinfo else f.replace(tzinfo=timezone.utc)) if fechas else None
        if avisos:
            res["error"] = _texto_error("; ".join(avisos))
    except (FuenteNoDisponible, httpx.HTTPError) as exc:  # FormatoCambiado y errores de red de la fuente
        # D1Rest y PgBase envuelven sus errores de red en ErrorD1, así que aquí solo llegan los de la fuente.
        res.update(estado="fallo_fuente", error=_texto_error(f"{type(exc).__name__}: {exc}"))
    except DescuadreTotales as exc:
        res.update(estado="descuadre", codigo=1, error=_texto_error(f"{type(exc).__name__}: {exc}"))
    except Exception as exc:  # ErrorD1 o fallo no previsto: esta fuente queda en rojo, las demás siguen
        res.update(estado="error", codigo=1, error=_texto_error(f"{type(exc).__name__}: {exc}"))
    res["escrituras_d1"] = getattr(ctx.d1, "escrituras_d1", 0) - antes
    return res


def ejecutar_grupo(grupo: str, ctx: Contexto, pasos: list[tuple[str, Extractor]] | None = None) -> int:
    """Corre los pasos del grupo, registra cada uno y devuelve el código de salida (0 o 1).

    `pasos` permite correr pasos propios con el nombre de grupo dado (así `cargas_unicas`
    registra sus cargas con grupo `carga_unica`); sin él se usan los de `GRUPOS[grupo]`.
    """
    codigo = 0
    for fuente, extractor in (GRUPOS[grupo] if pasos is None else pasos):
        run_id = str(uuid.uuid4())
        inicio = datetime.now(timezone.utc)
        res = _ejecutar_paso(fuente, extractor, ctx)
        fin = datetime.now(timezone.utc)
        codigo = max(codigo, res["codigo"])
        log_evento("paso", grupo=grupo, fuente=fuente, run_id=run_id, estado=res["estado"],
                   filas_leidas=res["leidas"], filas_escritas=res["escritas"], error=res["error"])
        try:
            registrar_corrida(ctx.d1, {
                "run_id": run_id, "grupo": grupo, "fuente": fuente,
                "inicio_utc": texto_utc(inicio), "fin_utc": texto_utc(fin),
                "filas_leidas": res["leidas"], "filas_escritas": res["escritas"],
                "estado": res["estado"], "error": res["error"],
                "escrituras_d1": res["escrituras_d1"],
            })
        except Exception as exc:
            codigo = 1
            log_evento("registro_corrida_fallido", tabla="etl_runs", fuente=fuente, error=str(exc))
        try:
            actualizar_salud(ctx.d1, fuente, res["estado"] == "ok", ctx.ahora_utc, res["fecha"], res["estado"])
        except Exception as exc:
            codigo = 1
            log_evento("registro_corrida_fallido", tabla="source_health", fuente=fuente, error=str(exc))
    return codigo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.run", description="Ejecuta un grupo de fuentes del ETL.")
    parser.add_argument("--grupo", required=True)
    grupo = parser.parse_args(argv).grupo
    if grupo not in GRUPOS:
        print(f"Grupo desconocido: {grupo}. Grupos válidos: {', '.join(GRUPOS)}", file=sys.stderr)
        return 2
    valores, faltan = leer_variables(secreto)
    if faltan:
        print(mensaje_faltantes(faltan), file=sys.stderr)
        return 2
    with crear_cliente() as cliente, abrir_base(valores, cliente) as d1:
        try:
            aplicar_esquema(d1)  # solo crea lo que falte; las semillas van por `cargas_unicas`
        except Exception as exc:
            log_evento("esquema_fallido", error=str(exc))
            return 1
        return ejecutar_grupo(grupo, Contexto(cliente=cliente, d1=d1, ahora_utc=datetime.now(timezone.utc)))


if __name__ == "__main__":
    sys.exit(main())
