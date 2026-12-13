// Todas las consultas de la API. Solo lectura (SELECT) y siempre con parámetros enlazados (?):
// ningún texto que llega en la solicitud se concatena en el SQL.
//
// El mismo SQL corre en D1 (SQLite) y en PostgreSQL (ver bd.ts). Para que ambos den lo mismo:
// - Los ORDER BY sobre columnas que admiten NULL dicen NULLS FIRST/LAST de forma explícita, con el orden que
//   SQLite usa por defecto (en PostgreSQL los NULL van al revés).
// - Las subconsultas en FROM llevan alias.
// - Lo que solo existe en un motor (json_each de SQLite) tiene su variante `sqlPostgres`.

import type { BaseDatos } from "./bd";
import { ocultarSecretos } from "./respuestas";
import type {
  Aviso, ConteoRiesgo, Dengue, Enfen, FiltroSismos, Indice, NivelAlerta, SaludFuente, Sismo,
} from "./tipos";

// ---------------------------------------------------------------- utilidades de fecha

/** ISO 8601 en UTC sin milisegundos, igual que en la base (2026-12-11T05:00:00Z). */
export function isoUtc(fecha: Date): string {
  return fecha.toISOString().slice(0, 19) + "Z";
}

function haceDias(ahora: Date, dias: number): Date {
  return new Date(ahora.getTime() - dias * 86_400_000);
}

/** Día siguiente de una fecha YYYY-MM-DD. */
export function diaSiguiente(dia: string): string {
  const d = new Date(`${dia}T00:00:00Z`);
  return new Date(d.getTime() + 86_400_000).toISOString().slice(0, 10);
}

// ---------------------------------------------------------------- health

export async function consultarSalud(db: BaseDatos): Promise<void> {
  await db.primera("SELECT 1 AS uno");
}

// ---------------------------------------------------------------- sismos

// Nivel de riesgo del distrito del sismo: el más alto de sus filas en fact_escenarios_riesgo.
const SQL_NIVEL_RIESGO_SISMO = `(
    SELECT CASE MAX(CASE UPPER(TRIM(r.nivel))
        WHEN 'MUY ALTO' THEN 5 WHEN 'ALTO' THEN 4 WHEN 'MEDIO' THEN 3 WHEN 'BAJO' THEN 2 WHEN 'MUY BAJO' THEN 1 END)
      WHEN 5 THEN 'Muy Alto' WHEN 4 THEN 'Alto' WHEN 3 THEN 'Medio' WHEN 2 THEN 'Bajo' WHEN 1 THEN 'Muy Bajo' END
    FROM fact_escenarios_riesgo r WHERE r.ubigeo = s.ubigeo
  )`;

const SQL_SISMO = `SELECT s.sismo_id AS id, s.fecha_utc, s.fecha_lima, s.lat, s.lon, s.prof_km, s.mag, s.nivel_alerta,
  s.ubigeo, u.departamento, u.provincia, u.distrito, s.en_mar, s.fuente_oficial AS fuente, s.url_fuente AS url,
  ${SQL_NIVEL_RIESGO_SISMO} AS nivel_riesgo
FROM fact_sismos s LEFT JOIN dim_ubigeo u ON u.ubigeo = s.ubigeo`;

const SQL_SISMOS_SNAPSHOT = `${SQL_SISMO}
WHERE s.zona_peru = 1 AND s.fecha_utc >= ?
ORDER BY s.fecha_utc DESC LIMIT 2000`;

const SQL_ULTIMO_SISMO = `${SQL_SISMO}
WHERE s.zona_peru = 1 AND s.fecha_utc IS NOT NULL
ORDER BY s.fecha_utc DESC LIMIT 1`;

/** Condiciones fijas de /sismos; solo cambian los valores enlazados. */
function condicionesSismos(f: FiltroSismos): { donde: string; valores: unknown[] } {
  const partes: string[] = ["s.fecha_utc >= ?"];
  const valores: unknown[] = [f.desde];
  if (f.hasta !== null) {
    partes.push("s.fecha_utc < ?");
    valores.push(diaSiguiente(f.hasta));
  }
  if (f.mag_min !== null) {
    partes.push("s.mag >= ?");
    valores.push(f.mag_min);
  }
  if (f.dep !== null) {
    partes.push("substr(s.ubigeo, 1, 2) = ?");
    valores.push(f.dep);
  }
  if (f.zona === "peru") partes.push("s.zona_peru = 1");
  return { donde: partes.join(" AND "), valores };
}

