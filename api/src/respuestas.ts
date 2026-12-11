// Respuestas JSON y CSV, ETag, CORS y caché de borde.

import type { Env } from "./tipos";

export const TIPO_JSON = "application/json; charset=utf-8";
export const TIPO_GEOJSON = "application/geo+json; charset=utf-8";
export const TIPO_CSV = "text/csv; charset=utf-8";

/** Error con estado HTTP y mensaje en español que se devuelve tal cual a la persona. */
export class ErrorApi extends Error {
  constructor(
    readonly estado: number,
    mensaje: string,
    readonly cabeceras: Record<string, string> = {},
  ) {
    super(mensaje);
  }
}

function cabecerasBase(tipo: string, cacheControl: string): Headers {
  return new Headers({
    "Content-Type": tipo,
    "Cache-Control": cacheControl,
    "X-Content-Type-Options": "nosniff",
  });
}

export function respuestaJson(cuerpo: unknown, estado = 200, cacheControl = "no-store"): Response {
  return new Response(JSON.stringify(cuerpo), { status: estado, headers: cabecerasBase(TIPO_JSON, cacheControl) });
}

export function respuestaError(estado: number, mensaje: string, extra: Record<string, string> = {}): Response {
  const r = respuestaJson({ error: mensaje }, estado, "no-store");
  for (const [k, v] of Object.entries(extra)) r.headers.set(k, v);
  return r;
}
