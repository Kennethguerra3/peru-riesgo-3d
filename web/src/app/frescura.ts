import type { SaludFuente } from '../nucleo/tipos';

const MIN = 60_000;
const HORA = 60 * MIN;
const DIA = 24 * HORA;

/**
 * Frecuencia de lectura de cada fuente, igual que `dim_fuente.frecuencia` (etl/load/semillas.py).
 * SISMOS, ESQUEMA y dengue_hist no están en `dim_fuente`: SISMOS corre con S1 y S2, y las otras dos son cargas únicas.
 * El tablero de Power BI aplica las mismas reglas (tabla "Salud de fuentes", columnas "Tipo de carga" y "Umbral (minutos)").
 */
export const FRECUENCIAS: Readonly<Record<string, string>> = {
  S1: 'Cada 15 min',
  S2: 'Cada 15 min',
  SISMOS: 'Cada 15 min',
  S3: 'Una vez (carga inicial)',
  S4: 'No se usa',
  S4b: 'Semanal',
  S5: 'Carga manual',
  S6: 'Diaria (el dato es mensual)',
  S7: 'Diaria (el dato es mensual o trimestral)',
  S8: 'Cada 12 h',
  S11: 'Una vez',
  S12: 'Cada 6 h',
  S13: 'Cada 6 h',
  S14: 'Cada 6 h',
  S15: 'Diaria, después del corte de las 08:00 de Lima',
  S16: 'Diaria',
  ESQUEMA: 'Una vez',
  dengue_hist: 'Una vez',
};

/** Umbral cuando la frecuencia no se reconoce o la fuente no está en la lista. */
const UMBRAL_OTRAS = 7 * DIA;

export type EstadoFrescura = 'al_dia' | 'atrasada' | 'carga_unica';

/** Una fuente que se carga una vez o a mano no tiene umbral: su frescura no se evalúa. */
export function esCargaUnica(frecuencia: string | null | undefined): boolean {
  const f = (frecuencia ?? '').trim().toLowerCase();
  return f.startsWith('una vez') || f.startsWith('carga manual') || f.startsWith('no se usa');
}

/** Tiempo máximo sin un éxito según la frecuencia de lectura; `null` en las cargas únicas. */
export function umbralDeFrecuencia(frecuencia: string | null | undefined): number | null {
  if (esCargaUnica(frecuencia)) return null;
  const f = (frecuencia ?? '').trim().toLowerCase();
  if (f.includes('mensual') || f.includes('trimestral')) return 45 * DIA;
  if (f.startsWith('cada 15 min')) return 60 * MIN;
  if (f.startsWith('cada 6 h')) return 12 * HORA;
  if (f.startsWith('cada 12 h')) return 24 * HORA;
  if (f.startsWith('diaria')) return 48 * HORA;
  if (f.startsWith('semanal')) return 14 * DIA;
  return UMBRAL_OTRAS;
}

/** Umbral de una fuente por su código; `null` si es una carga única. */
export function umbralMs(fuente: string): number | null {
  return umbralDeFrecuencia(FRECUENCIAS[fuente]);
}

/**
 * `carga_unica` si la fuente se carga una vez o a mano; `atrasada` si su último éxito supera el umbral,
 * si no tiene éxito registrado o si `desactualizada = 1`; si no, `al_dia`.
 */
export function estadoFrescura(s: SaludFuente, ahora: number): EstadoFrescura {
  const umbral = umbralMs(s.fuente);
  if (umbral === null) return 'carga_unica';
  if (s.desactualizada === 1) return 'atrasada';
  if (!s.ultimo_exito_utc) return 'atrasada';
  const exito = Date.parse(s.ultimo_exito_utc);
  if (!Number.isFinite(exito)) return 'atrasada';
  return ahora - exito > umbral ? 'atrasada' : 'al_dia';
}

export function estaAtrasada(s: SaludFuente, ahora: number): boolean {
  return estadoFrescura(s, ahora) === 'atrasada';
}
