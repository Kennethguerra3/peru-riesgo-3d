"""Registro de corridas (`etl_runs`) y salud de las fuentes (`source_health`)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from etl.load.d1 import BaseD1, upsert
from etl.common.lote import Lote

# Días que se conservan las filas de `etl_runs` (las borra el paso RETENCION del grupo diario).
DIAS_RETENCION_RUNS = 30

# Días sin dato nuevo a partir de los cuales una fuente se marca como desactualizada.
# S8: ENFEN no publica a diario (entre comunicados pasaron 14 y 17 días) y puede pasar a ritmo mensual.
# S6: el ICEN de un mes es la media de tres meses centrada en él, así que sale cuando ya terminó el mes
# siguiente; el dato lleva fecha del día 1 y llega a tener unos 97 días antes del próximo (cálculo con el
# calendario de ERSST, no con fechas de publicación observadas en IGP). 105 días dejan unos 8 de margen
# sobre ese retraso; si IGP se salta un mes, el dato llega a unos 128. El 13/12/2026 el archivo seguía
# en septiembre (103 días): si octubre no sale antes del 15/12, S6 se marcará con razón.
# S1: el dato es la fecha del último sismo de USGS en el recuadro de Perú. Entre el 14/12/2025 y el
# 14/12/2026 hubo 70 tramos de más de 2 días sin sismos (32 de más de 3) y el más largo fue de 9,3 días;
# con 14 solo se marca si USGS deja de reportar de verdad.
UMBRAL_DIAS = {"S1": 14, "S16": 7, "S6": 105, "S7": 45, "S4b": 45, "S8": 35}
UMBRAL_POR_DEFECTO = 2
# Fuentes de carga única: su dato es histórico y no vence.
SIN_VENCIMIENTO = frozenset({"S3", "dengue_hist", "S2_anio"})


def _utc(fecha: datetime) -> datetime:
    """Una fecha sin zona se toma como UTC."""
    return fecha.replace(tzinfo=timezone.utc) if fecha.tzinfo is None else fecha.astimezone(timezone.utc)


def texto_utc(fecha: datetime) -> str:
    return _utc(fecha).strftime("%Y-%m-%dT%H:%M:%SZ")


def purgar_etl_runs(ctx) -> list[Lote]:
    """Paso RETENCION del grupo diario: borra las filas de `etl_runs` con `inicio_utc` de más de 30 días.

    Es una sola sentencia `DELETE`; sus escrituras las cuenta el ejecutor con el contador de la base. Devuelve
    un lote sin filas con `filas_borradas`, para que el paso quede en `ok` aunque no haya nada que borrar.
    """
    corte = texto_utc(ctx.ahora_utc - timedelta(days=DIAS_RETENCION_RUNS))
    borradas = ctx.d1.consultar("DELETE FROM etl_runs WHERE inicio_utc < ?", [corte]).cambios
    return [Lote("RETENCION", "etl_runs", ["run_id"], [], filas_borradas=borradas)]


def registrar_corrida(d1: BaseD1, run: dict) -> None:
    """Escribe una fila de `etl_runs` (una por paso de un grupo)."""
    upsert(d1, Lote("etl", "etl_runs", ["run_id"], [run], columnas_sin_comparar=()))


def actualizar_salud(d1: BaseD1, fuente: str, exito: bool, ahora_utc: datetime,
                     fecha_dato_utc: datetime | None, estado: str | None = None) -> None:
    """Actualiza `source_health` de la fuente.

    Sin éxito no se toca `ultimo_exito_utc`. Si no llega fecha de dato se conserva la anterior,
    y `desactualizada` se calcula con la fecha que quede guardada.
    """
    fecha_texto = texto_utc(fecha_dato_utc) if fecha_dato_utc else None
    if fecha_texto is None:
        previa = d1.consultar("SELECT fecha_ultimo_dato_utc FROM source_health WHERE fuente = ?", [fuente]).filas
        fecha_texto = previa[0]["fecha_ultimo_dato_utc"] if previa else None

    desactualizada = 0
    if fecha_texto and fuente not in SIN_VENCIMIENTO:
        fecha = datetime.strptime(fecha_texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        umbral = UMBRAL_DIAS.get(fuente, UMBRAL_POR_DEFECTO)
        desactualizada = int((_utc(ahora_utc) - fecha).total_seconds() > umbral * 86400)

    fila = {
        "fuente": fuente,
        "ultimo_intento_utc": texto_utc(ahora_utc),
        "estado": estado or ("ok" if exito else "fallo"),
        "fecha_ultimo_dato_utc": fecha_texto,
        "desactualizada": desactualizada,
    }
    if exito:
        fila["ultimo_exito_utc"] = texto_utc(ahora_utc)
    upsert(d1, Lote("etl", "source_health", ["fuente"], [fila], columnas_sin_comparar=()))
