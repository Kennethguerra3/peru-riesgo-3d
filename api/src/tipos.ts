// Tipos compartidos de la API.

export interface Env {
  // D1 local: solo la usan las pruebas (entorno `pruebas`). En producción no existe.
  DB?: D1Database;
  // PostgreSQL por Hyperdrive (enlace `hyperdrive` en wrangler.jsonc). Si existe, tiene prioridad.
  HYPERDRIVE?: Hyperdrive;
  // PostgreSQL por conexión TCP directa con TLS obligatorio. Es un secreto del Worker
  // (`npx wrangler secret put DATABASE_URL`), con el rol de solo lectura; nunca va en wrangler.jsonc.
  DATABASE_URL?: string;
  // Enlace de límite de solicitudes. Si no existe (algunas pruebas), se omite el límite.
  LIMITE?: RateLimit;
  ORIGENES_PERMITIDOS?: string;
  ASSETS?: Fetcher;
  // Workers KV donde /api/v1/clima guarda 15 min el tiempo de Open-Meteo. Opcional: sin él, solo memoria.
  CLIMA?: KVNamespace;
  // Token de GitHub para pedir los flujos del ETL desde el cron del Worker (src/disparador.ts). Secreto del
  // Worker (`npx wrangler secret put GITHUB_DISPATCH_TOKEN`); nunca va en wrangler.jsonc.
  GITHUB_DISPATCH_TOKEN?: string;
}

export type NivelRiesgo = "Muy Alto" | "Alto" | "Medio" | "Bajo" | "Muy Bajo";

export interface Sismo {
  id: string;
  fecha_utc: string | null;
  fecha_lima: string | null;
  lat: number | null;
  lon: number | null;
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
  nivel_riesgo: NivelRiesgo | null;
}

export interface Indice {
  anio: number;
  periodo: string;
  mes: number | null;
  valor: number | null;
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

export interface ConteoRiesgo {
  dep: string;
  muy_alto: number;
  alto: number;
  medio: number;
  bajo: number;
  muy_bajo: number;
  total: number;
}

export interface ResumenRiesgo extends ConteoRiesgo {
  departamento: string | null;
}

export interface Dengue {
  fecha_corte: string;
  total_casos: number | null;
  fallecidos: number | null;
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
  enso: { icen: Indice | null; icenAnterior: Indice | null; roni: Indice | null; rnino34: Indice | null };
  enfen: Enfen | null;
  avisos: Aviso[];
  riesgos: ResumenRiesgo[];
  dengue: Dengue | null;
  nivelesAlerta: NivelAlerta[];
  lastUpdated: string | null;
  sourceHealth: SaludFuente[];
  mock: false;
}

/** Filtros ya validados de /api/v1/sismos. */
export interface FiltroSismos {
  desde: string; // YYYY-MM-DD
  hasta: string | null; // YYYY-MM-DD, inclusivo
  mag_min: number | null;
  dep: string | null; // código de 2 dígitos
  zona: "peru" | "todas";
  limite: number;
}

export type ClaveNivel = "muy_alto" | "alto" | "medio" | "bajo" | "muy_bajo";

/** Filtros ya validados de /api/v1/riesgos.geojson. */
export interface FiltroRiesgos {
  dep: string | null;
  nivel: ClaveNivel | null;
}
