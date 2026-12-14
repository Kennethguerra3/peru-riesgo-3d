-- Migración: registro de pronósticos de sismos y su evaluación (estilo CSEP).
-- Crea las tablas pron_modelos, pron_emisiones, pron_emitidos, pron_evaluaciones y pron_decisiones,
-- sus índices, los disparadores de inmutabilidad y la vista pron_evaluacion_vigente.
-- Registro de solo inserción: emisiones, pronósticos, evaluaciones y decisiones no admiten UPDATE, DELETE
-- ni TRUNCATE; en pron_modelos solo puede cambiar el rol.
-- Se corre una vez, a mano, con el usuario dueño del esquema. Se puede repetir sin error (IF NOT EXISTS y
-- CREATE OR REPLACE), pero no altera tablas que ya existan.
-- Requiere PostgreSQL 14 o más (CREATE OR REPLACE TRIGGER).
-- Fechas en texto ISO UTC con el mismo formato (AAAA-MM-DDTHH:MM:SSZ): los CHECK comparan texto.
-- Permisos: el usuario del ETL necesita INSERT y SELECT en las pron_* y UPDATE (rol) en pron_modelos.

BEGIN;

-- 1. Modelos registrados. Un modelo se registra ANTES de su primera ventana.
CREATE TABLE IF NOT EXISTS pron_modelos (
  modelo            TEXT NOT NULL,             -- 'poisson_suavizado', 'etas', ...
  version           TEXT NOT NULL,             -- '1.1.0'
  hash_parametros   TEXT NOT NULL,             -- SHA-256 del JSON canónico de parametros_json
  parametros_json   TEXT NOT NULL,             -- reglas y valores fijos (sigma, periodos, K0, alfa, ...)
  rol               TEXT NOT NULL CHECK (rol IN ('referencia', 'campeon', 'retador', 'retirado')),
  registrado_utc    TEXT NOT NULL,
  commit_git        TEXT,
  nota              TEXT,
  PRIMARY KEY (modelo, version),
  UNIQUE (hash_parametros)
);

-- 2. Cabecera de cada emisión: un modelo, una ventana.
CREATE TABLE IF NOT EXISTS pron_emisiones (
  emision_id          TEXT PRIMARY KEY,        -- '<modelo>@<version>|<plazo>|<ventana_inicio_utc>'
  modelo              TEXT NOT NULL,
  version             TEXT NOT NULL,
  hash_parametros     TEXT NOT NULL,
  emitido_utc         TEXT NOT NULL,
  plazo               TEXT NOT NULL CHECK (plazo IN ('mes', 'trimestre', 'anio')),
  ventana_inicio_utc  TEXT NOT NULL,           -- inicio del mes de Lima, en UTC
  ventana_fin_utc     TEXT NOT NULL,           -- exclusivo
  catalogo_hasta_utc  TEXT NOT NULL,           -- último sismo usado para emitir
  catalogo_n          INTEGER NOT NULL,
  catalogo_hash       TEXT NOT NULL,           -- SHA-256 del catálogo usado
  filas               INTEGER NOT NULL,        -- filas de pron_emitidos de esta emisión
  hash_contenido      TEXT NOT NULL,           -- SHA-256 de sus filas, en orden canónico
  hash_anterior       TEXT,                    -- hash_contenido de la emisión previa del mismo modelo (cadena)
  run_id              TEXT,                    -- etl_runs.run_id
  FOREIGN KEY (modelo, version) REFERENCES pron_modelos (modelo, version),
  UNIQUE (modelo, version, plazo, ventana_inicio_utc),
  CHECK (emitido_utc < ventana_inicio_utc),
  CHECK (catalogo_hasta_utc <= emitido_utc),
  CHECK (ventana_inicio_utc < ventana_fin_utc)
);

