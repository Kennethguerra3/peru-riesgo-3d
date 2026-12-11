"""Pruebas de la consolidación de sismos entre USGS, IGP y el catálogo revisado del IGP."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from etl.load.semillas import NIVELES_ALERTA
from etl.transform.sismos import (
    UMBRALES_POR_DEFECTO,
    SismoFuente,
    consolidar,
    distancia_km,
    nivel_alerta,
)
from etl.transform.ubigeo import Asignacion, indice_por_defecto
from fase0.models import IgpSismoReportado
from fase0.parsers import fecha_hora_utc_igp

T0 = datetime(2026, 12, 1, 15, 0, 0, tzinfo=timezone.utc)
LAT0, LON0 = -12.0, -77.0


class IndiceFalso:
    """Doble simple del índice geográfico: todo cae en un distrito y dentro de la zona."""

    def asignar(self, lon, lat):
        return Asignacion(ubigeo="150101", en_mar=False, distancia_km=0.0)

    def zona_peru(self, lon, lat):
        return True


def al_norte(km: float) -> float:
    """Latitud a `km` kilómetros al norte de LAT0 (sobre el meridiano la distancia es exacta)."""
    return LAT0 + math.degrees(km / 6371.0)


def sismo(fuente="usgs", id="a1", dt=0, km=0.0, mag=5.0, prof=30.0, url=None, fecha=None):
    return SismoFuente(
        fuente=fuente, id=id, fecha_utc=fecha or T0 + timedelta(seconds=dt),
        lat=al_norte(km), lon=LON0, prof_km=prof, mag=mag, url=url,
    )


def fila_existente(**cambios):
    """Fila de `fact_sismos` ya guardada, creada por USGS."""
    fila = {
        "sismo_id": "usgs:us7000abcd", "fecha_utc": "2026-12-01T15:00:00Z",
        "fecha_lima": "2026-12-01T10:00:00-05:00", "lat": LAT0, "lon": LON0, "prof_km": 30.0,
        "mag": 5.0, "fuente_oficial": "usgs", "id_usgs": "us7000abcd", "id_igp": None,
        "id_catalogo": None, "ubigeo": "150101", "en_mar": 0, "zona_peru": 1,
        "nivel_alerta": "amarillo", "url_fuente": None, "actualizado_utc": "2026-12-01T15:05:00Z",
    }
    fila.update(cambios)
    return fila


idx = IndiceFalso()


def test_igp_hora_lima_y_usgs_utc_se_unen():
    reporte = IgpSismoReportado(
        codigo="2026-0001", idlistasismos=1,
        fecha_local=datetime(2026, 12, 1), hora_local=datetime(1970, 1, 1, 10, 0, 0),
        fecha_utc=datetime(2026, 12, 1), hora_utc=datetime(1970, 1, 1, 15, 0, 0),
        latitud=LAT0, longitud=LON0, magnitud=5.2, profundidad=40.0, referencia="Lima",
    )
    igp = SismoFuente("igp", "2026-0001", fecha_hora_utc_igp(reporte), LAT0, LON0, 40.0, 5.2, None)
    usgs = sismo("usgs", "us7000abcd", dt=20, km=20.0, mag=5.0)
    filas = consolidar([usgs, igp], [], idx)
    assert len(filas) == 1
    assert filas[0]["fuente_oficial"] == "igp"
    assert filas[0]["id_igp"] == "2026-0001" and filas[0]["id_usgs"] == "us7000abcd"
    assert filas[0]["fecha_utc"] == "2026-12-01T15:00:00Z"
    assert filas[0]["fecha_lima"] == "2026-12-01T10:00:00-05:00"


def test_borde_60s_50km_se_unen():
    filas = consolidar([sismo("usgs", "u1"), sismo("igp", "i1", dt=60, km=50.0)], [], idx)
    assert len(filas) == 1


def test_61s_no_se_unen():
    filas = consolidar([sismo("usgs", "u1"), sismo("igp", "i1", dt=61)], [], idx)
    assert len(filas) == 2


def test_50_1_km_no_se_unen():
    filas = consolidar([sismo("usgs", "u1"), sismo("igp", "i1", km=50.1)], [], idx)
    assert len(filas) == 2


def test_igp_tardio_mantiene_sismo_id():
    filas = consolidar([sismo("igp", "i1", dt=5, km=3.0, mag=5.4, prof=45.0)], [fila_existente()], idx)
    assert len(filas) == 1
    fila = filas[0]
    assert fila["sismo_id"] == "usgs:us7000abcd"
    assert fila["fuente_oficial"] == "igp"
    assert fila["mag"] == 5.4 and fila["prof_km"] == 45.0
    assert fila["id_igp"] == "i1" and fila["id_usgs"] == "us7000abcd"


def test_dos_candidatos_elige_el_mas_cercano():
    lejano = fila_existente(sismo_id="usgs:u_lejos", id_usgs="u_lejos", lat=al_norte(40.0),
                            fecha_utc="2026-12-01T15:00:50Z")
    cercano = fila_existente(sismo_id="usgs:u_cerca", id_usgs="u_cerca", lat=al_norte(5.0),
                             fecha_utc="2026-12-01T15:00:05Z")
    filas = consolidar([sismo("igp", "i1")], [lejano, cercano], idx)
    assert len(filas) == 1
    assert filas[0]["sismo_id"] == "usgs:u_cerca"


def test_misma_fuente_con_ids_distintos_no_se_une():
    filas = consolidar([sismo("usgs", "u2", dt=2, km=1.0)], [fila_existente()], idx)
    assert len(filas) == 1
    assert filas[0]["sismo_id"] == "usgs:u2"
    filas = consolidar([sismo("usgs", "u1"), sismo("usgs", "u2", dt=2, km=1.0)], [], idx)
    assert {f["sismo_id"] for f in filas} == {"usgs:u1", "usgs:u2"}


def test_mismo_id_de_fuente_actualiza_la_fila_existente():
    # El mismo id_usgs llega con otra magnitud y lejos en el espacio: actualiza, no crea otra.
    filas = consolidar([sismo("usgs", "us7000abcd", dt=300, km=200.0, mag=6.1)], [fila_existente()], idx)
    assert len(filas) == 1
    assert filas[0]["sismo_id"] == "usgs:us7000abcd"
    assert filas[0]["mag"] == 6.1 and filas[0]["nivel_alerta"] == "rojo"


def test_fuente_menor_no_pisa_a_la_oficial():
    existente = fila_existente(sismo_id="igp:i1", id_usgs=None, id_igp="i1", fuente_oficial="igp", mag=5.4)
    filas = consolidar([sismo("usgs", "u1", mag=5.0, dt=3)], [existente], idx)
    assert len(filas) == 1
    assert filas[0]["mag"] == 5.4 and filas[0]["fuente_oficial"] == "igp"
    assert filas[0]["id_usgs"] == "u1"


def test_catalogo_manda_sobre_igp_y_usgs():
    filas = consolidar([sismo("catalogo", "c1", mag=5.5, dt=2), sismo("igp", "i1", mag=5.4),
                        sismo("usgs", "u1", mag=5.0)], [], idx)
    assert len(filas) == 1
    assert filas[0]["fuente_oficial"] == "catalogo" and filas[0]["mag"] == 5.5
    assert (filas[0]["id_usgs"], filas[0]["id_igp"], filas[0]["id_catalogo"]) == ("u1", "i1", "c1")


def test_sin_cambios_no_devuelve_filas():
    nuevos = [sismo("usgs", "us7000abcd", mag=5.0)]
    primera = consolidar(nuevos, [], idx)
    assert len(primera) == 1
    existentes = [dict(f, actualizado_utc="2026-12-01T15:05:00Z") for f in primera]
    assert consolidar(nuevos, existentes, idx) == []


def test_filas_sin_claves_extra_ni_actualizado_utc():
    fila = consolidar([sismo("usgs", "u1")], [], idx)[0]
    assert set(fila) == {
        "sismo_id", "fecha_utc", "fecha_lima", "lat", "lon", "prof_km", "mag", "fuente_oficial",
        "id_usgs", "id_igp", "id_catalogo", "ubigeo", "en_mar", "zona_peru", "nivel_alerta", "url_fuente",
    }


def test_nivel_alerta():
    assert nivel_alerta(4.4, UMBRALES_POR_DEFECTO) == "verde"
    assert nivel_alerta(4.5, UMBRALES_POR_DEFECTO) == "amarillo"
    assert nivel_alerta(5.9, UMBRALES_POR_DEFECTO) == "amarillo"
    assert nivel_alerta(6.0, UMBRALES_POR_DEFECTO) == "rojo"
    assert nivel_alerta(None, UMBRALES_POR_DEFECTO) is None


def test_nivel_alerta_redondeo_a_un_decimal():
    assert nivel_alerta(4.45, UMBRALES_POR_DEFECTO) == "amarillo"
    assert nivel_alerta(5.95, UMBRALES_POR_DEFECTO) == "rojo"
    assert nivel_alerta(4.44, UMBRALES_POR_DEFECTO) == "verde"


def test_umbrales_por_defecto_coinciden_con_las_semillas():
    assert UMBRALES_POR_DEFECTO == [(n["nivel"], n["mag_min"]) for n in NIVELES_ALERTA]


def test_distancia_haversine():
    assert distancia_km(0, 0, 0, 0) == 0.0
    assert distancia_km(0, 0, 1, 0) == pytest.approx(111.195, abs=0.01)


def test_sismo_en_el_mar_fuera_de_la_zona():
    real = indice_por_defecto()
    s = SismoFuente("usgs", "lejos", T0, -12.0, -120.0, 10.0, 5.0, None)
    fila = consolidar([s], [], real)[0]
    assert fila["zona_peru"] == 0 and fila["ubigeo"] is None
    assert fila["en_mar"] == 0


def test_sismo_en_el_mar_dentro_de_la_zona():
    real = indice_por_defecto()
    s = SismoFuente("usgs", "mar", T0, -12.1, -77.5, 10.0, 5.0, None)
    fila = consolidar([s], [], real)[0]
    assert fila["zona_peru"] == 1 and fila["en_mar"] == 1 and fila["ubigeo"] is not None
