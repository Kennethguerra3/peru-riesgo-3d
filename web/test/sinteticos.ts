// Datos de PRUEBA sintéticos. No vienen de ninguna fuente real ni se publican:
// sirven para las pruebas y para la página de desarrollo (npm run dev).
import departamentosJson from './datos/departamentos.json';
import type {
  FeatureCollection,
  NivelRiesgo,
  ResumenRiesgo,
  Sismo,
  Snapshot,
} from '../src/nucleo/tipos';

export const NOTA_PRUEBA =
  'Datos de prueba sintéticos generados para pruebas y desarrollo. No son datos reales.';

const NIVELES: NivelRiesgo[] = ['Muy Alto', 'Alto', 'Medio', 'Bajo', 'Muy Bajo'];

/** Generador pseudoaleatorio determinista (mulberry32). */
export function aleatorio(semilla: number): () => number {
  let a = semilla >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Geometría real simplificada de los 25 departamentos (sin conteos de riesgo). */
export function departamentosBase(): FeatureCollection {
  return structuredClone(departamentosJson as unknown as FeatureCollection);
}

/** Conteos de riesgo sintéticos por departamento. */
export function resumenesSinteticos(semilla = 7): ResumenRiesgo[] {
  const r = aleatorio(semilla);
  return departamentosBase().features.map((f) => {
    const n = (max: number) => Math.floor(r() * max);
    const muy_alto = r() < 0.35 ? n(12) : 0;
    const alto = r() < 0.6 ? n(20) : 0;
    const medio = n(25);
    const bajo = n(30);
    const muy_bajo = n(10);
    return {
      dep: f.properties.dep,
      departamento: f.properties.departamento,
      muy_alto,
      alto,
      medio,
      bajo,
      muy_bajo,
      total: muy_alto + alto + medio + bajo + muy_bajo,
    };
  });
}

function nivelMaxDe(r: ResumenRiesgo): NivelRiesgo | null {
  if (r.muy_alto > 0) return 'Muy Alto';
  if (r.alto > 0) return 'Alto';
  if (r.medio > 0) return 'Medio';
  if (r.bajo > 0) return 'Bajo';
  if (r.muy_bajo > 0) return 'Muy Bajo';
  return null;
}

/** Igual que /api/v1/riesgos.geojson, con conteos sintéticos. */
export function geoSintetico(semilla = 7): FeatureCollection {
  const geo = departamentosBase();
  const resumenes = new Map(resumenesSinteticos(semilla).map((r) => [r.dep, r]));
  for (const f of geo.features) {
    const r = resumenes.get(f.properties.dep);
    if (!r) continue;
    Object.assign(f.properties, {
      muy_alto: r.muy_alto,
      alto: r.alto,
      medio: r.medio,
      bajo: r.bajo,
      muy_bajo: r.muy_bajo,
      total: r.total,
      nivel_max: nivelMaxDe(r),
    });
  }
  return geo;
}

function centroides(): { dep: string; lat: number; lon: number }[] {
  return departamentosBase().features.map((f) => {
    const g = f.geometry;
    const anillo =
      g?.type === 'Polygon' ? g.coordinates[0] : g?.type === 'MultiPolygon' ? g.coordinates[0]?.[0] : undefined;
    let lat = 0;
    let lon = 0;
    const puntos = anillo ?? [];
    for (const p of puntos) {
      lon += p[0] ?? 0;
      lat += p[1] ?? 0;
    }
    const n = Math.max(puntos.length, 1);
    return { dep: f.properties.dep, lat: lat / n, lon: lon / n };
  });
}

function isoUtc(ms: number): string {
  return new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
}

function isoLima(ms: number): string {
  return new Date(ms - 5 * 3600_000).toISOString().replace(/\.\d{3}Z$/, '-05:00');
}

export interface OpcionesSismos {
  cantidad: number;
  semilla?: number;
  ahora?: number;
}

/** Sismos sintéticos en el Perú y su mar, de los últimos 30 días, más recientes primero. */
export function sismosSinteticos({ cantidad, semilla = 1, ahora = Date.now() }: OpcionesSismos): Sismo[] {
  const r = aleatorio(semilla);
  const cents = centroides();
  const lista: Sismo[] = [];
  for (let i = 0; i < cantidad; i++) {
    const lat = -0.5 - r() * 18;
    const lon = -82.5 + r() * 13.8;
    const costa = -80.5 - 0.682 * (lat + 3.5);
    const enMar = lon < costa;
    let cerca = cents[0]!;
    let mejor = Infinity;
    for (const c of cents) {
      const d = (c.lat - lat) ** 2 + (c.lon - lon) ** 2;
      if (d < mejor) {
        mejor = d;
        cerca = c;
      }
    }
    const mag = Math.min(8, Math.round((3 + -Math.log(1 - r()) * 0.7) * 10) / 10);
    const prof = Math.min(650, Math.round(enMar ? 8 + r() * 40 : 15 + (lon - costa) * 45 + r() * 30));
    // Unos pocos sismos en las últimas 24 h para ver los anillos de onda.
    const atras = i < Math.max(3, cantidad * 0.04) ? r() * 86_000_000 : r() * 30 * 86_400_000;
    const ms = ahora - atras;
    const nivel_alerta = mag >= 6 ? 'rojo' : mag >= 4.5 ? 'amarillo' : 'verde';
    const nivel = r() < 0.15 ? null : NIVELES[Math.floor(r() * NIVELES.length)]!;
    const n = String(1 + Math.floor(r() * 9)).padStart(2, '0');
    lista.push({
      id: `prueba-${semilla}-${i}`,
      fecha_utc: isoUtc(ms),
      fecha_lima: isoLima(ms),
      lat: Math.round(lat * 1000) / 1000,
      lon: Math.round(lon * 1000) / 1000,
      prof_km: prof,
      mag,
      nivel_alerta,
      ubigeo: `${cerca.dep}01${n}`,
      departamento: null,
      provincia: 'Provincia de prueba',
      distrito: `Distrito de prueba ${n}`,
      en_mar: enMar ? 1 : 0,
      fuente: r() < 0.5 ? 'IGP' : 'USGS',
      url: 'https://ultimosismo.igp.gob.pe/',
      nivel_riesgo: nivel,
    });
  }
  lista.sort((a, b) => (a.fecha_utc < b.fecha_utc ? 1 : -1));
  return lista;
}

export interface OpcionesSnapshot {
  cantidad?: number;
  semilla?: number;
  ahora?: number;
  icen?: number | null;
}

/** Snapshot sintético con la forma de /api/v1/snapshot y un campo `_nota`. */
export function snapshotSintetico({
  cantidad = 400,
  semilla = 1,
  ahora = Date.now(),
  icen = 0.72,
}: OpcionesSnapshot = {}): Snapshot {
  const sismos = sismosSinteticos({ cantidad, semilla, ahora });
  const hace = (ms: number) => isoUtc(ahora - ms);
  const min = 60_000;
  const hora = 60 * min;
  const dia = 24 * hora;
  return {
    _nota: NOTA_PRUEBA,
    sismos,
    ultimoSismo: sismos[0] ?? null,
    enso: {
      icen: icen === null ? null : { anio: 2026, periodo: '2026-10', mes: 10, valor: icen },
      icenAnterior: icen === null ? null : { anio: 2026, periodo: '2026-09', mes: 9, valor: 0.41 },
      roni: null,
      rnino34: null,
    },
    enfen: {
      anio: 2026,
      numero: 99,
      fecha: '2026-11-28',
      estado: 'Estado de prueba',
      frase_literal: 'Comunicado de prueba (sintético).',
      url: 'https://www.senamhi.gob.pe/?p=fenomeno-el-nino',
    },
    avisos: [],
    riesgos: resumenesSinteticos(semilla + 6),
    dengue: null,
    nivelesAlerta: [
      { nivel: 'verde', mag_min: 0, mag_max: 4.5, color: '#2e7d32', nota: 'referencial, no oficial del IGP' },
      { nivel: 'amarillo', mag_min: 4.5, mag_max: 6, color: '#f9a825', nota: 'referencial, no oficial del IGP' },
      { nivel: 'rojo', mag_min: 6, mag_max: null, color: '#c62828', nota: 'referencial, no oficial del IGP' },
    ],
    lastUpdated: hace(5 * min),
    sourceHealth: [
      { fuente: 'S1', nombre: 'USGS FDSN, sismos', estado: 'ok', ultimo_intento_utc: hace(5 * min), ultimo_exito_utc: hace(5 * min), fecha_ultimo_dato_utc: hace(30 * min), desactualizada: 0 },
      { fuente: 'S2', nombre: 'IGP CENSIS, sismos reportados', estado: 'error', ultimo_intento_utc: hace(5 * min), ultimo_exito_utc: hace(3 * hora), fecha_ultimo_dato_utc: hace(3 * hora), desactualizada: 0 },
      { fuente: 'S6', nombre: 'ICEN, índice costero El Niño (IGP)', estado: 'ok', ultimo_intento_utc: hace(hora), ultimo_exito_utc: hace(hora), fecha_ultimo_dato_utc: hace(20 * dia), desactualizada: 0 },
      { fuente: 'S8', nombre: 'ENFEN, estado de alerta y comunicado oficial', estado: 'ok', ultimo_intento_utc: hace(2 * hora), ultimo_exito_utc: hace(2 * hora), fecha_ultimo_dato_utc: hace(5 * dia), desactualizada: 0 },
      { fuente: 'S4b', nombre: 'FONDES, distritos en peligro o riesgo (CENEPRED/SIGRID)', estado: 'ok', ultimo_intento_utc: hace(dia), ultimo_exito_utc: hace(3 * dia), fecha_ultimo_dato_utc: hace(10 * dia), desactualizada: 0 },
    ],
    mock: false,
  };
}
