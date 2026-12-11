-- Esquema mínimo de la Fase 1. Todo con IF NOT EXISTS y sin escribir filas.
-- Sin más índices que los de clave, fact_sismos.fecha_utc y etl_runs (fuente, inicio_utc): cada índice suma
-- filas escritas. El de etl_runs deja que las alertas lean 3 filas por fuente en vez de toda la tabla.
-- Fechas en UTC (sufijo _utc); las columnas _lima son derivadas.
-- Vale tal cual en SQLite/D1 y en PostgreSQL. Los decimales son DOUBLE PRECISION (8 bytes en ambos motores):
-- en PostgreSQL REAL es de 4 bytes y redondearía coordenadas y magnitudes.

CREATE TABLE IF NOT EXISTS stg_sismos_usgs (
  event_id TEXT PRIMARY KEY, fecha_utc TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, prof_km DOUBLE PRECISION, mag DOUBLE PRECISION,
  mag_tipo TEXT, lugar TEXT, estado TEXT, url TEXT, actualizado_utc TEXT
);

CREATE TABLE IF NOT EXISTS stg_sismos_igp (
  codigo TEXT PRIMARY KEY, fecha_utc TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, prof_km DOUBLE PRECISION, mag DOUBLE PRECISION,
  referencia TEXT, intensidad TEXT, url TEXT, actualizado_utc TEXT
);

CREATE TABLE IF NOT EXISTS stg_sismos_catalogo (
  codigo TEXT PRIMARY KEY, fecha_utc TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, prof_km DOUBLE PRECISION, mag DOUBLE PRECISION, mag_tipo TEXT
);

CREATE TABLE IF NOT EXISTS fact_sismos (
  sismo_id TEXT PRIMARY KEY, fecha_utc TEXT, fecha_lima TEXT, lat DOUBLE PRECISION, lon DOUBLE PRECISION, prof_km DOUBLE PRECISION, mag DOUBLE PRECISION,
  fuente_oficial TEXT, id_usgs TEXT, id_igp TEXT, id_catalogo TEXT, ubigeo TEXT, en_mar INTEGER,
  zona_peru INTEGER, nivel_alerta TEXT, url_fuente TEXT, actualizado_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_fact_sismos_fecha_utc ON fact_sismos (fecha_utc);

CREATE TABLE IF NOT EXISTS fact_clima_enso (
  indice TEXT NOT NULL, anio INTEGER NOT NULL, periodo TEXT NOT NULL, mes INTEGER, valor DOUBLE PRECISION, fuente TEXT,
  PRIMARY KEY (indice, anio, periodo)
);

CREATE TABLE IF NOT EXISTS fact_tsm_dhn (
  region TEXT NOT NULL, fecha TEXT NOT NULL, tsm DOUBLE PRECISION, anomalia DOUBLE PRECISION,
  PRIMARY KEY (region, fecha)
);

CREATE TABLE IF NOT EXISTS fact_estado_enfen (
  anio INTEGER NOT NULL, numero INTEGER NOT NULL, fecha TEXT, estado TEXT, frase_literal TEXT, url TEXT, fuente TEXT,
  PRIMARY KEY (anio, numero)
);

CREATE TABLE IF NOT EXISTS fact_avisos_senamhi (
  anio INTEGER NOT NULL, nro_aviso INTEGER NOT NULL, titulo TEXT, nivel TEXT, inicio_utc TEXT, fin_utc TEXT,
  ubigeos_json TEXT, url TEXT,
  PRIMARY KEY (anio, nro_aviso)
);

CREATE TABLE IF NOT EXISTS fact_pronostico_lluvia (
  fuente TEXT NOT NULL, punto TEXT NOT NULL, fecha_hora_utc TEXT NOT NULL, precip_mm DOUBLE PRECISION, prob_lluvia DOUBLE PRECISION,
  extraido_utc TEXT,
  PRIMARY KEY (fuente, punto, fecha_hora_utc)
);

CREATE TABLE IF NOT EXISTS fact_dengue_diario (
  fecha_corte TEXT NOT NULL, ubigeo TEXT NOT NULL, confirmados INTEGER, probables INTEGER, total_casos INTEGER,
  fallecidos INTEGER, con_signos_alarma INTEGER, sin_signos_alarma INTEGER, graves INTEGER,
  PRIMARY KEY (fecha_corte, ubigeo)
);

CREATE TABLE IF NOT EXISTS fact_dengue_semanal_hist (
  anio INTEGER NOT NULL, semana INTEGER NOT NULL, ubigeo TEXT NOT NULL, casos INTEGER,
  PRIMARY KEY (anio, semana, ubigeo)
);

CREATE TABLE IF NOT EXISTS fact_escenarios_riesgo (
  ubigeo TEXT NOT NULL, documento_sustento TEXT NOT NULL, codigo TEXT, tipo_sustento TEXT, n INTEGER,
  departamento TEXT, provincia TEXT, distrito TEXT, nivel TEXT, reparada INTEGER, fecha_corte TEXT,
  PRIMARY KEY (ubigeo, documento_sustento)
);

CREATE TABLE IF NOT EXISTS dim_ubigeo (
  ubigeo TEXT PRIMARY KEY, nivel TEXT, departamento TEXT, provincia TEXT, distrito TEXT,
  lon_centro DOUBLE PRECISION, lat_centro DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS dim_tiempo (
  fecha TEXT PRIMARY KEY, anio INTEGER, mes INTEGER, dia INTEGER, dia_semana INTEGER, semana_iso INTEGER
);

CREATE TABLE IF NOT EXISTS dim_nivel_alerta (
  nivel TEXT PRIMARY KEY, mag_min DOUBLE PRECISION, mag_max DOUBLE PRECISION, color TEXT, nota TEXT
);

CREATE TABLE IF NOT EXISTS dim_nivel_riesgo (
  nivel TEXT PRIMARY KEY, orden INTEGER, color TEXT
);

CREATE TABLE IF NOT EXISTS dim_fuente (
  fuente TEXT PRIMARY KEY, nombre TEXT, url TEXT, licencia TEXT, frecuencia TEXT
);

CREATE TABLE IF NOT EXISTS etl_runs (
  run_id TEXT PRIMARY KEY, grupo TEXT, fuente TEXT, inicio_utc TEXT, fin_utc TEXT, filas_leidas INTEGER,
  filas_escritas INTEGER, estado TEXT, error TEXT, escrituras_d1 INTEGER
);

CREATE INDEX IF NOT EXISTS idx_etl_runs_fuente_inicio ON etl_runs (fuente, inicio_utc);

CREATE TABLE IF NOT EXISTS source_health (
  fuente TEXT PRIMARY KEY, ultimo_intento_utc TEXT, ultimo_exito_utc TEXT, estado TEXT,
  fecha_ultimo_dato_utc TEXT, desactualizada INTEGER
);
