"""Validador de fuentes públicas · Fase 0 (peru-riesgo-3d).

Uso:
    python fase0/validate_sources.py [--guardar-fixtures] [--solo S1,S7]

Ejecuta cada conector contra la fuente real, registra HTTP status, latencia, SSL,
Content-Type, tamaño, nº de registros, esquema, frescura y veredicto, y guarda
fase0/source_validation_report.json. No inventa datos: si una fuente falla,
se reporta el error real.
"""
from __future__ import annotations

import argparse
import json
import logging
import platform
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

DIR_BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR_BASE))

from conectores import (  # noqa: E402
    s1_usgs,
    s2_igp_censis,
    s3_catalogo_igp,
    s4_sigrid_arcgis,
    s4b_fondes,
    s5_sigrid_doc,
    s6_icen,
    s7_noaa,
    s8_enfen,
    s11_limites,
    s12_weatherapi,
    s13_senamhi_avisos,
    s14_openweather,
    s15_dengue,
    s16_dhn_fensat,
)
from conectores.base import Contexto  # noqa: E402
from http_util import MAX_REINTENTOS, TIMEOUT_S, USER_AGENT  # noqa: E402
from models import ResultadoFuente  # noqa: E402
from parsers import ZONA_LIMA  # noqa: E402

CONECTORES = {
    "S1": s1_usgs.validar,
    "S2": s2_igp_censis.validar,
    "S3": s3_catalogo_igp.validar,
    "S4": s4_sigrid_arcgis.validar,
    "S4b": s4b_fondes.validar,
    "S5": s5_sigrid_doc.validar,
    "S6": s6_icen.validar,
    "S7": s7_noaa.validar,
    "S8": s8_enfen.validar,
    "S11": s11_limites.validar,
    "S12": s12_weatherapi.validar,
    "S13": s13_senamhi_avisos.validar,
    "S14": s14_openweather.validar,
    "S15": s15_dengue.validar,
    "S16": s16_dhn_fensat.validar,
}
MAX_CONCURRENCIA = 3  # ≤ 4 según las reglas de cortesía

log = logging.getLogger("validador")


def ejecutar(id_fuente: str, ctx: Contexto) -> ResultadoFuente:
    log.info("=== Validando %s ===", id_fuente)
    try:
        res = CONECTORES[id_fuente](ctx)
    except Exception as e:  # noqa: BLE001 - un fallo del validador no debe tapar el resto
        log.exception("Error no controlado en %s", id_fuente)
        res = ResultadoFuente(id=id_fuente, nombre=id_fuente, url_principal="", veredicto="DESCARTADA",
                              motivo=f"Error no controlado del validador (revisar el código, no necesariamente la fuente): {type(e).__name__}: {e}",
                              errores=[traceback.format_exc()[-3000:]])
    log.info("=== %s: %s — %s", id_fuente, res.veredicto, res.motivo)
    return res


def criterio_salida(resultados: dict[str, ResultadoFuente]) -> dict:
    # S4 (SIGRID ArcGIS REST) exige token: la reemplaza S4b (PDF FONDES), que por ser un PDF
    # solo puede llegar a APTA CON FALLBACK (decisión de la persona, 11/12/2026).
    aceptados = {"S1": {"APTA"}, "S4b": {"APTA", "APTA CON FALLBACK"}, "S7": {"APTA"}}
    estado = {k: (resultados[k].veredicto if k in resultados else "NO EJECUTADA") for k in aceptados}
    cumple_aptas = all(estado[k] in aceptados[k] for k in aceptados)
    decisiones = {k: (resultados[k].veredicto if k in resultados else "NO EJECUTADA") for k in ("S2", "S6", "S8")}
    def documentada(k: str) -> bool:
        r = resultados.get(k)
        return r is not None and not r.motivo.startswith("Error no controlado")
    cumple_decisiones = all(documentada(k) for k in decisiones)
    return {
        "regla": "S1 y S7 en APTA, S4b en APTA o APTA CON FALLBACK; decisión documentada para S2, S6 y S8",
        "veredictos_requeridos": estado,
        "decisiones_documentadas": decisiones,
        "cumple": cumple_aptas and cumple_decisiones,
        "incumplimientos": [f"{k} = {v}" for k, v in estado.items() if v not in aceptados[k]],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Validación de fuentes públicas (Fase 0)")
    ap.add_argument("--guardar-fixtures", action="store_true", help="Guarda fragmentos reales en tests/fixtures/")
    ap.add_argument("--solo", help="Lista de fuentes separadas por coma (p. ej. S1,S7)")
    ap.add_argument("--salida", default=str(DIR_BASE / "source_validation_report.json"))
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])
    for nombre in ("httpx", "httpcore", "pdfminer"):
        logging.getLogger(nombre).setLevel(logging.WARNING)
    sys.stdout.reconfigure(encoding="utf-8")

    ctx = Contexto(dir_base=DIR_BASE, guardar_fixtures=args.guardar_fixtures)
    por_mayuscula = {k.upper(): k for k in CONECTORES}
    ids = [por_mayuscula.get(s.strip().upper(), s.strip()) for s in args.solo.split(",")] if args.solo else list(CONECTORES)
    inicio = datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=MAX_CONCURRENCIA) as pool:
        resultados = dict(zip(ids, pool.map(lambda i: ejecutar(i, ctx), ids)))
    fin = datetime.now(timezone.utc)

    informe = {
        "generado_utc": fin.isoformat(),
        "generado_lima": fin.astimezone(ZONA_LIMA).isoformat(),
        "duracion_s": round((fin - inicio).total_seconds(), 1),
        "entorno": {"python": platform.python_version(), "sistema": platform.platform(), "user_agent": USER_AGENT,
                    "timeout_s": TIMEOUT_S, "max_reintentos": MAX_REINTENTOS, "max_concurrencia": MAX_CONCURRENCIA},
        "criterio_salida": criterio_salida(resultados) if not args.solo else "no evaluado (ejecución parcial)",
        "fuentes": [resultados[i].model_dump(mode="json") for i in ids],
    }
    Path(args.salida).write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nResumen de veredictos:")
    for i in ids:
        r = resultados[i]
        print(f"  {i:4} {r.veredicto:18} status={r.status_http} registros={r.n_registros} reciente={r.registro_mas_reciente}")
    if isinstance(informe["criterio_salida"], dict):
        print(f"Criterio de salida cumplido: {informe['criterio_salida']['cumple']} {informe['criterio_salida']['incumplimientos']}")
    print(f"Informe: {args.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
