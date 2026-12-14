// Registro de pronósticos de sismos: el pronóstico vigente y las ventanas ya evaluadas.
//
// Lee las tablas pron_* que llena el ETL (etl/pronostico/esquema_pronostico.sql) y la vista
// pron_evaluacion_vigente (la evaluación que cuenta de cada emisión, magnitud y nivel). Solo lectura y con
// parámetros enlazados (?), igual que consultas.ts. Un pronóstico probabilístico no se juzga por una sola
// ventana: las respuestas dicen si el conteo quedó dentro o fuera del rango esperado, nada más.

import type { BaseDatos } from "./bd";
import { isoUtc, redondear } from "./consultas";
import { nombreDepartamento } from "./validar";

export const AVISO_PRONOSTICO = "Esto no predice cuándo ni dónde ocurrirá un sismo. Avisos oficiales: IGP.";

/** Ventanas que se devuelven cuando no llega `desde`. */
export const VENTANAS_POR_OMISION = 24;
/** Tope de ventanas con `desde` (50 años de ventanas mensuales). */
const VENTANAS_MAXIMAS = 600;

/** Umbral de la prueba N: cada cola debe tener al menos 2,5 %. */
const UMBRAL_DELTA = 0.025;

// ---------------------------------------------------------------- tipos de la respuesta

export interface ModeloVigente {
  modelo: string;
  version: string;
  rol: string;
  hash_parametros: string;
  registrado_utc: string;
}

export interface EmisionVigente {
  emision_id: string;
  emitido_utc: string;
  ventana_inicio_utc: string;
  ventana_fin_utc: string;
  plazo: string;
  hash_contenido: string;
  catalogo_hasta_utc: string;
}

export interface PronosticoPais {
  mag_min: number | null;
  tasa_esperada: number | null;
  probabilidad: number | null;
}

export interface PronosticoDepartamento extends PronosticoPais {
  unidad: string;
  nombre: string | null;
}

export interface PronosticoVigente {
  modelo: ModeloVigente | null;
  emision: EmisionVigente | null;
  pais: PronosticoPais[];
  departamentos: PronosticoDepartamento[];
  ultima_emision_utc: string | null;
  aviso: string;
}

export interface DepartamentoEvaluado {
  unidad: string;
  nombre: string | null;
  probabilidad: number | null;
  tasa_esperada: number | null;
  n_observado: number | null;
}

export type Distribucion = "poisson" | "binomial_negativa";

export interface MagnitudEvaluada {
  mag_min: number;
  n_observado: number | null;
  n_esperado: number | null;
  distribucion: Distribucion;
  rango_95: [number, number] | null;
  dentro_del_rango: boolean | null;
  n_delta1: number | null;
  n_delta2: number | null;
  nb_delta1: number | null;
  nb_delta2: number | null;
  nb_dispersion: number | null;
  probabilidad_pais: number | null;
  brier_departamentos: number | null;
  l_cuantil_departamentos: number | null;
  l_cuantil_celdas: number | null;
  s_cuantil: number | null;
  m_cuantil: number | null;
  departamentos: DepartamentoEvaluado[];
}

export type TipoEvaluacion = "preliminar" | "definitiva" | "revision";

export interface VentanaEvaluada {
  emision_id: string;
  modelo: string;
  version: string;
  ventana_inicio_utc: string;
  ventana_fin_utc: string;
  tipo: TipoEvaluacion;
  evaluado_utc: string | null;
  magnitudes: MagnitudEvaluada[];
}

export interface ClaseConfiabilidad {
  desde: number;
  hasta: number;
  casos: number;
  ocurrio: number;
}

export interface ResumenEvaluaciones {
  ventanas_definitivas: number;
  por_magnitud: { mag_min: number; ventanas: number; dentro_del_rango: number }[];
  confiabilidad: { mag_min: number; clases: ClaseConfiabilidad[] }[];
}

export interface EvaluacionesPronostico {
  ventanas: VentanaEvaluada[];
  resumen: ResumenEvaluaciones;
}

// ---------------------------------------------------------------- rango del 95 %