export async function consultarSismos(
  db: BaseDatos,
  f: FiltroSismos,
): Promise<{ total: number; sismos: Sismo[] }> {
  const { donde, valores } = condicionesSismos(f);
  const [conteo, filas] = await db.varias([
    { sql: `SELECT COUNT(*) AS total FROM fact_sismos s WHERE ${donde}`, valores },
    { sql: `${SQL_SISMO} WHERE ${donde} ORDER BY s.fecha_utc DESC LIMIT ?`, valores: [...valores, f.limite] },
  ]);
  const total = Number((conteo?.[0] as { total: number } | undefined)?.total ?? 0);
  return { total, sismos: (filas ?? []) as unknown as Sismo[] };
}

// ---------------------------------------------------------------- historia de sismos (todos los años)

/** Columnas de cada fila de /sismos/historia, en orden. */
export const CAMPOS_HISTORIA = ["fecha_lima", "lat", "lon", "prof_km", "mag", "ubigeo", "en_mar"] as const;

export interface AnioHistoria {
  anio: number;
  total: number;
  mag_max: number | null;
}

export interface HistoriaSismos {
  campos: readonly string[];
  /** Una fila por sismo, en el orden de `campos`, de la más antigua a la más reciente. */
  filas: unknown[][];
  total: number;
  /** Solo los años con algún sismo, en orden. */
  anios: AnioHistoria[];
}

const SUFIJO_LIMA = /-05:00$/;

/** Redondea a `decimales`; lo que no es un número finito queda en null. */
export function redondear(valor: unknown, decimales: number): number | null {
  if (valor === null || valor === undefined || valor === "") return null;
  const n = Number(valor);
  if (!Number.isFinite(n)) return null;
  const f = 10 ** decimales;
  // + 0 quita el -0 de los valores que redondean a cero.
  return Math.round(n * f) / f + 0;
}

/**
 * Todos los sismos de fact_sismos con fecha y posición, en forma compacta por columnas (lat y lon a 3
 * decimales, magnitud a 1, profundidad a 0; fecha_lima sin el sufijo -05:00) y el resumen por año de
 * Lima. Sin filtro de zona: es el catálogo completo que muestra el modo "por año" de la línea de tiempo.
 */
export async function consultarHistoriaSismos(db: BaseDatos, magMin: number | null): Promise<HistoriaSismos> {
  const partes = ["s.fecha_lima IS NOT NULL", "s.lat IS NOT NULL", "s.lon IS NOT NULL"];
  const valores: unknown[] = [];
  if (magMin !== null) {
    partes.push("s.mag >= ?");
    valores.push(magMin);
  }
  const sql = `SELECT ${CAMPOS_HISTORIA.map((c) => `s.${c}`).join(", ")} FROM fact_sismos s
WHERE ${partes.join(" AND ")}
ORDER BY s.fecha_utc NULLS FIRST, s.sismo_id`;
  const [, ...crudas] = await db.tabla(sql, valores);
  const filas: unknown[][] = [];
  const porAnio = new Map<number, AnioHistoria>();
  for (const c of crudas) {
    // Toda fecha_lima lleva -05:00 (Lima no tiene horario de verano): se quita para no pasar de ~1,5 MB.
    const fecha = (typeof c[0] === "string" ? c[0] : String(c[0])).replace(SUFIJO_LIMA, "");
    const anio = Number(fecha.slice(0, 4));
    const mag = redondear(c[4], 1);
    const enMar = c[6] === null || c[6] === undefined ? null : Number(c[6]);
    filas.push([fecha, redondear(c[1], 3), redondear(c[2], 3), redondear(c[3], 0), mag, c[5] ?? null, enMar]);
    if (!Number.isInteger(anio)) continue;
    const a = porAnio.get(anio) ?? { anio, total: 0, mag_max: null };
    a.total += 1;
    if (mag !== null && (a.mag_max === null || mag > a.mag_max)) a.mag_max = mag;
    porAnio.set(anio, a);
  }
  return {
    campos: CAMPOS_HISTORIA,
    filas,
    total: filas.length,
    anios: [...porAnio.values()].sort((a, b) => a.anio - b.anio),
  };
}

