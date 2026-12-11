import { describe, expect, it } from 'vitest';
import { nombreFuente } from '../src/app/catalogos';
import { contraste, COLOR_RIESGO, FONDO_ESCENA } from '../src/nucleo/colores';

describe('nombreFuente', () => {
  it('usa el nombre de dim_fuente cuando viene', () => {
    expect(nombreFuente({ fuente: 'S1', nombre: 'USGS' })).toBe('USGS');
  });

  it('da un nombre legible a las entradas internas sin ficha', () => {
    expect(nombreFuente({ fuente: 'SISMOS', nombre: null })).toBe('Sismos unificados (USGS + IGP)');
    expect(nombreFuente({ fuente: 'ESQUEMA', nombre: null })).toBe('Esquema de la base');
  });

  it('deja el código si no conoce la fuente', () => {
    expect(nombreFuente({ fuente: 'S99', nombre: null })).toBe('S99');
  });
});

describe('paleta del portafolio', () => {
  it('el fondo de la escena es el índigo del portafolio', () => {
    expect(FONDO_ESCENA).toBe('#170F49');
  });

  it('cada color de riesgo mantiene 3:1 sobre el fondo nuevo', () => {
    for (const color of Object.values(COLOR_RIESGO)) {
      expect(contraste(color, FONDO_ESCENA)).toBeGreaterThanOrEqual(3);
    }
  });
});