/**
 * Cuantiles 2,5 % y 97,5 % del número de sismos: el menor k con F(k) ≥ 0,025 y el menor k con F(k) ≥ 0,975.
 * Poisson con media `media` o, si `dispersion` (varianza / media) es mayor que 1, binomial negativa con
 * p = 1/D y r = μ/(D−1). Las probabilidades se llevan en logaritmos para que una media grande no dé P(0) = 0.
 * Devuelve null si la media no es un número finito mayor o igual que 0.
 */
export function rango95(media: number, dispersion: number | null = null): [number, number] | null {
  if (!Number.isFinite(media) || media < 0) return null;
  if (media === 0) return [0, 0];
  const binomialNegativa = dispersion !== null && Number.isFinite(dispersion) && dispersion > 1;
  let logP: number;
  let paso: (k: number) => number;
  let varianza: number;
  if (binomialNegativa) {
    const p = 1 / dispersion;
    const r = media / (dispersion - 1);
    logP = r * Math.log(p);
    const log1p = Math.log(1 - p);
    paso = (k) => Math.log((k + r) / (k + 1)) + log1p;
    varianza = media * dispersion;
  } else {
    logP = -media;
    const logMedia = Math.log(media);
    paso = (k) => logMedia - Math.log(k + 1);
    varianza = media;
  }
  // Tope de pasos: muy por encima del cuantil 97,5 % de cualquier media razonable.
  const tope = Math.ceil(media + 60 * Math.sqrt(varianza) + 1000);
  let acumulada = 0;
  let inferior: number | null = null;
  for (let k = 0; k <= tope; k += 1) {
    acumulada += Math.exp(logP);
    if (inferior === null && acumulada >= UMBRAL_DELTA) inferior = k;
    if (acumulada >= 1 - UMBRAL_DELTA) return [inferior ?? k, k];
    logP += paso(k);
  }
  return null;
}

// ---------------------------------------------------------------- utilidades

// Nombre para leer, con tildes (el de datos/departamentos.json va en mayúsculas sin tildes, como en el GeoJSON).
const NOMBRE_LEGIBLE: Readonly<Record<string, string>> = {
  "01": "Amazonas", "02": "Áncash", "03": "Apurímac", "04": "Arequipa", "05": "Ayacucho", "06": "Cajamarca",
  "07": "Callao", "08": "Cusco", "09": "Huancavelica", "10": "Huánuco", "11": "Ica", "12": "Junín",
  "13": "La Libertad", "14": "Lambayeque", "15": "Lima", "16": "Loreto", "17": "Madre de Dios", "18": "Moquegua",
  "19": "Pasco", "20": "Piura", "21": "Puno", "22": "San Martín", "23": "Tacna", "24": "Tumbes", "25": "Ucayali",
};

/** "Lima", "Junín"... o null si el código no es de un departamento. */
export function nombreLegible(dep: string): string | null {
  return nombreDepartamento(dep) === null ? null : (NOMBRE_LEGIBLE[dep] ?? nombreDepartamento(dep));
}

function numero(valor: unknown, decimales = 4): number | null {
  return redondear(valor, decimales);
}

/** Valor numérico sin redondear; null si falta o no es finito. */
function crudo(valor: unknown): number | null {
  if (valor === null || valor === undefined || valor === "") return null;
  const n = Number(valor);
  return Number.isFinite(n) ? n : null;
}

function texto(valor: unknown): string | null {
  return valor === null || valor === undefined ? null : String(valor);
}

/** Clave estable de una magnitud (4.5, 5, 6...) para cruzar filas de distintas tablas. */
function claveMag(valor: unknown): string {
  return String(Number(valor));
}

/** Cuenta los sismos de `sismos_json` por el sexto elemento (código de departamento). Null si no se puede leer. */
export function contarPorUnidad(sismosJson: unknown): Map<string, number> | null {
  if (typeof sismosJson !== "string") return null;
  let filas: unknown;
  try {
    filas = JSON.parse(sismosJson);
  } catch {
    return null;
  }
  if (!Array.isArray(filas)) return null;
  const conteo = new Map<string, number>();
  for (const f of filas) {
    if (!Array.isArray(f)) continue;
    const unidad = f[5];
    if (unidad === null || unidad === undefined) continue;
    const clave = String(unidad);
    conteo.set(clave, (conteo.get(clave) ?? 0) + 1);
  }
  return conteo;
}

const ORDEN_TIPO: Record<TipoEvaluacion, number> = { preliminar: 0, definitiva: 1, revision: 2 };

