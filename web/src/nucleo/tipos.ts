// Contrato de datos de la API de la Fase 2 (/api/v1/snapshot y /api/v1/riesgos.geojson).
// Ver docs/superpowers/plans/2026-12-11-fase2-api.md.

export type NivelRiesgo = 'Muy Alto' | 'Alto' | 'Medio' | 'Bajo' | 'Muy Bajo';

export interface Sismo {
  id: string;
  fecha_utc: string;
  fecha_lima: string | null;
  lat: number;
  lon: number;
  prof_km: number | null;
  mag: number | null;
  nivel_alerta: string | null;
  ubigeo: string | null;
  departamento: string | null;
  provincia: string | null;
  distrito: string | null;
  en_mar: number | null;
  fuente: string | null;
  url: string | null;
  /** Nivel de riesgo del distrito del epicentro. */
  nivel_riesgo: NivelRiesgo | null;
}

export interface Indice {
  anio: number;
  periodo: string;
  mes: number | null;
  valor: number | null;
}

export interface Enso {
  icen: Indice | null;
  icenAnterior: Indice | null;
  roni: Indice | null;
  rnino34: Indice | null;
}

export interface Enfen {
  anio: number;
  numero: number;
  fecha: string | null;
  estado: string | null;
  frase_literal: string | null;
  url: string | null;
}

export interface Aviso {
  anio: number;
  nro_aviso: number;
  titulo: string | null;
  nivel: string | null;
  inicio_utc: string | null;
  fin_utc: string | null;
  ubigeos: string[];
  url: string | null;
}

export interface ResumenRiesgo {
  dep: string;
  departamento: string | null;
  muy_alto: number;
  alto: number;
  medio: number;
  bajo: number;
  muy_bajo: number;
  total: number;
}

export interface Dengue {
  fecha_corte: string;
  total_casos: number;
  fallecidos: number;
}

export interface NivelAlerta {
  nivel: string;
  mag_min: number | null;
  mag_max: number | null;
  color: string | null;
  nota: string | null;
}

export interface SaludFuente {
  fuente: string;
  nombre: string | null;
  estado: string | null;
  ultimo_intento_utc: string | null;
  ultimo_exito_utc: string | null;
  fecha_ultimo_dato_utc: string | null;
  desactualizada: number | null;
}

export interface Snapshot {
  sismos: Sismo[];
  ultimoSismo: Sismo | null;
  enso: Enso;
  enfen: Enfen | null;
  avisos: Aviso[];
  riesgos: ResumenRiesgo[];
  dengue: Dengue | null;
  nivelesAlerta: NivelAlerta[];
  lastUpdated: string | null;
  sourceHealth: SaludFuente[];
  mock: boolean;
  /** Solo en la copia guardada en mock/peru_sample.json. */
  copiado_utc?: string;
  /** Solo en datos de prueba sintéticos. */
  _nota?: string;
}

// --- GeoJSON mínimo (sin depender de @types/geojson) ---

export type Posicion = number[];
export type Anillo = Posicion[];

export interface GeometriaPoligono {
  type: 'Polygon';
  coordinates: Anillo[];
}

export interface GeometriaMultiPoligono {
  type: 'MultiPolygon';
  coordinates: Anillo[][];
}

export interface PropiedadesRiesgo {
  dep: string;
  departamento: string;
  muy_alto?: number;
  alto?: number;
  medio?: number;
  bajo?: number;
  muy_bajo?: number;
  total?: number;
  nivel_max?: NivelRiesgo | null;
}

export interface FeatureDepartamento {
  type: 'Feature';
  properties: PropiedadesRiesgo;
  geometry: GeometriaPoligono | GeometriaMultiPoligono | null;
}

export interface FeatureCollection {
  type: 'FeatureCollection';
  features: FeatureDepartamento[];
}

export interface Filtro {
  /** Magnitud mínima (inclusive). */
  magMin?: number | null;
  /** Código de departamento de 2 dígitos. */
  dep?: string | null;
  /** Fecha de Lima `YYYY-MM-DD`, inclusive. */
  desde?: string | null;
  /** Fecha de Lima `YYYY-MM-DD`, inclusive. */
  hasta?: string | null;
}

export interface Capas {
  departamentos: boolean;
  sismos: boolean;
  nino: boolean;
  extrusion: boolean;
}
