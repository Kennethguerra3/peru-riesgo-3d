import { Color, Matrix4, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { CapaSismos, escalaSismo, fechaLimaDe, filtrarSismos } from '../src/nucleo/capas/sismos';
import { ALERTA_POR_DEFECTO } from '../src/nucleo/colores';
import type { Sismo } from '../src/nucleo/tipos';
import { sismosSinteticos } from './sinteticos';

const AHORA = Date.parse('2026-12-11T17:00:00Z');

function sismo(parcial: Partial<Sismo>): Sismo {
  return {
    id: 'x',
    fecha_utc: '2026-12-10T12:00:00Z',
    fecha_lima: '2026-12-10T07:00:00-05:00',
    lat: -12,
    lon: -77,
    prof_km: 30,
    mag: 4,
    nivel_alerta: 'verde',
    ubigeo: '150101',
    departamento: 'LIMA',
    provincia: 'LIMA',
    distrito: 'LIMA',
    en_mar: 0,
    fuente: 'IGP',
    url: null,
    nivel_riesgo: null,
    ...parcial,
  };
}

describe('escala de los sismos', () => {
  it('sigue 0,6 · 1,5^(mag − 4)', () => {
    expect(escalaSismo(4)).toBeCloseTo(0.6, 9);
    expect(escalaSismo(5)).toBeCloseTo(0.9, 9);
    expect(escalaSismo(6)).toBeCloseTo(1.35, 9);
  });

  it('queda acotada entre 0,3 y 6', () => {
    expect(escalaSismo(0)).toBe(0.3);
    expect(escalaSismo(2)).toBe(0.3);
    expect(escalaSismo(9.5)).toBeCloseTo(5.58, 2);
    expect(escalaSismo(10)).toBe(6);
    expect(escalaSismo(null)).toBe(0.3);
  });
});

describe('color de los sismos', () => {
  it('cada instancia toma el color de su nivel_alerta en nivelesAlerta', () => {
    const capa = new CapaSismos({ reducirMovimiento: true, ahora: () => AHORA });
    const lista = [
      sismo({ id: 'a', nivel_alerta: 'verde', mag: 4 }),
      sismo({ id: 'b', nivel_alerta: 'amarillo', mag: 5 }),
      sismo({ id: 'c', nivel_alerta: 'rojo', mag: 6.5 }),
    ];
    capa.setDatos(lista, ALERTA_POR_DEFECTO);
    const c = new Color();
    const esperado = new Color();
    const visibles = capa.visibles();
    for (let i = 0; i < visibles.length; i++) {
      capa.malla.getColorAt(i, c);
      const nivel = ALERTA_POR_DEFECTO.find((n) => n.nivel === visibles[i]!.nivel_alerta)!;
      esperado.set(nivel.color!);
      expect(c.getHex()).toBe(esperado.getHex());
    }
    capa.dispose();
  });

  it('escala cada instancia según su magnitud', () => {
    const capa = new CapaSismos({ reducirMovimiento: true, ahora: () => AHORA });
    capa.setDatos([sismo({ mag: 6 })], ALERTA_POR_DEFECTO);
    const m = new Matrix4();
    capa.malla.getMatrixAt(0, m);
    const s = new Vector3().setFromMatrixScale(m);
    expect(s.x).toBeCloseTo(1.35, 6);
    capa.dispose();
  });
});

describe('filtros de sismos', () => {
  const lista = sismosSinteticos({ cantidad: 600, semilla: 3, ahora: AHORA });

  it('sin filtro muestra todos', () => {
    const capa = new CapaSismos({ reducirMovimiento: true, ahora: () => AHORA });
    capa.setDatos(lista, ALERTA_POR_DEFECTO);
    expect(capa.malla.count).toBe(600);
    capa.dispose();
  });

  it('magnitud mínima, departamento y fechas dejan el count esperado', () => {
    const capa = new CapaSismos({ reducirMovimiento: true, ahora: () => AHORA });
    capa.setDatos(lista, ALERTA_POR_DEFECTO);
    const geometria = capa.malla.geometry;

    capa.setFiltro({ magMin: 4.5 });
    expect(capa.malla.count).toBe(lista.filter((s) => (s.mag ?? 0) >= 4.5).length);

    capa.setFiltro({ dep: '15' });
    expect(capa.malla.count).toBe(lista.filter((s) => s.ubigeo?.startsWith('15')).length);

    const desde = '2026-11-20';
    const hasta = '2026-11-30';
    capa.setFiltro({ desde, hasta });
    const esperado = lista.filter((s) => fechaLimaDe(s) >= desde && fechaLimaDe(s) <= hasta).length;
    expect(esperado).toBeGreaterThan(0);
    expect(capa.malla.count).toBe(esperado);

    capa.setFiltro({ magMin: 4, dep: '11', desde, hasta: '2026-12-11' });
    expect(capa.malla.count).toBe(
      lista.filter(
        (s) =>
          (s.mag ?? 0) >= 4 &&
          s.ubigeo?.startsWith('11') &&
          fechaLimaDe(s) >= desde &&
          fechaLimaDe(s) <= '2026-12-11',
      ).length,
    );

    // Filtrar no crea geometrías nuevas.
    expect(capa.malla.geometry).toBe(geometria);
    capa.dispose();
  });

  it('las líneas de profundidad siguen al filtro', () => {
    const capa = new CapaSismos({ reducirMovimiento: true, ahora: () => AHORA });
    capa.setDatos(lista, ALERTA_POR_DEFECTO);
    capa.setFiltro({ magMin: 5 });
    expect(capa.lineas.geometry.drawRange.count).toBe(capa.malla.count * 2);
    capa.dispose();
  });

  it('filtrarSismos es puro y respeta los límites inclusivos', () => {
    const a = sismo({ id: 'a', mag: 4.5, fecha_lima: '2026-12-01T23:59:00-05:00' });
    const b = sismo({ id: 'b', mag: 4.4, fecha_lima: '2026-12-02T00:00:00-05:00' });
    expect(filtrarSismos([a, b], { magMin: 4.5 }).map((s) => s.id)).toEqual(['a']);
    expect(filtrarSismos([a, b], { desde: '2026-12-02' }).map((s) => s.id)).toEqual(['b']);
    expect(filtrarSismos([a, b], { hasta: '2026-12-01' }).map((s) => s.id)).toEqual(['a']);
  });

  it('fechaLimaDe usa fecha_lima y, si falta, resta 5 h a fecha_utc', () => {
    expect(fechaLimaDe(sismo({ fecha_lima: '2026-12-01T22:00:00-05:00' }))).toBe('2026-12-01');
    expect(fechaLimaDe(sismo({ fecha_lima: null, fecha_utc: '2026-12-02T03:00:00Z' }))).toBe('2026-12-01');
  });
});