-- 3. Pronósticos emitidos (la tabla pedida). Una fila por unidad y magnitud mínima.
CREATE TABLE IF NOT EXISTS pron_emitidos (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  emision_id          TEXT NOT NULL REFERENCES pron_emisiones (emision_id),
  emitido_utc         TEXT NOT NULL,           -- fecha de emisión (repetida para consultar sin unir)
  modelo_version      TEXT NOT NULL,           -- '<modelo>@<version>'
  hash_parametros     TEXT NOT NULL,
  ventana_inicio_utc  TEXT NOT NULL,
  ventana_fin_utc     TEXT NOT NULL,
  unidad_tipo         TEXT NOT NULL CHECK (unidad_tipo IN ('celda', 'departamento', 'pais')),
  unidad              TEXT NOT NULL,           -- índice de celda ('0'..'5939'), código de departamento ('04') o 'PE'
  mag_min             DOUBLE PRECISION NOT NULL,   -- 4.5, 5.0, 6.0, 7.0
  tasa_esperada       DOUBLE PRECISION NOT NULL CHECK (tasa_esperada >= 0),   -- sismos M >= mag_min esperados en la ventana
  probabilidad        DOUBLE PRECISION NOT NULL CHECK (probabilidad >= 0 AND probabilidad <= 1),  -- de al menos uno
  UNIQUE (emision_id, unidad_tipo, unidad, mag_min)
);
CREATE INDEX IF NOT EXISTS idx_pron_emitidos_ventana ON pron_emitidos (ventana_inicio_utc, unidad_tipo, mag_min);

-- 4. Evaluaciones. Una fila por emisión, magnitud, nivel y tipo de evaluación.
CREATE TABLE IF NOT EXISTS pron_evaluaciones (
  id                      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  emision_id              TEXT NOT NULL REFERENCES pron_emisiones (emision_id),
  tipo                    TEXT NOT NULL CHECK (tipo IN ('preliminar', 'definitiva', 'revision')),
  evaluado_utc            TEXT NOT NULL,
  catalogo_hasta_utc      TEXT NOT NULL,
  catalogo_hash           TEXT NOT NULL,       -- SHA-256 de los sismos observados usados
  mag_min                 DOUBLE PRECISION NOT NULL,
  unidad_tipo             TEXT NOT NULL CHECK (unidad_tipo IN ('celda', 'departamento', 'pais')),
  n_observado             INTEGER NOT NULL,
  n_esperado              DOUBLE PRECISION NOT NULL,
  n_delta1                DOUBLE PRECISION,    -- prueba N: P(X >= observado)
  n_delta2                DOUBLE PRECISION,    -- prueba N: P(X <= observado)
  n_distribucion          TEXT,                -- 'poisson' o 'binomial_negativa'
  log_verosimilitud       DOUBLE PRECISION,    -- conjunta de Poisson sobre las unidades (log score)
  l_cuantil               DOUBLE PRECISION,    -- prueba L (o cL), por simulación
  s_cuantil               DOUBLE PRECISION,    -- prueba S
  m_cuantil               DOUBLE PRECISION,    -- prueba M
  simulaciones            INTEGER,
  semilla                 INTEGER,
  brier                   DOUBLE PRECISION,    -- media sobre las unidades de (probabilidad − ocurrió)²
  referencia_emision_id   TEXT REFERENCES pron_emisiones (emision_id),
  ganancia_info_bits      DOUBLE PRECISION,    -- por sismo, frente a la referencia, en esta ventana
  brier_referencia        DOUBLE PRECISION,
  sismos_json             TEXT NOT NULL,       -- sismos observados: [[sismo_id, fecha_utc, lat, lon, mag, unidad], ...]
  -- Prueba N con binomial negativa (al final de la tabla para que una base nueva y una migrada coincidan).
  nb_delta1               DOUBLE PRECISION,    -- P(X >= observado)
  nb_delta2               DOUBLE PRECISION,    -- P(X <= observado)
  nb_dispersion           DOUBLE PRECISION,    -- índice de dispersión (varianza / media) usado
  UNIQUE (emision_id, tipo, mag_min, unidad_tipo, catalogo_hash)
);
CREATE INDEX IF NOT EXISTS idx_pron_evaluaciones_emision ON pron_evaluaciones (emision_id);
-- Migración 2 (2026-12-14): bases creadas antes de la binomial negativa.
ALTER TABLE pron_evaluaciones ADD COLUMN IF NOT EXISTS nb_delta1 DOUBLE PRECISION;
ALTER TABLE pron_evaluaciones ADD COLUMN IF NOT EXISTS nb_delta2 DOUBLE PRECISION;
ALTER TABLE pron_evaluaciones ADD COLUMN IF NOT EXISTS nb_dispersion DOUBLE PRECISION;