// ---------------------------------------------------------------- riesgos

const SQL_CONTEO_RIESGOS = `SELECT substr(ubigeo, 1, 2) AS dep,
  SUM(CASE WHEN UPPER(TRIM(nivel)) = 'MUY ALTO' THEN 1 ELSE 0 END) AS muy_alto,
  SUM(CASE WHEN UPPER(TRIM(nivel)) = 'ALTO' THEN 1 ELSE 0 END) AS alto,
  SUM(CASE WHEN UPPER(TRIM(nivel)) = 'MEDIO' THEN 1 ELSE 0 END) AS medio,
  SUM(CASE WHEN UPPER(TRIM(nivel)) = 'BAJO' THEN 1 ELSE 0 END) AS bajo,
  SUM(CASE WHEN UPPER(TRIM(nivel)) = 'MUY BAJO' THEN 1 ELSE 0 END) AS muy_bajo,
  COUNT(*) AS total
FROM fact_escenarios_riesgo
GROUP BY dep
ORDER BY dep`;

export async function consultarConteoRiesgos(db: BaseDatos): Promise<ConteoRiesgo[]> {
  return db.todas<ConteoRiesgo>(SQL_CONTEO_RIESGOS);
}

// ---------------------------------------------------------------- snapshot

const SQL_ENSO = `SELECT indice, anio, periodo, mes, valor FROM (
  SELECT indice, anio, periodo, mes, valor,
    ROW_NUMBER() OVER (PARTITION BY indice ORDER BY anio DESC, mes DESC NULLS LAST) AS orden
  FROM fact_clima_enso
  WHERE indice IN ('ICEN', 'RONI', 'RNINO34')
) AS recientes WHERE orden <= 2
ORDER BY indice, orden`;

const SQL_ENFEN = `SELECT anio, numero, fecha, estado, frase_literal, url
FROM fact_estado_enfen ORDER BY anio DESC, numero DESC LIMIT 1`;

const SQL_AVISOS = `SELECT anio, nro_aviso, titulo, nivel, inicio_utc, fin_utc, ubigeos_json, url
FROM fact_avisos_senamhi
WHERE fin_utc >= ? OR (fin_utc IS NULL AND inicio_utc >= ?)
ORDER BY inicio_utc DESC NULLS LAST, anio DESC, nro_aviso DESC`;

// Solo las filas por departamento (ubigeo de 2 dígitos): el mismo corte trae también las de distrito.
const SQL_DENGUE = `SELECT fecha_corte, SUM(total_casos) AS total_casos, SUM(fallecidos) AS fallecidos
FROM fact_dengue_diario
WHERE fecha_corte = (SELECT MAX(fecha_corte) FROM fact_dengue_diario) AND length(ubigeo) = 2
GROUP BY fecha_corte`;

const SQL_NIVELES_ALERTA = `SELECT nivel, mag_min, mag_max, color, nota FROM dim_nivel_alerta ORDER BY mag_min NULLS FIRST`;

const SQL_SALUD_FUENTES = `SELECT h.fuente, f.nombre, h.estado, h.ultimo_intento_utc, h.ultimo_exito_utc,
  h.fecha_ultimo_dato_utc, h.desactualizada
FROM source_health h LEFT JOIN dim_fuente f ON f.fuente = h.fuente
ORDER BY h.fuente`;

interface FilaEnso extends Indice {
  indice: string;
}

interface FilaAviso extends Omit<Aviso, "ubigeos"> {
  ubigeos_json: string | null;
}

export interface DatosSnapshot {
  sismos: Sismo[];
  ultimoSismo: Sismo | null;
  enso: FilaEnso[];
  enfen: Enfen | null;
  avisos: Aviso[];
  riesgos: ConteoRiesgo[];
  dengue: Dengue | null;
  nivelesAlerta: NivelAlerta[];
  sourceHealth: SaludFuente[];
}

function ubigeosDeJson(texto: string | null): string[] {
  if (!texto) return [];
  try {
    const valor: unknown = JSON.parse(texto);
    return Array.isArray(valor) ? valor.map((u) => String(u)) : [];
  } catch {
    return [];
  }
}