function tipoEvaluacion(valor: unknown): TipoEvaluacion {
  return valor === "definitiva" || valor === "revision" ? valor : "preliminar";
}

export function esDefinitiva(tipo: TipoEvaluacion): boolean {
  return tipo === "definitiva" || tipo === "revision";
}

// ---------------------------------------------------------------- pronóstico vigente

const SQL_MODELO_VIGENTE = `SELECT modelo, version, rol, hash_parametros, registrado_utc
FROM pron_modelos
WHERE rol IN ('campeon', 'referencia')
ORDER BY CASE rol WHEN 'campeon' THEN 0 ELSE 1 END, registrado_utc DESC, modelo, version
LIMIT 1`;

const SQL_EMISION_VIGENTE = `SELECT emision_id, emitido_utc, ventana_inicio_utc, ventana_fin_utc, plazo, hash_contenido,
  catalogo_hasta_utc
FROM pron_emisiones
WHERE modelo = ? AND version = ? AND plazo = 'mes' AND ventana_inicio_utc <= ? AND ? < ventana_fin_utc
ORDER BY ventana_inicio_utc DESC, emitido_utc DESC
LIMIT 1`;

const SQL_ULTIMA_EMISION = `SELECT MAX(emitido_utc) AS ultima
FROM pron_emisiones WHERE modelo = ? AND version = ? AND plazo = 'mes'`;

const SQL_EMITIDOS_VIGENTES = `SELECT unidad_tipo, unidad, mag_min, tasa_esperada, probabilidad
FROM pron_emitidos
WHERE emision_id = ? AND unidad_tipo IN ('pais', 'departamento')
ORDER BY unidad_tipo, unidad, mag_min`;

interface FilaEmitido {
  emision_id?: string;
  unidad_tipo: string;
  unidad: string;
  mag_min: number;
  tasa_esperada: number;
  probabilidad: number;
}

/**
 * Modelo mostrado (campeón; si no hay, referencia) y su emisión mensual cuya ventana contiene `ahora`.
 * Sin celdas: pesan demasiado para el tablero.
 */
export async function consultarPronosticoVigente(db: BaseDatos, ahora: Date): Promise<PronosticoVigente> {
  const vacio: PronosticoVigente = {
    modelo: null, emision: null, pais: [], departamentos: [], ultima_emision_utc: null, aviso: AVISO_PRONOSTICO,
  };
  const m = await db.primera<Record<string, unknown>>(SQL_MODELO_VIGENTE);
  if (!m) return vacio;
  const modelo: ModeloVigente = {
    modelo: String(m.modelo), version: String(m.version), rol: String(m.rol),
    hash_parametros: String(m.hash_parametros), registrado_utc: String(m.registrado_utc),
  };
  const ahoraIso = isoUtc(ahora);
  const [emisiones, ultimas] = await db.varias([
    { sql: SQL_EMISION_VIGENTE, valores: [modelo.modelo, modelo.version, ahoraIso, ahoraIso] },
    { sql: SQL_ULTIMA_EMISION, valores: [modelo.modelo, modelo.version] },
  ]);
  const e = emisiones?.[0];
  const ultima = texto(ultimas?.[0]?.ultima);
  if (!e) return { ...vacio, modelo, ultima_emision_utc: ultima };

  const emision: EmisionVigente = {
    emision_id: String(e.emision_id), emitido_utc: String(e.emitido_utc),
    ventana_inicio_utc: String(e.ventana_inicio_utc), ventana_fin_utc: String(e.ventana_fin_utc),
    plazo: String(e.plazo), hash_contenido: String(e.hash_contenido), catalogo_hasta_utc: String(e.catalogo_hasta_utc),
  };
  const filas = await db.todas<FilaEmitido>(SQL_EMITIDOS_VIGENTES, [emision.emision_id]);
  const pais: PronosticoPais[] = [];
  const departamentos: PronosticoDepartamento[] = [];
  for (const f of filas) {
    const base = { mag_min: numero(f.mag_min, 1), tasa_esperada: numero(f.tasa_esperada), probabilidad: numero(f.probabilidad) };
    if (f.unidad_tipo === "pais") pais.push(base);
    else departamentos.push({ unidad: String(f.unidad), nombre: nombreLegible(String(f.unidad)), ...base });
  }
  const porMag = (a: { mag_min: number | null }, b: { mag_min: number | null }) => (a.mag_min ?? 0) - (b.mag_min ?? 0);
  pais.sort(porMag);
  departamentos.sort((a, b) => (a.unidad < b.unidad ? -1 : a.unidad > b.unidad ? 1 : porMag(a, b)));
  return { modelo, emision, pais, departamentos, ultima_emision_utc: ultima, aviso: AVISO_PRONOSTICO };
}

