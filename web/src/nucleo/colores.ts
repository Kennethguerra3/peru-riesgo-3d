import type { ClaveRiesgo } from './riesgo';
import type { NivelAlerta } from './tipos';

/** Fondo de la escena: índigo de la paleta del portafolio. */
export const FONDO_ESCENA = '#170F49';
/** Plano del mar, apenas más claro que el fondo. */
export const COLOR_MAR = '#1E1560';
export const COLOR_GRILLA = '#3A3180';
export const COLOR_TIERRA = '#2C2380';
export const COLOR_BORDE_TIERRA = '#9E97FF';
export const COLOR_LINEA_PROFUNDIDAD = '#B9B4EA';

/**
 * Colores de la escala de riesgo. Todos con contraste ≥ 3:1 sobre FONDO_ESCENA
 * (lo comprueba una prueba). La leyenda los acompaña siempre con texto.
 */
export const COLOR_RIESGO: Readonly<Record<ClaveRiesgo, string>> = {
  'Muy Alto': '#E5484D',
  Alto: '#F08A3E',
  Medio: '#E3BE4F',
  Bajo: '#7FB77E',
  'Muy Bajo': '#5FA3C4',
  'Sin dato': '#6E66B8',
};

/** Niveles de alerta por magnitud si el snapshot no los trae (los mismos que siembra el ETL). */
export const ALERTA_POR_DEFECTO: NivelAlerta[] = [
  { nivel: 'verde', mag_min: 0, mag_max: 4.5, color: '#2e7d32', nota: 'referencial, no oficial del IGP' },
  { nivel: 'amarillo', mag_min: 4.5, mag_max: 6, color: '#f9a825', nota: 'referencial, no oficial del IGP' },
  { nivel: 'rojo', mag_min: 6, mag_max: null, color: '#c62828', nota: 'referencial, no oficial del IGP' },
];

const COLOR_ALERTA_DESCONOCIDA = '#B9B4EA';

function aRgb(hex: string): [number, number, number] {
  let h = hex.trim().replace('#', '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  const n = Number.parseInt(h.slice(0, 6), 16);
  if (!Number.isFinite(n)) return [0, 0, 0];
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function aHex([r, g, b]: [number, number, number]): string {
  const c = (v: number) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, '0');
  return `#${c(r)}${c(g)}${c(b)}`;
}

/** Luminancia relativa WCAG 2. */
export function luminancia(hex: string): number {
  const [r, g, b] = aRgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Relación de contraste WCAG 2 entre dos colores. */
export function contraste(a: string, b: string): number {
  const la = luminancia(a);
  const lb = luminancia(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/** Aclara el color hacia el blanco hasta llegar al contraste mínimo con el fondo. */
export function asegurarContraste(hex: string, fondo = FONDO_ESCENA, minimo = 3): string {
  if (contraste(hex, fondo) >= minimo) return hex;
  const rgb = aRgb(hex);
  for (let t = 0.05; t <= 1; t += 0.05) {
    const c = aHex([rgb[0] + (255 - rgb[0]) * t, rgb[1] + (255 - rgb[1]) * t, rgb[2] + (255 - rgb[2]) * t]);
    if (contraste(c, fondo) >= minimo) return c;
  }
  return '#ffffff';
}

const COLOR_HEX = /^#[0-9a-f]{3}([0-9a-f]{3})?$/i;

/** Solo colores hexadecimales #rgb o #rrggbb: el dato externo nunca llega tal cual al CSS. */
export function esColorHex(valor: unknown): valor is string {
  return typeof valor === 'string' && COLOR_HEX.test(valor);
}

/** Color de un nivel de alerta según `nivelesAlerta`, asegurando 3:1 sobre el fondo. */
export function colorAlerta(nivel: string | null | undefined, niveles: readonly NivelAlerta[]): string {
  const clave = (nivel ?? '').trim().toLowerCase();
  const encontrado = niveles.find((n) => typeof n.nivel === 'string' && n.nivel.trim().toLowerCase() === clave);
  const propio = esColorHex(encontrado?.color) ? encontrado.color : null;
  const base = propio ?? ALERTA_POR_DEFECTO.find((n) => n.nivel === clave)?.color ?? COLOR_ALERTA_DESCONOCIDA;
  return asegurarContraste(base, FONDO_ESCENA, 3);
}

const AZUL: [number, number, number] = [0.16, 0.42, 0.85];
const BLANCO: [number, number, number] = [1, 1, 1];
const ROJO: [number, number, number] = [0.86, 0.2, 0.2];

/** Gradiente del ICEN: azul (≤ −1,5) → blanco (0) → rojo (≥ 2,5). Componentes de 0 a 1. */
export function colorIcen(valor: number): [number, number, number] {
  const mezcla = (a: [number, number, number], b: [number, number, number], t: number): [number, number, number] => [
    a[0] + (b[0] - a[0]) * t,
    a[1] + (b[1] - a[1]) * t,
    a[2] + (b[2] - a[2]) * t,
  ];
  if (valor <= 0) {
    const t = Math.min(1, Math.max(0, valor / -1.5));
    return t === 0 ? [...BLANCO] : mezcla(BLANCO, AZUL, t);
  }
  const t = Math.min(1, valor / 2.5);
  return mezcla(BLANCO, ROJO, t);
}

export function cssDeRgb([r, g, b]: [number, number, number]): string {
  return aHex([r * 255, g * 255, b * 255]);
}
