import type { NivelRiesgo, ResumenRiesgo } from './tipos';

/** Escala de riesgo de mayor a menor. */
export const NIVELES_RIESGO: readonly NivelRiesgo[] = ['Muy Alto', 'Alto', 'Medio', 'Bajo', 'Muy Bajo'];

export type ClaveRiesgo = NivelRiesgo | 'Sin dato';

/** Leyenda completa, con la categoría sin dato al final. */
export const ESCALA_RIESGO: readonly ClaveRiesgo[] = [...NIVELES_RIESGO, 'Sin dato'];

const CAMPOS: [keyof ResumenRiesgo, NivelRiesgo][] = [
  ['muy_alto', 'Muy Alto'],
  ['alto', 'Alto'],
  ['medio', 'Medio'],
  ['bajo', 'Bajo'],
  ['muy_bajo', 'Muy Bajo'],
];

/** El nivel más alto con conteo mayor que 0, o null. */
export function nivelMaximo(r: Partial<Pick<ResumenRiesgo, 'muy_alto' | 'alto' | 'medio' | 'bajo' | 'muy_bajo'>>): NivelRiesgo | null {
  for (const [campo, nivel] of CAMPOS) {
    const v = r[campo as keyof typeof r];
    if (typeof v === 'number' && v > 0) return nivel;
  }
  return null;
}

/** Acepta "MUY ALTO", " medio ", etc. */
export function normalizarNivel(texto: string | null | undefined): NivelRiesgo | null {
  if (!texto) return null;
  const t = texto.trim().toUpperCase();
  return NIVELES_RIESGO.find((n) => n.toUpperCase() === t) ?? null;
}

/** Altura de extrusión en unidades: Muy Alto 6, Alto 4, Medio 2, resto 1; apagada = 1 para todos. */
export function alturaPorNivel(nivel: NivelRiesgo | null | undefined, extrusion: boolean): number {
  if (!extrusion) return 1;
  switch (nivel) {
    case 'Muy Alto':
      return 6;
    case 'Alto':
      return 4;
    case 'Medio':
      return 2;
    default:
      return 1;
  }
}