// ---------------------------------------------------------------- evaluaciones

// Emisiones mensuales con alguna evaluación, de la más reciente a la más antigua.
const SQL_VENTANAS = `SELECT DISTINCT emision_id, modelo, version, ventana_inicio_utc, ventana_fin_utc
FROM pron_evaluacion_vigente
WHERE plazo = 'mes' AND ventana_inicio_utc >= ?
ORDER BY ventana_inicio_utc DESC, emision_id
LIMIT ?`;

const SUBCONSULTA_IDS = `emision_id IN (SELECT v.emision_id FROM (${SQL_VENTANAS}) AS v)`;

// sismos_json solo de las filas de departamento: el de celdas no hace falta y puede pesar.
const SQL_EVALUACIONES = `SELECT emision_id, tipo, evaluado_utc, mag_min, unidad_tipo, n_observado, n_esperado,
  n_delta1, n_delta2, nb_delta1, nb_delta2, nb_dispersion, brier, l_cuantil, s_cuantil, m_cuantil,
  CASE WHEN unidad_tipo = 'departamento' THEN sismos_json END AS sismos_json
FROM pron_evaluacion_vigente
WHERE ${SUBCONSULTA_IDS}`;

const SQL_EMITIDOS_EVALUADOS = `SELECT emision_id, unidad_tipo, unidad, mag_min, tasa_esperada, probabilidad
FROM pron_emitidos
WHERE unidad_tipo IN ('pais', 'departamento') AND ${SUBCONSULTA_IDS}
ORDER BY emision_id, unidad_tipo, unidad, mag_min`;

interface FilaEvaluacion {
  emision_id: string;
  tipo: string;
  evaluado_utc: string | null;
  mag_min: number;
  unidad_tipo: string;
  n_observado: unknown;
  n_esperado: unknown;
  n_delta1: unknown;
  n_delta2: unknown;
  nb_delta1: unknown;
  nb_delta2: unknown;
  nb_dispersion: unknown;
  brier: unknown;
  l_cuantil: unknown;
  s_cuantil: unknown;
  m_cuantil: unknown;
  sismos_json: unknown;
}