/** Todo el snapshot en una sola llamada (en D1, un solo DB.batch()). */
export async function consultarSnapshot(db: BaseDatos, ahora: Date): Promise<DatosSnapshot> {
  const ahoraIso = isoUtc(ahora);
  const resultados = await db.varias([
    { sql: SQL_SISMOS_SNAPSHOT, valores: [isoUtc(haceDias(ahora, 30))] },
    { sql: SQL_ULTIMO_SISMO },
    { sql: SQL_ENSO },
    { sql: SQL_ENFEN },
    { sql: SQL_AVISOS, valores: [ahoraIso, isoUtc(haceDias(ahora, 3))] },
    { sql: SQL_CONTEO_RIESGOS },
    { sql: SQL_DENGUE },
    { sql: SQL_NIVELES_ALERTA },
    { sql: SQL_SALUD_FUENTES },
  ]);
  const filas = <T>(i: number): T[] => (resultados[i] ?? []) as T[];
  return {
    sismos: filas<Sismo>(0),
    ultimoSismo: filas<Sismo>(1)[0] ?? null,
    enso: filas<FilaEnso>(2),
    enfen: filas<Enfen>(3)[0] ?? null,
    avisos: filas<FilaAviso>(4).map(({ ubigeos_json, ...a }) => ({
      anio: a.anio, nro_aviso: a.nro_aviso, titulo: a.titulo, nivel: a.nivel,
      inicio_utc: a.inicio_utc, fin_utc: a.fin_utc, ubigeos: ubigeosDeJson(ubigeos_json), url: a.url,
    })),
    riesgos: filas<ConteoRiesgo>(5),
    dengue: filas<Dengue>(6)[0] ?? null,
    nivelesAlerta: filas<NivelAlerta>(7),
    sourceHealth: filas<SaludFuente>(8),
  };
}

// ---------------------------------------------------------------- tablas CSV para Power BI

export interface ConsultaTabla {
  sql: string;
  /** Variante para PostgreSQL cuando `sql` usa algo propio de SQLite; si falta, se usa `sql`. */
  sqlPostgres?: string;
  maxAge: number;
  /** Algunas tablas filtran por fecha relativa a ahora. */
  valores?: (ahora: Date) => unknown[];
  /** Columnas de texto en las que se ocultan claves y tokens antes de emitir. */
  columnasSensibles?: string[];
}

