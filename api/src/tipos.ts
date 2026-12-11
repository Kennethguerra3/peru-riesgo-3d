// Tipos compartidos de la API.

export interface Env {
  DB: D1Database;
  // Enlace de límite de solicitudes. En algunas pruebas no existe y entonces se omite.
  LIMITE?: RateLimit;
  ORIGENES_PERMITIDOS?: string;
  ASSETS?: Fetcher;
}
