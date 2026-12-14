"""Pruebas de la lectura del catálogo de ETAS (sin red)."""
from __future__ import annotations

import json

import pandas as pd

from etl.etas.catalogo import cargar_historia


def test_cargar_historia_convierte_hora_de_lima_a_utc(tmp_path):
    datos = {
        "campos": ["fecha_lima", "lat", "lon", "prof_km", "mag", "ubigeo", "en_mar"],
        "filas": [
            ["2020-12-31T22:30:00", -12.1, -77.2, 40, 5.1, "150101", 1],
            ["2021-06-01T00:00", -15.5, -75.0, None, 4.6, None, 0],
            ["1986-01-01T11:09:24-04:00", -8.0, -79.0, 100, 5.0, None, 0],
            ["2021-07-01T00:00:00", None, -75.0, 10, 4.8, None, 0],  # sin latitud: se descarta
            ["2021-07-02T00:00:00", -10.0, -75.0, 10, None, None, 0],  # sin magnitud: se descarta
        ],
        "total": 5,
        "anios": [],
    }
    ruta = tmp_path / "historia.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    df = cargar_historia(str(ruta))
    assert list(df.columns) == ["id", "time", "latitude", "longitude", "depth", "magnitude"]
    assert list(df["id"]) == ["0", "1", "2"]
    # 22:30 de Lima del 31 de diciembre = 03:30 UTC del 1 de enero.
    assert df.loc[0, "time"] == pd.Timestamp("2021-01-01 03:30:00")
    assert df.loc[1, "time"] == pd.Timestamp("2021-06-01 05:00:00")
    # Si la fila trae zona, se respeta (como `fechaUtcDeLima` de la web).
    assert df.loc[2, "time"] == pd.Timestamp("1986-01-01 15:09:24")
    assert df["time"].dt.tz is None
    assert pd.isna(df.loc[1, "depth"]) and df.loc[0, "depth"] == 40
    assert df.loc[0, "magnitude"] == 5.1
