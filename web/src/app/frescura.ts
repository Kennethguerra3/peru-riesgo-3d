import type { SaludFuente } from '../nucleo/tipos';

const MIN = 60_000;
const HORA = 60 * MIN;
const DIA = 24 * HORA;

/** Tiempo máximo desde el último éxito antes de marcar una fuente como atrasada. */
const UMBRALES: Record<string, number> = {
  S1: 60 * MIN,
  S2: 60 * MIN,
  SISMOS: 60 * MIN,
  S13: 12 * HORA,
  S8: 24 * HORA,
  S15: 48 * HORA,
  S6: 45 * DIA,
  S7: 45 * DIA,
  S4b: 14 * DIA,
};
const UMBRAL_OTRAS = 7 * DIA;

export function umbralMs(fuente: string): number {
  return UMBRALES[fuente] ?? UMBRAL_OTRAS;
}

/** Atrasada si su último éxito supera el umbral, si no tiene éxito registrado o si `desactualizada = 1`. */
export function estaAtrasada(s: SaludFuente, ahora: number): boolean {
  if (s.desactualizada === 1) return true;
  if (!s.ultimo_exito_utc) return true;
  const exito = Date.parse(s.ultimo_exito_utc);
  if (!Number.isFinite(exito)) return true;
  return ahora - exito > umbralMs(s.fuente);
}
