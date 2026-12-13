"""Cargas únicas: `python -m etl.cargas_unicas --carga {esquema,ubigeo,catalogo,dengue_hist,igp_anio} [--anio AAAA]`.

- `esquema`: aplica el esquema y siembra las tablas de referencia (niveles de alerta, fuentes y calendario).
- `ubigeo`: carga `dim_ubigeo` desde los límites del INEI versionados en `etl/data/`.
- `catalogo`: carga el catálogo sísmico del IGP (S3) y lo consolida contra `fact_sismos` por años.
- `dengue_hist`: carga el histórico de dengue 2000-2025 agregado por año, semana y ubigeo (S15), en orden de año
  y hasta `MAX_ESCRITURAS_CORRIDA` escrituras por corrida; repetirla continúa donde quedó.
- `igp_anio --anio AAAA`: pide al IGP (S2) los sismos reportados del año dado y los consolida en `fact_sismos`
  (sin staging). Los registros sin hora UTC la toman de la hora local de Perú + 5 h. Repetirla no duplica.

- `verificar`: no escribe; corre `etl.verificar` (pares sísmicos duplicados, claves repetidas y últimas corridas).

Cada carga se registra en `etl_runs` con grupo `carga_unica`. Las cargas grandes respetan el cupo
diario de escrituras de D1: lo que no entre hoy queda para la siguiente corrida, sin duplicar. Con PostgreSQL
(`DATABASE_URL`) no hay cupo y cada carga va completa.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

from etl.common.config import secreto
from etl.common.contexto import Contexto, Extractor
from etl.common.logs import log_evento
from etl.common.lote import Lote
from etl.fase0_puente import crear_cliente
from etl.load.d1 import BaseD1, aplicar_esquema
from etl.load.fabrica import abrir_base, leer_variables, mensaje_faltantes
from etl.load.semillas import lotes_semillas
from etl.registro import texto_utc
from etl.run import ejecutar_grupo
from etl import verificar
from etl.sources import s2_igp, s3_catalogo, s15_dengue
from etl.sources.s11_limites import extraer_dim_ubigeo

GRUPO = "carga_unica"
# El plan gratis de D1 admite 100 000 filas escritas por día (cada índice cuenta como una escritura más);
# se deja margen para el resto de los grupos.
CUPO_DIARIO = 90_000
# Escrituras de D1 que una sola corrida de `dengue_hist` puede gastar (las siguientes corridas continúan).
MAX_ESCRITURAS_CORRIDA = 80_000


def cupo_del_dia(d1: BaseD1, ahora_utc: datetime) -> int | None:
    """Escrituras de D1 que aún caben hoy: el cupo diario menos las del día UTC de `ahora_utc` (`etl_runs.escrituras_d1`).

    Una base sin cupo diario (PostgreSQL, `con_cupo = False`) devuelve None: la carga va completa, sin aviso "parcial".
    """
    if not getattr(d1, "con_cupo", True):
        return None
    dia = datetime.strptime(texto_utc(ahora_utc)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    escritas = d1.consultar(
        "SELECT COALESCE(SUM(escrituras_d1), 0) AS total FROM etl_runs WHERE inicio_utc >= ? AND inicio_utc < ?",
        [texto_utc(dia), texto_utc(dia + timedelta(days=1))]).filas[0]["total"]
    return max(0, CUPO_DIARIO - int(escritas))


def _extraer_esquema(ctx: Contexto) -> list[Lote]:
    aplicar_esquema(ctx.d1)
    return lotes_semillas()


def _extraer_catalogo(ctx: Contexto) -> list[Lote]:
    return s3_catalogo.extraer(ctx, cupo_del_dia(ctx.d1, ctx.ahora_utc))


def _extraer_dengue_hist(ctx: Contexto) -> list[Lote]:
    """El tope es el menor entre el máximo por corrida y lo que queda del cupo del día, en escrituras de D1.

    Sin cupo (PostgreSQL) no hay tope.
    """
    cupo = cupo_del_dia(ctx.d1, ctx.ahora_utc)
    return s15_dengue.extraer_hist(ctx, None if cupo is None else min(MAX_ESCRITURAS_CORRIDA, cupo))


def _extraer_igp_anio(ctx: Contexto, anio: int | None = None) -> list[Lote]:
    if anio is None:
        raise ValueError("La carga igp_anio necesita --anio")
    return s2_igp.extraer_anio(ctx, anio)


# Cada carga es un paso (fuente, extractor) del ejecutor común de `etl.run`.
CARGAS: dict[str, tuple[str, Extractor]] = {
    "esquema": ("ESQUEMA", _extraer_esquema),
    "ubigeo": ("S11", extraer_dim_ubigeo),
    "catalogo": ("S3", _extraer_catalogo),
    "dengue_hist": ("dengue_hist", _extraer_dengue_hist),
    "igp_anio": (s2_igp.FUENTE_ANIO, _extraer_igp_anio),
}
# Cargas que reciben `--anio` (y que no corren sin él).
CARGAS_CON_ANIO = frozenset({"igp_anio"})
ANIO_MINIMO = 1960


# `verificar` solo lee D1: no es una carga con lotes ni se registra en `etl_runs`.
CARGA_VERIFICAR = "verificar"
OPCIONES_CARGA = [*CARGAS, CARGA_VERIFICAR]


def ejecutar_verificar(d1: BaseD1) -> int:
    """Imprime el informe de `etl.verificar` y devuelve su código de salida."""
    return verificar.ejecutar(d1)


def ejecutar_carga(carga: str, ctx: Contexto, anio: int | None = None) -> int:
    """Corre una carga única, la registra en `etl_runs` y devuelve el código de salida (0 o 1)."""
    fuente, extractor = CARGAS[carga]
    if carga in CARGAS_CON_ANIO:
        return ejecutar_grupo(GRUPO, ctx, [(fuente, lambda c: extractor(c, anio))])
    return ejecutar_grupo(GRUPO, ctx, [(fuente, extractor)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m etl.cargas_unicas", description="Ejecuta una carga única del ETL.")
    parser.add_argument("--carga", required=True, choices=OPCIONES_CARGA)
    parser.add_argument("--anio", type=int, help="Año a cargar (solo con --carga igp_anio).")
    args = parser.parse_args(argv)
    carga, anio = args.carga, args.anio
    if carga in CARGAS_CON_ANIO:
        if anio is None:
            parser.error(f"--carga {carga} necesita --anio")
        if not ANIO_MINIMO <= anio <= datetime.now(timezone.utc).year:
            parser.error(f"--anio debe estar entre {ANIO_MINIMO} y el año en curso")
    elif anio is not None:
        parser.error("--anio solo se usa con --carga " + ", ".join(sorted(CARGAS_CON_ANIO)))
    valores, faltan = leer_variables(secreto)
    if faltan:
        print(mensaje_faltantes(faltan), file=sys.stderr)
        return 2
    with crear_cliente() as cliente, abrir_base(valores, cliente) as d1:
        if carga == CARGA_VERIFICAR:
            return ejecutar_verificar(d1)
        try:
            aplicar_esquema(d1)
        except Exception as exc:
            log_evento("esquema_fallido", error=str(exc))
            return 1
        return ejecutar_carga(carga, Contexto(cliente=cliente, d1=d1, ahora_utc=datetime.now(timezone.utc)), anio)


if __name__ == "__main__":
    sys.exit(main())
