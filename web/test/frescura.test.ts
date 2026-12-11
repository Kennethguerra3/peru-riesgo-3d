import { describe, expect, it } from 'vitest';
import { estaAtrasada, umbralMs } from '../src/app/frescura';
import { formatearEntero, formatearFechaLima, formatearNumero } from '../src/app/formato';
import type { SaludFuente } from '../src/nucleo/tipos';

const MIN = 60_000;
const HORA = 60 * MIN;
const DIA = 24 * HORA;
const AHORA = Date.parse('2026-12-11T17:00:00Z');

function salud(fuente: string, haceMs: number, desactualizada = 0): SaludFuente {
  const exito = new Date(AHORA - haceMs).toISOString();
  return {
    fuente,
    nombre: fuente,
    estado: 'ok',
    ultimo_intento_utc: exito,
    ultimo_exito_utc: exito,
    fecha_ultimo_dato_utc: exito,
    desactualizada,
  };
}

describe('umbrales de frescura', () => {
  const casos: [string, number][] = [
    ['S1', 60 * MIN],
    ['S2', 60 * MIN],
    ['SISMOS', 60 * MIN],
    ['S13', 12 * HORA],
    ['S8', 24 * HORA],
    ['S15', 48 * HORA],
    ['S6', 45 * DIA],
    ['S7', 45 * DIA],
    ['S4b', 14 * DIA],
    ['S16', 7 * DIA],
    ['S12', 7 * DIA],
  ];

  it.each(casos)('%s tiene umbral %d ms', (fuente, umbral) => {
    expect(umbralMs(fuente)).toBe(umbral);
  });

  it.each(casos)('%s pasa a "atrasada" justo después de su umbral', (fuente, umbral) => {
    expect(estaAtrasada(salud(fuente, umbral), AHORA)).toBe(false);
    expect(estaAtrasada(salud(fuente, umbral + 1000), AHORA)).toBe(true);
  });

  it('desactualizada = 1 la marca atrasada aunque sea reciente', () => {
    expect(estaAtrasada(salud('S1', MIN, 1), AHORA)).toBe(true);
  });

  it('sin ningún éxito registrado está atrasada', () => {
    expect(estaAtrasada({ ...salud('S1', MIN), ultimo_exito_utc: null }, AHORA)).toBe(true);
  });
});

describe('formato', () => {
  it('fecha y hora de Lima con formato 11/12/2026 14:35', () => {
    expect(formatearFechaLima('2026-12-11T19:35:00Z')).toBe('11/12/2026 14:35');
    expect(formatearFechaLima('2026-01-02T03:04:00Z')).toBe('01/01/2026 22:04');
    expect(formatearFechaLima(null)).toBe('—');
  });

  it('números con coma decimal', () => {
    expect(formatearNumero(4.56, 1)).toBe('4,6');
    expect(formatearNumero(-0.25, 2)).toBe('−0,25');
    expect(formatearNumero(null, 1)).toBe('—');
  });

  it('enteros sin coma de miles: 2000 y 12 345 con espacio fino', () => {
    expect(formatearEntero(2000)).toBe('2000');
    expect(formatearEntero(12345)).toBe('12 345');
    expect(formatearEntero(1234567)).toBe('1 234 567');
  });
});
