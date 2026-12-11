import type powerbi from 'powerbi-visuals-api';
import { describe, expect, it } from 'vitest';
import { LIMITE_FILAS, convertirDataView, nivelPorMagnitud } from '../src/datos';
import { tabla, type FilaPrueba } from './tablas';

describe('nivelPorMagnitud', () => {
  it('usa los umbrales verde < 4,5 ≤ amarillo < 6 ≤ rojo', () => {
    expect(nivelPorMagnitud(2)).toBe('verde');
    expect(nivelPorMagnitud(4.49)).toBe('verde');
    expect(nivelPorMagnitud(4.5)).toBe('amarillo');
    expect(nivelPorMagnitud(5.99)).toBe('amarillo');
    expect(nivelPorMagnitud(6)).toBe('rojo');
    expect(nivelPorMagnitud(8.1)).toBe('rojo');
  });

  it('sin magnitud no hay nivel', () => {
    expect(nivelPorMagnitud(null)).toBeNull();
    expect(nivelPorMagnitud(Number.NaN)).toBeNull();
  });
});

describe('convertirDataView', () => {
  const completa: FilaPrueba = {
    id: 'igp-2026-0101',
    fecha: '2026-12-11T17:00:00Z',
    latitud: -12.5,
    longitud: -77.3,
    magnitud: 5.2,
    profundidad: 35,
    lugar: '40 km al SO de Lima',
  };

  it('convierte una fila completa en un sismo de la escena', () => {
    const r = convertirDataView(tabla([completa]));
    expect(r.faltan).toEqual([]);
    expect(r.filas).toBe(1);
    expect(r.descartadas).toBe(0);
    expect(r.recortado).toBe(false);
    expect(r.sismos).toHaveLength(1);
    const s = r.sismos[0]!;
    expect(s).toMatchObject({
      id: 'igp-2026-0101',
      fecha_utc: '2026-12-11T17:00:00.000Z',
      lat: -12.5,
      lon: -77.3,
      mag: 5.2,
      prof_km: 35,
      nivel_alerta: 'amarillo',
      lugar: '40 km al SO de Lima',
    });
  });

  it('ubica cada valor por su rol, no por el orden de las columnas', () => {
    const r = convertirDataView(tabla([completa], ['lugar', 'magnitud', 'longitud', 'latitud', 'id']));
    const s = r.sismos[0]!;
    expect(s.lat).toBe(-12.5);
    expect(s.lon).toBe(-77.3);
    expect(s.mag).toBe(5.2);
    expect(s.prof_km).toBeNull();
    expect(s.fecha_utc).toBe('');
    expect(s.lugar).toBe('40 km al SO de Lima');
  });

  it('sin dataView, sin tabla o sin columnas de coordenadas pide los campos que faltan', () => {
    expect(convertirDataView(undefined).faltan).toEqual(['latitud', 'longitud']);
    expect(convertirDataView({}).faltan).toEqual(['latitud', 'longitud']);
    const sinLatitud = convertirDataView(tabla([completa], ['id', 'longitud', 'magnitud']));
    expect(sinLatitud.faltan).toEqual(['latitud']);
    expect(sinLatitud.sismos).toEqual([]);
  });

  it('descarta filas nulas o sin coordenadas y las cuenta', () => {
    const vista = tabla([completa, { ...completa, id: 'b', latitud: null }, { ...completa, id: 'c', longitud: undefined }]);
    vista.table!.rows!.push(null as unknown as unknown[], [] as unknown[], [null, null, null, null, null, null, null]);
    const r = convertirDataView(vista);
    expect(r.sismos.map((s) => s.id)).toEqual(['igp-2026-0101']);
    expect(r.filas).toBe(6);
    expect(r.descartadas).toBe(5);
  });

  it('descarta latitudes y longitudes fuera de rango o no numéricas', () => {
    const filas: FilaPrueba[] = [
      { ...completa, id: 'lat-alta', latitud: 90.5 },
      { ...completa, id: 'lat-baja', latitud: -91 },
      { ...completa, id: 'lon-alta', longitud: 180.01 },
      { ...completa, id: 'lon-baja', longitud: -200 },
      { ...completa, id: 'nan', latitud: Number.NaN },
      { ...completa, id: 'infinito', longitud: Number.POSITIVE_INFINITY },
      { ...completa, id: 'texto', latitud: 'sin dato' },
      { ...completa, id: 'borde', latitud: -90, longitud: 180 },
    ];
    const r = convertirDataView(tabla(filas));
    expect(r.sismos.map((s) => s.id)).toEqual(['borde']);
    expect(r.descartadas).toBe(7);
  });

  it('acepta coordenadas y magnitudes escritas como texto, con coma o punto decimal', () => {
    const r = convertirDataView(tabla([{ ...completa, latitud: '-12,5', longitud: ' -77.3 ', magnitud: '6,0', profundidad: '−10' }]));
    const s = r.sismos[0]!;
    expect(s.lat).toBe(-12.5);
    expect(s.lon).toBe(-77.3);
    expect(s.mag).toBe(6);
    expect(s.nivel_alerta).toBe('rojo');
    expect(s.prof_km).toBe(-10);
  });

  it('conserva el sismo sin magnitud, sin nivel de alerta, y lo cuenta', () => {
    const r = convertirDataView(tabla([{ ...completa, magnitud: null }, { ...completa, id: 'x', magnitud: 'n.d.' }]));
    expect(r.sismos).toHaveLength(2);
    for (const s of r.sismos) {
      expect(s.mag).toBeNull();
      expect(s.nivel_alerta).toBeNull();
    }
    expect(r.sinMagnitud).toBe(2);
    expect(r.descartadas).toBe(0);
  });

  it('una profundidad nula queda como null', () => {
    const r = convertirDataView(tabla([{ ...completa, profundidad: null }]));
    expect(r.sismos[0]!.prof_km).toBeNull();
  });

  it('recorta al límite y avisa; también avisa si llegan justo LIMITE_FILAS filas o un segmento parcial', () => {
    const muchas = (n: number): FilaPrueba[] =>
      Array.from({ length: n }, (_, i) => ({ ...completa, id: `s${i}`, latitud: -5 - (i % 10), longitud: -75 }));

    const recorte = convertirDataView(tabla(muchas(LIMITE_FILAS + 1000)));
    expect(LIMITE_FILAS).toBe(5000);
    expect(recorte.sismos).toHaveLength(LIMITE_FILAS);
    expect(recorte.recortado).toBe(true);
    expect(recorte.sismos[0]!.id).toBe('s0');

    expect(convertirDataView(tabla(muchas(LIMITE_FILAS))).recortado).toBe(true);
    expect(convertirDataView(tabla(muchas(LIMITE_FILAS - 1))).recortado).toBe(false);

    const parcial = tabla(muchas(10));
    parcial.metadata = { segment: {} };
    expect(convertirDataView(parcial).recortado).toBe(true);

    expect(convertirDataView(tabla(muchas(30)), { limite: 20 }).sismos).toHaveLength(20);
  });

  it('cuenta una sola vez las filas con el mismo id', () => {
    const r = convertirDataView(tabla([completa, { ...completa, lugar: 'otro' }, { ...completa, id: 'otro' }]));
    expect(r.sismos.map((s) => s.id)).toEqual(['igp-2026-0101', 'otro']);
    expect(r.sismos[0]!.lugar).toBe('40 km al SO de Lima');
  });

  it('sin columna de id usa una clave interna por fila', () => {
    const r = convertirDataView(tabla([completa, completa], ['latitud', 'longitud']));
    expect(r.sismos.map((s) => s.id)).toEqual(['fila-1', 'fila-2']);
  });

  describe('fecha', () => {
    const fecha = (valor: unknown) => convertirDataView(tabla([{ ...completa, fecha: valor }])).sismos[0]!.fecha_utc;

    it('un Date de Power BI se lee como hora de reloj UTC (la de la columna), sin correr la zona del navegador', () => {
      expect(fecha(new Date(2026, 11, 11, 17, 5, 9))).toBe('2026-12-11T17:05:09.000Z');
    });

    it('un texto sin zona se toma como UTC y uno con zona se respeta', () => {
      expect(fecha('2026-12-11 17:00:00')).toBe('2026-12-11T17:00:00.000Z');
      expect(fecha('2026-12-11T12:00:00-05:00')).toBe('2026-12-11T17:00:00.000Z');
    });

    it('una fecha inválida o ausente queda vacía', () => {
      expect(fecha('ayer')).toBe('');
      expect(fecha(null)).toBe('');
      expect(fecha(new Date(Number.NaN))).toBe('');
    });
  });

  describe('departamento', () => {
    const dep = (valor: unknown, lat = -12.05, lon = -77.04) =>
      convertirDataView(tabla([{ ...completa, latitud: lat, longitud: lon, departamento: valor }])).sismos[0]!;

    it('toma los dos primeros dígitos de un ubigeo', () => {
      expect(dep('08', -12.05, -77.04).ubigeo).toBe('08');
      expect(dep('150101').ubigeo).toBe('15');
      expect(dep(120101).ubigeo).toBe('12');
    });

    it('reconoce el nombre con o sin tildes', () => {
      expect(dep('Junín').ubigeo).toBe('12');
      expect(dep('JUNIN').ubigeo).toBe('12');
      expect(dep('  san martín ').ubigeo).toBe('22');
    });

    it('si falta o no se reconoce, lo deduce de las coordenadas', () => {
      expect(convertirDataView(tabla([{ ...completa, latitud: -13.53, longitud: -71.97 }])).sismos[0]!.ubigeo).toBe('08');
      expect(dep('Atlantis', -16.4, -71.54).ubigeo).toBe('04');
    });

    it('en el mar o fuera del Perú queda sin departamento', () => {
      const s = convertirDataView(tabla([{ ...completa, latitud: -12, longitud: -80 }])).sismos[0]!;
      expect(s.ubigeo).toBeNull();
      expect(s.departamento).toBeNull();
    });

    it('guarda el nombre del departamento con tildes', () => {
      expect(dep('12').departamento).toBe('Junín');
      expect(dep('15').departamento).toBe('Lima');
      expect(dep('17').departamento).toBe('Madre de Dios');
    });
  });
});

it('acepta un DataView de Power BI tal cual (comprobado por tipos)', () => {
  const v: powerbi.DataView = {
    metadata: { columns: [] },
    table: { columns: [{ displayName: 'Latitud', roles: { latitud: true } }], rows: [[1]] },
  };
  expect(convertirDataView(v).faltan).toEqual(['longitud']);
});
