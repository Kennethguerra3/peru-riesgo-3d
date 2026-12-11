"""Transformaciones del dengue: nombres, cruce con `dim_ubigeo` y cuadre de totales.

Las tablas de la sala diaria y el CSV histórico traen nombres de departamento, provincia y distrito sin ubigeo
(a veces con asteriscos de nota al pie o con tildes). Aquí se limpian y se cruzan por nombre con `dim_ubigeo`.
"""
from __future__ import annotations

import re
import unicodedata

from etl.common.errores import DescuadreTotales

# La sala diaria separa Lima en cuatro DIRIS (Lima Metropolitana) y "Lima región" (el resto del departamento).
# Todas se cuentan como el departamento de Lima; Callao tiene su propia fila.
_RE_LIMA = re.compile(r"^(DIRIS LIMA( .+)?|LIMA REGION)$")
NOMBRE_LIMA = "LIMA"


def limpiar_nombre(texto: str) -> str:
    """Quita asteriscos, tildes y espacios dobles, y pasa a mayúsculas (la Ñ queda como N)."""
    sin_marcas = "".join(c for c in unicodedata.normalize("NFKD", str(texto).replace("*", ""))
                         if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sin_marcas).strip().upper()


class IndiceNombres:
    """Búsqueda de ubigeos por nombre sobre las filas de `dim_ubigeo`.

    Un nombre que coincide con más de un ubigeo no se resuelve (queda sin ubigeo): no se adivina.
    """

    def __init__(self, dim: list[dict]):
        self._departamentos: dict[str, str | None] = {}
        self._provincias: dict[tuple, str | None] = {}
        self._distritos: dict[tuple, str | None] = {}
        for fila in dim:
            dep = limpiar_nombre(fila.get("departamento") or "")
            prov = limpiar_nombre(fila.get("provincia") or "")
            dist = limpiar_nombre(fila.get("distrito") or "")
            nivel = fila.get("nivel")
            if nivel == "departamento":
                self._poner(self._departamentos, dep, fila["ubigeo"])
            elif nivel == "provincia":
                self._poner(self._provincias, (dep, prov), fila["ubigeo"])
            elif nivel == "distrito":
                self._poner(self._distritos, (dep, prov, dist), fila["ubigeo"])

    @staticmethod
    def _poner(tabla: dict, clave, ubigeo: str) -> None:
        tabla[clave] = ubigeo if clave not in tabla else None   # clave repetida: ambigua

    def ubigeo(self, dep: str, prov: str | None, dist: str | None) -> str | None:
        departamento = limpiar_nombre(dep or "")
        if _RE_LIMA.match(departamento):
            departamento = NOMBRE_LIMA
        provincia, distrito = limpiar_nombre(prov or ""), limpiar_nombre(dist or "")
        if not departamento:
            return None
        if not provincia:
            return None if distrito else self._departamentos.get(departamento)
        if not distrito:
            return self._provincias.get((departamento, provincia))
        return self._distritos.get((departamento, provincia, distrito))


def a_ubigeo(dep: str, prov: str | None, dist: str | None, dim: list[dict] | IndiceNombres) -> str | None:
    """Ubigeo del departamento, la provincia o el distrito con ese nombre, o None si no hay coincidencia única.

    Para muchas llamadas conviene pasar un `IndiceNombres` ya armado en lugar de la lista `dim`.
    """
    indice = dim if isinstance(dim, IndiceNombres) else IndiceNombres(dim)
    return indice.ubigeo(dep, prov, dist)


def cuadrar(filas: list[dict], fila_total: dict, columnas: tuple[str, ...]) -> None:
    """Lanza `DescuadreTotales` si la suma de alguna columna de `filas` no coincide con la fila TOTAL."""
    problemas = []
    for columna in columnas:
        suma = sum(f.get(columna) or 0 for f in filas)
        total = fila_total.get(columna)
        if total is None or suma != total:
            problemas.append(f"{columna}: suma {suma}, TOTAL {'ausente' if total is None else total}")
    if problemas:
        raise DescuadreTotales("La suma de las filas no coincide con la fila TOTAL (" + "; ".join(problemas) + ")")
