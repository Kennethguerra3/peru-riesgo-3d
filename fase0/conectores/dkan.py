"""Acceso a la Plataforma Nacional de Datos Abiertos (DKAN sobre Drupal 7, API compatible con CKAN 3)."""
from __future__ import annotations

import re
import threading
from typing import Any

from pydantic import ValidationError

from http_util import Respuesta, pedir
from models import CkanPaquete

API = "https://www.datosabiertos.gob.pe/api/3/action"
_cache_lista: dict[str, Any] = {}
_candado = threading.Lock()


def package_search(c, q: str) -> Respuesta:
    return pedir(c, f"{API}/package_search", params={"q": q})


def package_list(c) -> tuple[Respuesta | None, list[str]]:
    """Lista de nombres de datasets (se reutiliza entre S3 y S11 en la misma ejecución)."""
    with _candado:
        if "nombres" in _cache_lista:
            return _cache_lista["resp"], _cache_lista["nombres"]
        r = pedir(c, f"{API}/package_list")
        nombres: list[str] = []
        if r.ok:
            try:
                nombres = r.json().get("result") or []
            except ValueError:
                nombres = []
        _cache_lista.update(resp=r, nombres=nombres)
        return r, nombres


def package_show(c, nombre: str) -> tuple[Respuesta, CkanPaquete | None, str | None]:
    r = pedir(c, f"{API}/package_show", params={"id": nombre})
    if not r.ok:
        return r, None, r.error
    try:
        res = r.json().get("result")
        # DKAN devuelve 'result' como lista con un paquete
        paquete = res[0] if isinstance(res, list) else res
        return r, CkanPaquete.model_validate(paquete), None
    except (ValueError, ValidationError, IndexError, KeyError, TypeError) as e:
        return r, None, f"Respuesta no esperada: {e}"


def filtrar(nombres: list[str], patron: str) -> list[str]:
    return [n for n in nombres if re.search(patron, n, re.I)]