/** Arma una magnitud a partir de sus filas de evaluación (país, departamento, celda) y de lo emitido. */
function armarMagnitud(
  mag: number,
  filas: Map<string, FilaEvaluacion>,
  emitidos: FilaEmitido[],
): { magnitud: MagnitudEvaluada; tipo: TipoEvaluacion | null } {
  const pais = filas.get("pais");
  const dep = filas.get("departamento");
  const celda = filas.get("celda");

  const n_delta1 = numero(pais?.n_delta1);
  const n_delta2 = numero(pais?.n_delta2);
  const nb_delta1 = numero(pais?.nb_delta1);
  const nb_delta2 = numero(pais?.nb_delta2);
  const nb_dispersion = numero(pais?.nb_dispersion, 3);
  const distribucion: Distribucion = nb_delta1 !== null && nb_delta2 !== null ? "binomial_negativa" : "poisson";
  // Se compara con los deltas sin redondear: con 4 decimales, 0,02497 pasaría por 0,025
  // y la fila diría «dentro del rango» aunque rango_95 deje fuera el valor observado.
  const [d1, d2] =
    distribucion === "binomial_negativa" ? [crudo(pais?.nb_delta1), crudo(pais?.nb_delta2)] : [crudo(pais?.n_delta1), crudo(pais?.n_delta2)];
  const dentro = d1 === null || d2 === null ? null : d1 >= UMBRAL_DELTA && d2 >= UMBRAL_DELTA;

  const mediaCruda = crudo(pais?.n_esperado) ?? Number.NaN;
  const dispersionCruda = pais?.nb_dispersion === null || pais?.nb_dispersion === undefined ? null : Number(pais.nb_dispersion);
  const rango = Number.isFinite(mediaCruda)
    ? rango95(mediaCruda, distribucion === "binomial_negativa" ? dispersionCruda : null)
    : null;

  const conteo = dep ? contarPorUnidad(dep.sismos_json) : null;
  const delMag = emitidos.filter((f) => claveMag(f.mag_min) === claveMag(mag));
  const departamentos: DepartamentoEvaluado[] = delMag
    .filter((f) => f.unidad_tipo === "departamento")
    .map((f) => ({
      unidad: String(f.unidad),
      nombre: nombreLegible(String(f.unidad)),
      probabilidad: numero(f.probabilidad),
      tasa_esperada: numero(f.tasa_esperada),
      n_observado: conteo ? (conteo.get(String(f.unidad)) ?? 0) : null,
    }))
    .sort((a, b) => (a.unidad < b.unidad ? -1 : a.unidad > b.unidad ? 1 : 0));
  const filaPais = delMag.find((f) => f.unidad_tipo === "pais");

  return {
    tipo: pais ? tipoEvaluacion(pais.tipo) : null,
    magnitud: {
      mag_min: mag,
      n_observado: numero(pais?.n_observado, 0),
      n_esperado: numero(pais?.n_esperado),
      distribucion,
      rango_95: rango,
      dentro_del_rango: dentro,
      n_delta1, n_delta2, nb_delta1, nb_delta2, nb_dispersion,
      probabilidad_pais: numero(filaPais?.probabilidad),
      brier_departamentos: numero(dep?.brier),
      l_cuantil_departamentos: numero(dep?.l_cuantil),
      l_cuantil_celdas: numero(celda?.l_cuantil),
      // El ETL guarda la prueba S en la fila de celdas y la M en la del país; si cambia, se toma la primera que llegue.
      s_cuantil: numero(celda?.s_cuantil ?? dep?.s_cuantil ?? pais?.s_cuantil),
      m_cuantil: numero(pais?.m_cuantil ?? celda?.m_cuantil ?? dep?.m_cuantil),
      departamentos,
    },
  };
}

/** Clase de confiabilidad de una probabilidad: [0, 0,1), [0,1, 0,2) … [0,9, 1]. */
export function claseDe(probabilidad: number): number {
  return Math.min(9, Math.max(0, Math.floor(probabilidad * 10 + 1e-9)));
}

/**
 * Resumen de las ventanas definitivas (o en revisión): cuántas hay, cuántas quedaron dentro del rango por
 * magnitud y la confiabilidad de las probabilidades por departamento (pares departamento-ventana por décima).
 */
export function resumirVentanas(ventanas: VentanaEvaluada[], tiposPorMagnitud: Map<string, TipoEvaluacion | null>): ResumenEvaluaciones {
  const porMagnitud = new Map<string, { mag_min: number; ventanas: number; dentro_del_rango: number }>();
  const clases = new Map<string, { mag_min: number; casos: number[]; ocurrio: number[] }>();
  let definitivas = 0;
  for (const v of ventanas) {
    if (esDefinitiva(v.tipo)) definitivas += 1;
    for (const m of v.magnitudes) {
      const tipo = tiposPorMagnitud.get(`${v.emision_id}|${claveMag(m.mag_min)}`) ?? null;
      if (tipo === null || !esDefinitiva(tipo)) continue;
      const clave = claveMag(m.mag_min);
      if (m.dentro_del_rango !== null) {
        const p = porMagnitud.get(clave) ?? { mag_min: m.mag_min, ventanas: 0, dentro_del_rango: 0 };
        p.ventanas += 1;
        if (m.dentro_del_rango) p.dentro_del_rango += 1;
        porMagnitud.set(clave, p);
      }
      for (const d of m.departamentos) {
        if (d.probabilidad === null || d.n_observado === null) continue;
        const c = clases.get(clave) ?? { mag_min: m.mag_min, casos: Array(10).fill(0), ocurrio: Array(10).fill(0) };
        const i = claseDe(d.probabilidad);
        c.casos[i] = (c.casos[i] ?? 0) + 1;
        if (d.n_observado > 0) c.ocurrio[i] = (c.ocurrio[i] ?? 0) + 1;
        clases.set(clave, c);
      }
    }
  }
  const porMag = (a: { mag_min: number }, b: { mag_min: number }) => a.mag_min - b.mag_min;
  return {
    ventanas_definitivas: definitivas,
    por_magnitud: [...porMagnitud.values()].sort(porMag),
    confiabilidad: [...clases.values()].sort(porMag).map((c) => ({
      mag_min: c.mag_min,
      clases: c.casos.flatMap((casos, i) =>
        casos > 0 ? [{ desde: i / 10, hasta: (i + 1) / 10, casos, ocurrio: c.ocurrio[i] ?? 0 }] : []),
    })),
  };
}

