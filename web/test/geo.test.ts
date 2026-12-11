import { describe, expect, it } from 'vitest';
import { geojsonAFormas, latLonToVector3, profundidadAY } from '../src/nucleo/geo';
import type { FeatureDepartamento } from '../src/nucleo/tipos';
import { departamentosBase } from './sinteticos';

describe('latLonToVector3', () => {
  it('el centro (-9.19, -75.015) es el origen', () => {
    const v = latLonToVector3(-9.19, -75.015);
    expect(v.x).toBeCloseTo(0, 9);
    expect(v.y).toBeCloseTo(0, 9);
    expect(v.z).toBeCloseTo(0, 9);
  });

  it('1° al norte da z negativo cercano a -11,06', () => {
    const v = latLonToVector3(-8.19, -75.015);
    expect(v.z).toBeLessThan(0);
    expect(v.z).toBeCloseTo(-11.057, 2);
    expect(v.x).toBeCloseTo(0, 9);
  });

  it('1° al este da x positivo cercano a 10,99', () => {
    const v = latLonToVector3(-9.19, -74.015);
    expect(v.x).toBeGreaterThan(0);
    expect(v.x).toBeCloseTo(10.989, 2);
    expect(v.z).toBeCloseTo(0, 9);
  });

  it('usa alt como y', () => {
    expect(latLonToVector3(-9.19, -75.015, 3.5).y).toBe(3.5);
  });
});

describe('profundidadAY', () => {
  it('convierte km a unidades negativas (10 km por unidad, exageración 0,5)', () => {
    expect(profundidadAY(0)).toBeCloseTo(0, 9);
    expect(profundidadAY(100)).toBe(-5);
    expect(profundidadAY(33)).toBeCloseTo(-1.65, 9);
  });
});

describe('geojsonAFormas', () => {
  const cuadrado = (x0: number, y0: number, l: number) => [
    [x0, y0],
    [x0 + l, y0],
    [x0 + l, y0 + l],
    [x0, y0 + l],
    [x0, y0],
  ];

  it('un Polygon da una forma con sus huecos', () => {
    const f: FeatureDepartamento = {
      type: 'Feature',
      properties: { dep: '99', departamento: 'PRUEBA' },
      geometry: { type: 'Polygon', coordinates: [cuadrado(-76, -10, 2), cuadrado(-75.5, -9.5, 0.5)] },
    };
    const formas = geojsonAFormas(f);
    expect(formas).toHaveLength(1);
    expect(formas[0]!.holes).toHaveLength(1);
    // El anillo cerrado no repite el primer punto.
    expect(formas[0]!.getPoints().length).toBeGreaterThanOrEqual(4);
  });

  it('un MultiPolygon da una forma por polígono, cada una con sus huecos', () => {
    const f: FeatureDepartamento = {
      type: 'Feature',
      properties: { dep: '99', departamento: 'PRUEBA' },
      geometry: {
        type: 'MultiPolygon',
        coordinates: [
          [cuadrado(-76, -10, 2), cuadrado(-75.5, -9.5, 0.5), cuadrado(-75.9, -9.9, 0.2)],
          [cuadrado(-70, -12, 1)],
        ],
      },
    };
    const formas = geojsonAFormas(f);
    expect(formas).toHaveLength(2);
    expect(formas[0]!.holes).toHaveLength(2);
    expect(formas[1]!.holes).toHaveLength(0);
  });

  it('sin geometría no da formas', () => {
    expect(geojsonAFormas({ type: 'Feature', properties: { dep: '99', departamento: 'X' }, geometry: null })).toEqual([]);
  });

  it('descarta anillos sin área (exteriores y huecos) que deja la simplificación', () => {
    const plano = [
      [-75, -10],
      [-74, -10],
      [-75, -10],
      [-75, -10],
    ];
    const f: FeatureDepartamento = {
      type: 'Feature',
      properties: { dep: '99', departamento: 'PRUEBA' },
      geometry: {
        type: 'MultiPolygon',
        coordinates: [[cuadrado(-76, -10, 2), plano, cuadrado(-75.5, -9.5, 0.5)], [plano]],
      },
    };
    const formas = geojsonAFormas(f);
    expect(formas).toHaveLength(1);
    expect(formas[0]!.holes).toHaveLength(1);
  });

  it('con la geometría real de los 25 departamentos da al menos una forma por departamento y se puede extruir', async () => {
    const { ExtrudeGeometry } = await import('three');
    const geo = departamentosBase();
    expect(geo.features).toHaveLength(25);
    for (const f of geo.features) {
      const formas = geojsonAFormas(f);
      const poligonos = f.geometry?.type === 'MultiPolygon' ? f.geometry.coordinates.length : 1;
      expect(formas.length).toBeGreaterThanOrEqual(1);
      expect(formas.length).toBeLessThanOrEqual(poligonos);
      const g = new ExtrudeGeometry(formas, { depth: 1, bevelEnabled: false });
      expect(g.getAttribute('position').count).toBeGreaterThan(0);
      g.dispose();
    }
  });

  it('proyecta el contorno con la misma escala que latLonToVector3 (y de la forma = -z)', () => {
    const f: FeatureDepartamento = {
      type: 'Feature',
      properties: { dep: '99', departamento: 'PRUEBA' },
      geometry: { type: 'Polygon', coordinates: [cuadrado(-75.015, -9.19, 1)] },
    };
    const p = geojsonAFormas(f)[0]!.getPoints();
    const v = latLonToVector3(-8.19, -74.015);
    expect(p.some((q) => Math.abs(q.x - v.x) < 1e-9 && Math.abs(q.y + v.z) < 1e-9)).toBe(true);
  });
});