export const TABLAS: Record<string, ConsultaTabla> = {
  sismos: {
    sql: `SELECT sismo_id, fecha_utc, fecha_lima, lat, lon, prof_km, mag, fuente_oficial, id_usgs, id_igp,
      id_catalogo, ubigeo, en_mar, zona_peru, nivel_alerta, url_fuente, actualizado_utc
      FROM fact_sismos ORDER BY fecha_utc NULLS FIRST, sismo_id`,
    maxAge: 300,
  },
  ubigeo: {
    sql: `SELECT ubigeo, nivel, departamento, provincia, distrito, lon_centro, lat_centro
      FROM dim_ubigeo ORDER BY ubigeo`,
    maxAge: 86400,
  },
  nivel_alerta: {
    sql: `SELECT nivel, mag_min, mag_max, color, nota FROM dim_nivel_alerta ORDER BY mag_min NULLS FIRST`,
    maxAge: 86400,
  },
  nivel_riesgo: {
    sql: `SELECT nivel, orden, color FROM dim_nivel_riesgo ORDER BY orden NULLS FIRST`,
    maxAge: 86400,
  },
  fuente: {
    sql: `SELECT fuente, nombre, url, licencia, frecuencia FROM dim_fuente ORDER BY fuente`,
    maxAge: 86400,
  },
  clima_enso: {
    sql: `SELECT indice, anio, periodo, mes, valor, fuente FROM fact_clima_enso ORDER BY indice, anio, mes NULLS FIRST`,
    maxAge: 3600,
  },
  estado_enfen: {
    sql: `SELECT anio, numero, fecha, estado, frase_literal, url, fuente
      FROM fact_estado_enfen ORDER BY anio, numero`,
    maxAge: 3600,
  },
  avisos_senamhi: {
    sql: `SELECT anio, nro_aviso, titulo, nivel, inicio_utc, fin_utc, url
      FROM fact_avisos_senamhi ORDER BY anio, nro_aviso`,
    maxAge: 300,
  },
  avisos_ubigeo: {
    sql: `SELECT a.anio, a.nro_aviso, CAST(j.value AS TEXT) AS ubigeo
      FROM fact_avisos_senamhi a,
        json_each(CASE WHEN json_valid(a.ubigeos_json) THEN a.ubigeos_json ELSE '[]' END) j
      ORDER BY a.anio, a.nro_aviso, ubigeo`,
    // ubigeos_json siempre es un arreglo JSON de textos (o NULL); lo que no sea un arreglo válido no da filas.
    sqlPostgres: `SELECT a.anio, a.nro_aviso, j.value AS ubigeo
      FROM fact_avisos_senamhi a
        CROSS JOIN LATERAL jsonb_array_elements_text(
          CASE WHEN a.ubigeos_json IS JSON ARRAY THEN a.ubigeos_json::jsonb ELSE '[]'::jsonb END) AS j(value)
      ORDER BY a.anio, a.nro_aviso, ubigeo`,
    maxAge: 300,
  },
  pronostico_lluvia: {
    sql: `SELECT fuente, punto, fecha_hora_utc, precip_mm, prob_lluvia, extraido_utc
      FROM fact_pronostico_lluvia ORDER BY fuente, punto, fecha_hora_utc`,
    maxAge: 300,
  },
  dengue_diario: {
    sql: `SELECT fecha_corte, ubigeo, confirmados, probables, total_casos, fallecidos, con_signos_alarma,
      sin_signos_alarma, graves
      FROM fact_dengue_diario ORDER BY fecha_corte, ubigeo`,
    maxAge: 3600,
  },
  dengue_hist_departamento: {
    sql: `SELECT anio, semana, substr(ubigeo, 1, 2) AS dep, SUM(casos) AS casos
      FROM fact_dengue_semanal_hist GROUP BY anio, semana, dep ORDER BY anio, semana, dep`,
    maxAge: 86400,
  },
  escenarios_riesgo: {
    sql: `SELECT ubigeo, documento_sustento, codigo, tipo_sustento, n, departamento, provincia, distrito, nivel,
      reparada, fecha_corte
      FROM fact_escenarios_riesgo ORDER BY ubigeo, documento_sustento`,
    maxAge: 3600,
  },
  tsm_dhn: {
    sql: `SELECT region, fecha, tsm, anomalia FROM fact_tsm_dhn ORDER BY region, fecha`,
    maxAge: 3600,
  },
  salud: {
    sql: `SELECT h.fuente, f.nombre, h.ultimo_intento_utc, h.ultimo_exito_utc, h.estado, h.fecha_ultimo_dato_utc,
      h.desactualizada
      FROM source_health h LEFT JOIN dim_fuente f ON f.fuente = h.fuente ORDER BY h.fuente`,
    maxAge: 300,
  },
  etl_runs: {
    sql: `SELECT run_id, grupo, fuente, inicio_utc, fin_utc, filas_leidas, filas_escritas, estado, error,
      escrituras_d1
      FROM etl_runs WHERE inicio_utc >= ? ORDER BY inicio_utc, run_id`,
    maxAge: 300,
    valores: (ahora) => [isoUtc(haceDias(ahora, 30))],
    columnasSensibles: ["error"],
  },
};

/** Devuelve [columnas, ...filas] aunque la tabla esté vacía. */
export async function consultarTabla(db: BaseDatos, consulta: ConsultaTabla, ahora: Date): Promise<unknown[][]> {
  const valores = consulta.valores ? consulta.valores(ahora) : [];
  const sql = db.motor === "postgres" ? (consulta.sqlPostgres ?? consulta.sql) : consulta.sql;
  const filas = await db.tabla(sql, valores);
  const sensibles = consulta.columnasSensibles ?? [];
  if (sensibles.length === 0 || filas.length === 0) return filas;
  const indices = (filas[0] as string[]).flatMap((nombre, i) => (sensibles.includes(nombre) ? [i] : []));
  return filas.map((fila, n) =>
    n === 0 ? fila : fila.map((v, i) => (indices.includes(i) && typeof v === "string" ? ocultarSecretos(v) : v)),
  );
}