/**
 * Ventanas mensuales evaluadas desde `desde` (AAAA-MM, inicio del mes de Lima) o, sin `desde`, las últimas 24;
 * de la más reciente a la más antigua.
 */
export async function consultarEvaluacionesPronostico(db: BaseDatos, desde: string | null): Promise<EvaluacionesPronostico> {
  const valores = desde === null ? ["", VENTANAS_POR_OMISION] : [`${desde}-01T05:00:00Z`, VENTANAS_MAXIMAS];
  const [cabeceras, evaluaciones, emitidos] = await db.varias([
    { sql: SQL_VENTANAS, valores },
    { sql: SQL_EVALUACIONES, valores },
    { sql: SQL_EMITIDOS_EVALUADOS, valores },
  ]);

  // emision_id -> magnitud -> unidad_tipo -> fila
  const evalPorEmision = new Map<string, Map<string, Map<string, FilaEvaluacion>>>();
  for (const f of (evaluaciones ?? []) as unknown as FilaEvaluacion[]) {
    const porMag = evalPorEmision.get(f.emision_id) ?? new Map<string, Map<string, FilaEvaluacion>>();
    const porTipo = porMag.get(claveMag(f.mag_min)) ?? new Map<string, FilaEvaluacion>();
    porTipo.set(f.unidad_tipo, f);
    porMag.set(claveMag(f.mag_min), porTipo);
    evalPorEmision.set(f.emision_id, porMag);
  }
  const emitidosPorEmision = new Map<string, FilaEmitido[]>();
  for (const f of (emitidos ?? []) as unknown as FilaEmitido[]) {
    const lista = emitidosPorEmision.get(String(f.emision_id)) ?? [];
    lista.push(f);
    emitidosPorEmision.set(String(f.emision_id), lista);
  }

  const tiposPorMagnitud = new Map<string, TipoEvaluacion | null>();
  const ventanas: VentanaEvaluada[] = [];
  for (const c of cabeceras ?? []) {
    const emisionId = String(c.emision_id);
    const porMag = evalPorEmision.get(emisionId) ?? new Map<string, Map<string, FilaEvaluacion>>();
    const magnitudes: MagnitudEvaluada[] = [];
    // Tipo de la ventana: el menos firme de sus filas (una sola preliminar la deja como preliminar).
    let tipo: TipoEvaluacion | null = null;
    let evaluado: string | null = null;
    for (const filas of porMag.values()) {
      for (const f of filas.values()) {
        const t = tipoEvaluacion(f.tipo);
        if (tipo === null || ORDEN_TIPO[t] < ORDEN_TIPO[tipo]) tipo = t;
        const fecha = texto(f.evaluado_utc);
        if (fecha !== null && (evaluado === null || fecha > evaluado)) evaluado = fecha;
      }
    }
    const mags = [...porMag.keys()].map(Number).filter(Number.isFinite).sort((a, b) => a - b);
    for (const mag of mags) {
      const { magnitud, tipo: tipoMag } = armarMagnitud(mag, porMag.get(claveMag(mag))!, emitidosPorEmision.get(emisionId) ?? []);
      tiposPorMagnitud.set(`${emisionId}|${claveMag(mag)}`, tipoMag);
      magnitudes.push(magnitud);
    }
    ventanas.push({
      emision_id: emisionId, modelo: String(c.modelo), version: String(c.version),
      ventana_inicio_utc: String(c.ventana_inicio_utc), ventana_fin_utc: String(c.ventana_fin_utc),
      tipo: tipo ?? "preliminar", evaluado_utc: evaluado, magnitudes,
    });
  }
  return { ventanas, resumen: resumirVentanas(ventanas, tiposPorMagnitud) };
}
