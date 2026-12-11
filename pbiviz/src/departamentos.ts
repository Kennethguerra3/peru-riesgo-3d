// Geometría de los 25 departamentos empaquetada en el visual: la misma que sirve la API
// (generada por scripts/generar_departamentos.py a partir de los distritos del INEI).
// El visual no hace llamadas de red.
import departamentosJson from '../../api/src/datos/departamentos.json';
import { nombrePropio } from '../../web/src/app/formato';
import type { Anillo, FeatureCollection } from '../../web/src/nucleo/tipos';

const GEO = departamentosJson as unknown as FeatureCollection;

/** Geometría para la escena (la capa de departamentos solo la lee). */
export function geoDepartamentos(): FeatureCollection {
  return GEO;
}

/** Nombres con tildes; el dato del INEI viene en mayúsculas sin tildes. */
const CON_TILDES: Readonly<Record<string, string>> = {
  '02': 'Áncash',
  '03': 'Apurímac',
  '10': 'Huánuco',
  '12': 'Junín',
  '22': 'San Martín',
};

/** "Junín", " JUNIN " o "junin" → "JUNIN". */
function normalizar(texto: string): string {
  return texto
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toUpperCase()
    .replace(/\s+/g, ' ')
    .trim();
}

const OTROS_NOMBRES: Readonly<Record<string, string>> = {
  'LIMA METROPOLITANA': '15',
  'LIMA PROVINCIAS': '15',
  'PROVINCIA CONSTITUCIONAL DEL CALLAO': '07',
};

const POR_NOMBRE = new Map<string, string>();
const NOMBRES = new Map<string, string>();
for (const f of GEO.features) {
  POR_NOMBRE.set(normalizar(f.properties.departamento), f.properties.dep);
  NOMBRES.set(f.properties.dep, CON_TILDES[f.properties.dep] ?? nombrePropio(f.properties.departamento));
}
for (const [nombre, dep] of Object.entries(OTROS_NOMBRES)) POR_NOMBRE.set(nombre, dep);

/** Nombre del departamento para mostrar (con tildes), o null si el código no existe. */
export function nombreDepartamento(dep: string | null): string | null {
  return dep ? (NOMBRES.get(dep) ?? null) : null;
}

/** Código de 2 dígitos a partir de un ubigeo ("150101", 15) o de un nombre ("Junín"). */
export function codigoDepartamento(valor: unknown): string | null {
  if (valor === null || valor === undefined) return null;
  if (typeof valor === 'number') {
    if (!Number.isInteger(valor) || valor <= 0) return null;
    valor = String(valor).padStart(valor < 100 ? 2 : 6, '0');
  }
  if (typeof valor !== 'string') return null;
  const texto = valor.trim();
  const digitos = /^(\d{2})(\d{4})?$/.exec(texto);
  if (digitos) return NOMBRES.has(digitos[1]!) ? digitos[1]! : null;
  return POR_NOMBRE.get(normalizar(texto)) ?? null;
}

// --- Punto en polígono, con caja envolvente para descartar rápido ---

interface Poligono {
  anillos: Float64Array[];
}

interface Region {
  dep: string;
  caja: [number, number, number, number];
  poligonos: Poligono[];
}

let regiones: Region[] | null = null;

function aPlano(anillo: Anillo): Float64Array {
  const plano = new Float64Array(anillo.length * 2);
  anillo.forEach((p, i) => {
    plano[i * 2] = p[0] ?? Number.NaN;
    plano[i * 2 + 1] = p[1] ?? Number.NaN;
  });
  return plano;
}

function prepararRegiones(): Region[] {
  const lista: Region[] = [];
  for (const f of GEO.features) {
    const g = f.geometry;
    if (!g) continue;
    const poligonos = (g.type === 'Polygon' ? [g.coordinates] : g.coordinates).map((anillos) => ({
      anillos: anillos.map(aPlano),
    }));
    const caja: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity];
    for (const p of poligonos) {
      const exterior = p.anillos[0];
      if (!exterior) continue;
      for (let i = 0; i < exterior.length; i += 2) {
        caja[0] = Math.min(caja[0], exterior[i]!);
        caja[1] = Math.min(caja[1], exterior[i + 1]!);
        caja[2] = Math.max(caja[2], exterior[i]!);
        caja[3] = Math.max(caja[3], exterior[i + 1]!);
      }
    }
    lista.push({ dep: f.properties.dep, caja, poligonos });
  }
  return lista;
}

/** Regla par-impar: cuántas veces un rayo horizontal desde (x, y) cruza el anillo. */
function dentroDeAnillo(x: number, y: number, a: Float64Array): boolean {
  let dentro = false;
  const n = a.length / 2;
  for (let i = 0, j = n - 1; i < n; j = i++) {
    const xi = a[i * 2]!;
    const yi = a[i * 2 + 1]!;
    const xj = a[j * 2]!;
    const yj = a[j * 2 + 1]!;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) dentro = !dentro;
  }
  return dentro;
}

/** Departamento que contiene el punto, o null (mar o fuera del Perú). */
export function departamentoEnPunto(lat: number, lon: number): string | null {
  regiones ??= prepararRegiones();
  for (const r of regiones) {
    const [x0, y0, x1, y1] = r.caja;
    if (lon < x0 || lon > x1 || lat < y0 || lat > y1) continue;
    for (const p of r.poligonos) {
      const [exterior, ...huecos] = p.anillos;
      if (!exterior || !dentroDeAnillo(lon, lat, exterior)) continue;
      if (!huecos.some((h) => dentroDeAnillo(lon, lat, h))) return r.dep;
    }
  }
  return null;
}
