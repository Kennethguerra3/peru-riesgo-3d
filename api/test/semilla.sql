-- DATOS DE PRUEBA SINTÉTICOS. Inventados para las pruebas de la API; nada copiado de la base real.
-- Las fechas recientes se calculan con 'now' para que los filtros de "últimos 30 días" no caduquen.

INSERT INTO dim_ubigeo (ubigeo, nivel, departamento, provincia, distrito, lon_centro, lat_centro) VALUES
  ('150101', 'distrito', 'LIMA', 'LIMA', 'LIMA', -77.03, -12.05),
  ('150102', 'distrito', 'LIMA', 'LIMA', 'ANCON', -77.15, -11.77),
  ('120101', 'distrito', 'JUNIN', 'HUANCAYO', 'HUANCAYO', -75.21, -12.07),
  ('120102', 'distrito', 'JUNIN', 'HUANCAYO', 'CARHUACALLANGA', -75.20, -12.35),
  ('040101', 'distrito', 'AREQUIPA', 'AREQUIPA', 'AREQUIPA', -71.54, -16.40);

-- Sismos: recientes dentro de Perú, uno fuera de zona, uno viejo y tres con fecha fija para desde/hasta.
INSERT INTO fact_sismos (sismo_id, fecha_utc, fecha_lima, lat, lon, prof_km, mag, fuente_oficial, id_usgs, id_igp,
  id_catalogo, ubigeo, en_mar, zona_peru, nivel_alerta, url_fuente, actualizado_utc) VALUES
  ('PRUEBA-RECIENTE', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'),
   strftime('%Y-%m-%dT%H:%M:%S-05:00', 'now', '-1 day', '-5 hours'),
   -12.10, -77.00, 40.0, 4.5, 'IGP', NULL, 'igp-0001', NULL, '150101', 0, 1, 'Verde', 'https://example.org/sismo/1',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ('PRUEBA-JUNIN', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-5 days'),
   strftime('%Y-%m-%dT%H:%M:%S-05:00', 'now', '-5 days', '-5 hours'),
   -12.00, -75.20, 25.0, 6.1, 'USGS', 'us,0002', 'igp "0002"', NULL, '120101', 0, 1, 'Rojo', NULL,
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ('PRUEBA-MAR', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-10 days'),
   strftime('%Y-%m-%dT%H:%M:%S-05:00', 'now', '-10 days', '-5 hours'),
   -16.80, -72.50, 60.0, 3.2, 'IGP', NULL, 'igp-0003', NULL, '040101', 1, 1, 'Verde', 'https://example.org/sismo/3',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ('PRUEBA-FUERA', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-2 hours'),
   strftime('%Y-%m-%dT%H:%M:%S-05:00', 'now', '-2 hours', '-5 hours'),
   -2.00, -80.00, 10.0, 5.0, 'USGS', 'us0004', NULL, NULL, NULL, 1, 0, 'Amarillo', 'https://example.org/sismo/4',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ('PRUEBA-VIEJO', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-45 days'),
   strftime('%Y-%m-%dT%H:%M:%S-05:00', 'now', '-45 days', '-5 hours'),
   -11.90, -77.10, 35.0, 5.5, 'IGP', NULL, 'igp-0005', NULL, '150102', 0, 1, 'Amarillo', 'https://example.org/sismo/5',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  ('PRUEBA-2025A', '2025-03-10T00:00:00Z', '2025-03-09T19:00:00-05:00',
   -12.50, -76.90, 30.0, 4.0, 'IGP', NULL, 'igp-0006', NULL, '150101', 0, 1, 'Amarillo', 'https://example.org/sismo/6',
   '2025-03-10T01:00:00Z'),
  ('PRUEBA-2025B', '2025-03-12T23:59:59Z', '2025-03-12T18:59:59-05:00',
   -12.20, -76.90, 30.0, 4.2, 'IGP', NULL, 'igp-0007', NULL, '150101', 0, 1, 'Amarillo', 'https://example.org/sismo/7',
   '2025-03-13T01:00:00Z'),
  ('PRUEBA-2025C', '2025-03-13T00:00:01Z', '2025-03-12T19:00:01-05:00',
   -12.20, -76.90, 30.0, 4.4, 'IGP', NULL, 'igp-0008', NULL, '150101', 0, 1, 'Amarillo', 'https://example.org/sismo/8',
   '2025-03-13T02:00:00Z');

INSERT INTO fact_clima_enso (indice, anio, periodo, mes, valor, fuente) VALUES
  ('ICEN', 2025, '12', 12, 1.10, 'S6'),
  ('ICEN', 2026, '08', 8, 0.40, 'S6'),
  ('ICEN', 2026, '09', 9, 0.60, 'S6'),
  ('ICEN', 2026, '10', 10, 0.80, 'S6'),
  ('RONI', 2026, 'JAS', 8, -0.30, 'S7'),
  ('RONI', 2026, 'ASO', 9, -0.20, 'S7'),
  ('RNINO34', 2026, '10', 10, 0.50, 'S7');

INSERT INTO fact_tsm_dhn (region, fecha, tsm, anomalia) VALUES
  ('Paita', '2026-12-01', 19.5, 0.7),
  ('Callao', '2026-12-01', 17.2, 0.3);

INSERT INTO fact_estado_enfen (anio, numero, fecha, estado, frase_literal, url, fuente) VALUES
  (2025, 20, '2025-12-10', 'No activo', 'Frase de prueba anterior.', 'https://example.org/enfen/2025-20', 'S8'),
  (2026, 14, '2026-11-20', 'Vigilancia', 'Frase de prueba, con coma.', 'https://example.org/enfen/2026-14', 'S8'),
  (2026, 15, '2026-12-04', 'Alerta', 'Frase de prueba más reciente.', 'https://example.org/enfen/2026-15', 'S8');

-- Avisos: uno vigente, uno vencido, uno sin fin reciente y uno sin fin antiguo.
INSERT INTO fact_avisos_senamhi (anio, nro_aviso, titulo, nivel, inicio_utc, fin_utc, ubigeos_json, url) VALUES
  (2026, 301, 'Lluvias de moderada a fuerte intensidad', 'Naranja',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '+1 day'),
   '["150101","120101"]', 'https://example.org/aviso/301'),
  (2026, 300, 'Aviso vencido de prueba', 'Amarillo',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-5 days'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-2 days'),
   '["040101"]', 'https://example.org/aviso/300'),
  (2026, 302, 'Aviso sin fin, reciente', 'Amarillo',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'), NULL, '[]', 'https://example.org/aviso/302'),
  (2026, 299, 'Aviso sin fin, antiguo', 'Amarillo',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-10 days'), NULL, NULL, 'https://example.org/aviso/299'),
  -- Título con fórmula de hoja de cálculo: el CSV debe neutralizarlo.
  (2026, 298, '=HYPERLINK("https://example.org/malicioso","clic")', '-Rojo',
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-20 days'), strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-15 days'),
   NULL, '@https://example.org/aviso/298');

INSERT INTO fact_pronostico_lluvia (fuente, punto, fecha_hora_utc, precip_mm, prob_lluvia, extraido_utc) VALUES
  ('S11', 'Lima', '2026-12-11T12:00:00Z', 0.0, 5.0, '2026-12-11T06:00:00Z'),
  ('S11', 'Huancayo', '2026-12-11T12:00:00Z', 4.2, 70.0, '2026-12-11T06:00:00Z');

INSERT INTO fact_dengue_diario (fecha_corte, ubigeo, confirmados, probables, total_casos, fallecidos,
  con_signos_alarma, sin_signos_alarma, graves) VALUES
  ('2026-11-24', '150101', 50, 49, 99, 2, 5, 90, 4),
  ('2026-12-01', '150101', 6, 4, 10, 0, 1, 9, 0),
  ('2026-12-01', '120101', 3, 2, 5, 1, 1, 3, 1),
  -- El ETL guarda en el mismo corte las filas por departamento (ubigeo de 2 dígitos) y por distrito.
  ('2026-12-01', '15', 6, 4, 10, 0, 1, 9, 0),
  ('2026-12-01', '12', 3, 2, 5, 1, 1, 3, 1);

INSERT INTO fact_dengue_semanal_hist (anio, semana, ubigeo, casos) VALUES
  (2024, 10, '150101', 3),
  (2024, 10, '150102', 4),
  (2024, 10, '120101', 2),
  (2024, 11, '150101', 1);

-- Escenarios de riesgo: 150101 tiene dos documentos (Medio y " muy alto "), 040101 no tiene filas.
INSERT INTO fact_escenarios_riesgo (ubigeo, documento_sustento, codigo, tipo_sustento, n, departamento, provincia,
  distrito, nivel, reparada, fecha_corte) VALUES
  ('150101', 'DOC-PRUEBA-1', 'C1', 'Escenario', 1, 'LIMA', 'LIMA', 'LIMA', 'Medio', 0, '2026-11-30'),
  ('150101', 'DOC-PRUEBA-2', 'C2', 'Escenario', 2, 'LIMA', 'LIMA', 'LIMA', ' muy alto ', 0, '2026-11-30'),
  ('150102', 'DOC-PRUEBA-3', 'C3', 'Escenario', 3, 'LIMA', 'LIMA', 'ANCON', 'Bajo', 0, '2026-11-30'),
  ('120101', 'DOC-PRUEBA-4', 'C4', 'Escenario', 4, 'JUNIN', 'HUANCAYO', 'HUANCAYO', 'ALTO', 1, '2026-11-30'),
  ('120102', 'DOC-PRUEBA-5', 'C5', 'Escenario', 5, 'JUNIN', 'HUANCAYO', 'CARHUACALLANGA', 'muy bajo', 0, '2026-11-30');

INSERT INTO dim_nivel_alerta (nivel, mag_min, mag_max, color, nota) VALUES
  ('Rojo', 6.0, 10.0, '#c62828', 'Nota de prueba roja'),
  ('Verde', 0.0, 3.9, '#2e7d32', 'Nota de prueba verde'),
  ('Amarillo', 4.0, 5.9, '#f9a825', 'Nota de prueba amarilla');

INSERT INTO dim_nivel_riesgo (nivel, orden, color) VALUES
  ('Muy Alto', 5, '#b71c1c'),
  ('Alto', 4, '#e65100'),
  ('Medio', 3, '#f9a825'),
  ('Bajo', 2, '#7cb342'),
  ('Muy Bajo', 1, '#2e7d32');

INSERT INTO dim_fuente (fuente, nombre, url, licencia, frecuencia) VALUES
  ('S1', 'Fuente de prueba uno', 'https://example.org/f1', 'Pública', 'cada hora'),
  ('S2', 'Fuente de prueba dos', 'https://example.org/f2', 'Pública', 'diaria');

INSERT INTO source_health (fuente, ultimo_intento_utc, ultimo_exito_utc, estado, fecha_ultimo_dato_utc, desactualizada) VALUES
  ('S1', '2026-12-10T12:00:00Z', '2026-12-10T12:00:00Z', 'ok', '2026-12-10T11:00:00Z', 0),
  ('S2', '2026-12-11T01:00:00Z', '2026-12-11T00:00:00Z', 'error', '2026-12-09T00:00:00Z', 1);

INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, fin_utc, filas_leidas, filas_escritas, estado, error, escrituras_d1) VALUES
  ('run-prueba-reciente', 'sismos', 'S1', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day'),
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-1 day', '+1 minute'), 10, 3, 'ok', NULL, 3),
  -- Error con credenciales falsas en la URL y en cabeceras: la API debe ocultarlas.
  ('run-prueba-con-error', 'diario', 'S2', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-2 days'),
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-2 days', '+1 minute'), 0, 0, 'error',
   'HTTP 401 en https://api.example.org/datos?lat=-12&APPID=falso123&Token=falso456 con Authorization: Bearer falso.789 y cfat_PRUEBAfalso000',
   0),
  ('run-prueba-antigua', 'sismos', 'S1', strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-40 days'),
   strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-40 days', '+1 minute'), 10, 3, 'ok', NULL, 3);