-- 5. Decisiones de campeón y retador (bitácora).
CREATE TABLE IF NOT EXISTS pron_decisiones (
  id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  decidido_utc     TEXT NOT NULL,
  modelo           TEXT NOT NULL,
  version          TEXT NOT NULL,
  decision         TEXT NOT NULL CHECK (decision IN ('registrar', 'promover', 'mantener', 'retirar', 'volver_a_referencia')),
  ventanas         INTEGER,                    -- ventanas definitivas acumuladas
  sismos           INTEGER,                    -- sismos objetivo acumulados
  ganancia_bits    DOUBLE PRECISION,           -- acumulada frente al campeón
  ic_inferior      DOUBLE PRECISION,
  ic_superior      DOUBLE PRECISION,
  motivo           TEXT NOT NULL,
  FOREIGN KEY (modelo, version) REFERENCES pron_modelos (modelo, version)
);

-- 6. Inmutabilidad: nada de UPDATE ni DELETE en emisiones, pronósticos, evaluaciones ni decisiones.
CREATE OR REPLACE FUNCTION pron_inmutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'La tabla % es de solo inserción (registro de pronósticos)', TG_TABLE_NAME;
END;
$$;

CREATE OR REPLACE TRIGGER pron_emisiones_inmutable    BEFORE UPDATE OR DELETE ON pron_emisiones    FOR EACH ROW EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_emitidos_inmutable     BEFORE UPDATE OR DELETE ON pron_emitidos     FOR EACH ROW EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_evaluaciones_inmutable BEFORE UPDATE OR DELETE ON pron_evaluaciones FOR EACH ROW EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_decisiones_inmutable   BEFORE UPDATE OR DELETE ON pron_decisiones   FOR EACH ROW EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_emisiones_sin_truncar    BEFORE TRUNCATE ON pron_emisiones    EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_emitidos_sin_truncar     BEFORE TRUNCATE ON pron_emitidos     EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_evaluaciones_sin_truncar BEFORE TRUNCATE ON pron_evaluaciones EXECUTE FUNCTION pron_inmutable();
CREATE OR REPLACE TRIGGER pron_decisiones_sin_truncar   BEFORE TRUNCATE ON pron_decisiones   EXECUTE FUNCTION pron_inmutable();

-- En pron_modelos solo puede cambiar el rol (promover o retirar); lo demás queda fijo.
CREATE OR REPLACE FUNCTION pron_modelos_solo_rol() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'pron_modelos no admite borrados';
  END IF;
  IF (NEW.modelo, NEW.version, NEW.hash_parametros, NEW.parametros_json, NEW.registrado_utc, NEW.commit_git, NEW.nota)
     IS DISTINCT FROM (OLD.modelo, OLD.version, OLD.hash_parametros, OLD.parametros_json, OLD.registrado_utc, OLD.commit_git, OLD.nota) THEN
    RAISE EXCEPTION 'En pron_modelos solo se puede cambiar el rol';
  END IF;
  RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER pron_modelos_solo_rol BEFORE UPDATE OR DELETE ON pron_modelos FOR EACH ROW EXECUTE FUNCTION pron_modelos_solo_rol();
-- TRUNCATE con pron_inmutable: en un disparador por sentencia NEW y OLD son nulos y pron_modelos_solo_rol lo dejaría pasar.
CREATE OR REPLACE TRIGGER pron_modelos_sin_truncar BEFORE TRUNCATE ON pron_modelos EXECUTE FUNCTION pron_inmutable();

-- 7. Vista para el tablero: última evaluación de cada emisión (definitiva o revisión antes que preliminar).
-- DROP y CREATE, no CREATE OR REPLACE: e.* cambia cuando la tabla suma columnas y REPLACE no admite columnas en medio.
DROP VIEW IF EXISTS pron_evaluacion_vigente;
CREATE VIEW pron_evaluacion_vigente AS
SELECT DISTINCT ON (e.emision_id, e.mag_min, e.unidad_tipo)
       e.*, m.modelo, m.version, m.plazo, m.ventana_inicio_utc, m.ventana_fin_utc
FROM pron_evaluaciones e
JOIN pron_emisiones m USING (emision_id)
ORDER BY e.emision_id, e.mag_min, e.unidad_tipo,
         CASE e.tipo WHEN 'revision' THEN 0 WHEN 'definitiva' THEN 1 ELSE 2 END,
         e.evaluado_utc DESC;

COMMIT;
