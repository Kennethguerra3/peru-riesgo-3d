import { describe, expect, it } from 'vitest';
import {
  ALERTA_POR_DEFECTO,
  COLOR_RIESGO,
  FONDO_ESCENA,
  asegurarContraste,
  colorAlerta,
  colorIcen,
  contraste,
} from '../src/nucleo/colores';
import { alturaPorNivel, nivelMaximo, normalizarNivel } from '../src/nucleo/riesgo';

describe('escala de riesgo', () => {
  it('nivelMaximo toma el nivel más alto con conteo mayor que 0', () => {
    expect(nivelMaximo({ muy_alto: 0, alto: 3, medio: 1, bajo: 0, muy_bajo: 0 })).toBe('Alto');
    expect(nivelMaximo({ muy_alto: 1 })).toBe('Muy Alto');
    expect(nivelMaximo({ muy_bajo: 2 })).toBe('Muy Bajo');
    expect(nivelMaximo({ muy_alto: 0, alto: 0 })).toBeNull();
  });

  it('normalizarNivel acepta mayúsculas y espacios', () => {
    expect(normalizarNivel('MUY ALTO')).toBe('Muy Alto');
    expect(normalizarNivel(' medio ')).toBe('Medio');
    expect(normalizarNivel('otro')).toBeNull();
    expect(normalizarNivel(null)).toBeNull();
  });

  it('altura por nivel: Muy Alto 6, Alto 4, Medio 2, resto 1; apagada = 1', () => {
    expect(alturaPorNivel('Muy Alto', true)).toBe(6);
    expect(alturaPorNivel('Alto', true)).toBe(4);
    expect(alturaPorNivel('Medio', true)).toBe(2);
    expect(alturaPorNivel('Bajo', true)).toBe(1);
    expect(alturaPorNivel('Muy Bajo', true)).toBe(1);
    expect(alturaPorNivel(null, true)).toBe(1);
    expect(alturaPorNivel('Muy Alto', false)).toBe(1);
  });

  it('cada color de riesgo tiene contraste de al menos 3:1 con el fondo de la escena', () => {
    for (const color of Object.values(COLOR_RIESGO)) {
      expect(contraste(color, FONDO_ESCENA)).toBeGreaterThanOrEqual(3);
    }
  });
});

describe('colores', () => {
  it('contraste: blanco sobre negro es 21', () => {
    expect(contraste('#ffffff', '#000000')).toBeCloseTo(21, 5);
  });

  it('asegurarContraste aclara un color oscuro hasta 3:1 y deja igual uno que ya cumple', () => {
    const oscuro = asegurarContraste('#102030', FONDO_ESCENA, 3);
    expect(contraste(oscuro, FONDO_ESCENA)).toBeGreaterThanOrEqual(3);
    expect(asegurarContraste('#f9a825', FONDO_ESCENA, 3)).toBe('#f9a825');
  });

  it('colorAlerta usa los colores de nivelesAlerta (con contraste suficiente)', () => {
    const niveles = [
      { nivel: 'verde', mag_min: 0, mag_max: 4.5, color: '#2e7d32', nota: null },
      { nivel: 'rojo', mag_min: 6, mag_max: null, color: '#c62828', nota: null },
    ];
    expect(colorAlerta('verde', niveles)).toBe('#2e7d32');
    expect(colorAlerta('ROJO', niveles)).toBe('#c62828');
    for (const n of ALERTA_POR_DEFECTO) {
      expect(contraste(colorAlerta(n.nivel, ALERTA_POR_DEFECTO), FONDO_ESCENA)).toBeGreaterThanOrEqual(3);
    }
  });

  it('colorAlerta solo acepta #rgb o #rrggbb; cualquier otra cosa usa el color por omisión', () => {
    const malo = [
      { nivel: 'verde', mag_min: 0, mag_max: 4.5, color: '#ffffff url(https://x)', nota: null },
      { nivel: 'amarillo', mag_min: 4.5, mag_max: 6, color: 'red', nota: null },
      { nivel: 'rojo', mag_min: 6, mag_max: null, color: '#c6282', nota: null },
      { nivel: 'otro', mag_min: 0, mag_max: null, color: 'javascript:alert(1)', nota: null },
    ];
    expect(colorAlerta('verde', malo)).toBe('#2e7d32');
    expect(colorAlerta('amarillo', malo)).toBe('#f9a825');
    expect(colorAlerta('rojo', malo)).toBe('#c62828');
    expect(colorAlerta('otro', malo)).toMatch(/^#[0-9a-f]{6}$/i);
    expect(colorAlerta('verde', [{ ...malo[0]!, color: '#ABC' }])).toMatch(/^#[0-9a-f]{3,6}$/i);
  });

  it('colorIcen: azul en -1,5 o menos, blanco en 0, rojo en 2,5 o más', () => {
    expect(colorIcen(-3)).toEqual(colorIcen(-1.5));
    expect(colorIcen(0)).toEqual([1, 1, 1]);
    expect(colorIcen(4)).toEqual(colorIcen(2.5));
    const [r, , b] = colorIcen(-1.5);
    expect(b).toBeGreaterThan(r);
    const [r2, , b2] = colorIcen(2.5);
    expect(r2).toBeGreaterThan(b2);
  });
});
