// Conversión del DataView de Power BI (mapeo de tabla) a los sismos que dibuja la escena.
// Power BI entrega solo las filas que pasan los filtros del informe (filtrado cruzado incluido).
import { ALERTA_POR_DEFECTO } from '../../web/src/nucleo/colores';
import type { NivelAlerta, Sismo } from '../../web/src/nucleo/tipos';
import { codigoDepartamento, departamentoEnPunto, nombreDepartamento } from './departamentos';

/** Igual que dataReductionAlgorithm.top.count en capabilities.json. */
export const LIMITE_FILAS = 5000;

export type Rol = 'id' | 'fecha' | 'latitud' | 'longitud' | 'magnitud' | 'profundidad' | 'lugar' | 'departamento';

const OBLIGATORIOS: Rol[] = ['latitud', 'longitud'];

/** Lo que se usa del DataView. powerbi.DataView cumple esta forma. */
export interface VistaDatos {
  table?: {
    columns?: { displayName?: string; roles?: { [rol: string]: boolean } }[];
    rows?: unknown[][];
  } | null;
  metadata?: { segment?: unknown } | null;
}

export interface SismoVisual extends Sismo {
  /** Texto del lugar tal como viene del informe. */
  lugar: string | null;
}

export interface ResultadoConversion {
  sismos: SismoVisual[];
  /** Filas recibidas. */
  filas: number;
  /** Filas sin coordenadas válidas (nulas o fuera de rango): no se dibujan. */
  descartadas: number;
  /** Sismos dibujados sin magnitud (esfera mínima y color neutro). */
  sinMagnitud: number;
  /** Se alcanzó el límite de filas o Power BI mandó solo una parte de los datos. */
  recortado: boolean;
  /** Roles obligatorios sin campo asignado. */
  faltan: Rol[];
}

export interface OpcionesConversion {
  limite?: number;
}

/** Nivel de alerta referencial por magnitud (verde < 4,5 ≤ amarillo < 6 ≤ rojo). */
export function nivelPorMagnitud(mag: number | null, niveles: readonly NivelAlerta[] = ALERTA_POR_DEFECTO): string | null {
  if (mag === null || !Number.isFinite(mag)) return null;
  const n = niveles.find((x) => (x.mag_min === null || mag >= x.mag_min) && (x.mag_max === null || mag < x.mag_max));
  return n?.nivel ?? null;
}

/** Número desde un valor de Power BI. Acepta texto con coma o punto decimal y el signo menos tipográfico. */
function numero(valor: unknown): number | null {
  if (typeof valor === 'number') return Number.isFinite(valor) ? valor : null;
  if (typeof valor !== 'string') return null;
  const texto = valor.trim().replace('−', '-').replace(',', '.');
  if (!/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(texto)) return null;
  const n = Number(texto);
  return Number.isFinite(n) ? n : null;
}

function texto(valor: unknown): string | null {
  if (valor === null || valor === undefined) return null;
  const t = String(valor).trim();
  return t === '' ? null : t;
}

function esFecha(valor: unknown): valor is Date {
  return Object.prototype.toString.call(valor) === '[object Date]';
}

/**
 * Fecha ISO UTC. Power BI entrega las columnas de fecha y hora como Date con la hora de reloj
 * de la columna en la zona del navegador: se leen sus partes locales como hora UTC.
 * Un texto sin zona horaria se toma como UTC.
 */
function fechaUtc(valor: unknown): string {
  if (esFecha(valor)) {
    if (!Number.isFinite(valor.getTime())) return '';
    return new Date(
      Date.UTC(
        valor.getFullYear(),
        valor.getMonth(),
        valor.getDate(),
        valor.getHours(),
        valor.getMinutes(),
        valor.getSeconds(),
        valor.getMilliseconds(),
      ),
    ).toISOString();
  }
  const t = texto(valor);
  if (!t) return '';
  const conZona = /(z|[+-]\d{2}:?\d{2})$/i.test(t);
  const ms = Date.parse(conZona ? t : `${t.replace(' ', 'T')}Z`);
  return Number.isFinite(ms) ? new Date(ms).toISOString() : '';
}

function indices(columnas: NonNullable<NonNullable<VistaDatos['table']>['columns']>): Partial<Record<Rol, number>> {
  const mapa: Partial<Record<Rol, number>> = {};
  columnas.forEach((c, i) => {
    for (const [rol, activo] of Object.entries(c.roles ?? {})) {
      if (activo && mapa[rol as Rol] === undefined) mapa[rol as Rol] = i;
    }
  });
  return mapa;
}

/** Convierte las filas del DataView en sismos. No inventa datos: lo que falta queda en null. */
export function convertirDataView(vista: VistaDatos | null | undefined, opciones: OpcionesConversion = {}): ResultadoConversion {
  const limite = opciones.limite ?? LIMITE_FILAS;
  const columnas = vista?.table?.columns ?? [];
  const filas = vista?.table?.rows ?? [];
  const idx = indices(columnas);
  const faltan = OBLIGATORIOS.filter((r) => idx[r] === undefined);
  const resultado: ResultadoConversion = {
    sismos: [],
    filas: filas.length,
    descartadas: 0,
    sinMagnitud: 0,
    recortado: Boolean(vista?.metadata?.segment) || filas.length >= limite,
    faltan,
  };
  if (faltan.length) return resultado;

  const valor = (fila: unknown[], rol: Rol): unknown => {
    const i = idx[rol];
    return i === undefined ? null : fila[i];
  };
  const vistos = new Set<string>();

  for (let i = 0; i < filas.length; i++) {
    const fila = filas[i];
    if (!Array.isArray(fila)) {
      resultado.descartadas++;
      continue;
    }
    const lat = numero(valor(fila, 'latitud'));
    const lon = numero(valor(fila, 'longitud'));
    if (lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
      resultado.descartadas++;
      continue;
    }
    const id = texto(valor(fila, 'id')) ?? `fila-${i + 1}`;
    if (vistos.has(id)) continue;
    if (resultado.sismos.length >= limite) {
      resultado.recortado = true;
      break;
    }
    vistos.add(id);

    const mag = numero(valor(fila, 'magnitud'));
    if (mag === null) resultado.sinMagnitud++;
    const dep = codigoDepartamento(valor(fila, 'departamento')) ?? departamentoEnPunto(lat, lon);
    resultado.sismos.push({
      id,
      fecha_utc: fechaUtc(valor(fila, 'fecha')),
      fecha_lima: null,
      lat,
      lon,
      prof_km: numero(valor(fila, 'profundidad')),
      mag,
      nivel_alerta: nivelPorMagnitud(mag),
      ubigeo: dep,
      departamento: nombreDepartamento(dep),
      provincia: null,
      distrito: null,
      en_mar: null,
      fuente: null,
      url: null,
      nivel_riesgo: null,
      lugar: texto(valor(fila, 'lugar')),
    });
  }
  return resultado;
}
