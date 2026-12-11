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

// ---------------------------------------------------------------- secretos en textos de error

const PARAMETROS_SECRETOS = /\b(key|appid|apikey|api_key|token|access_token|password|clave|usuario)=[^&\s"'#<>]+/gi;
const PORTADOR = /\b(bearer)\s+[^\s"',;]+/gi;
const TOKEN_CLOUDFLARE = /cfat_[^\s&"'#<>,;]*/gi;

/** Segunda barrera: oculta credenciales que el ETL pudo dejar en un mensaje de error. */
export function ocultarSecretos(texto: string): string {
  return texto
    .replace(PARAMETROS_SECRETOS, "$1=***")
    .replace(PORTADOR, "$1 ***")
    .replace(TOKEN_CLOUDFLARE, "***");
}

// ---------------------------------------------------------------- CSV (RFC 4180)

// Un texto que empieza así se interpretaría como fórmula en Excel o Power BI.
const INICIO_DE_FORMULA = /^[=+\-@\t\r]/;

function campoCsv(valor: unknown): string {
  if (valor === null || valor === undefined) return "";
  let texto: string;
  if (typeof valor === "string") {
    // Los textos con inicio de fórmula llevan una comilla simple delante; los números quedan intactos.
    texto = INICIO_DE_FORMULA.test(valor) ? `'${valor}` : valor;
  } else {
    texto = String(valor);
  }
  return /[",\n\r]/.test(texto) ? `"${texto.replaceAll('"', '""')}"` : texto;
}

/** Primera fila con los nombres de columna; fin de línea \n; nulos como campo vacío. */
export function aCsv(filas: unknown[][]): string {
  return filas.map((fila) => fila.map(campoCsv).join(",") + "\n").join("");
}

// ---------------------------------------------------------------- ETag

async function calcularEtag(cuerpo: string): Promise<string> {
  const resumen = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(cuerpo));
  const hex = [...new Uint8Array(resumen)].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `W/"${hex.slice(0, 16)}"`;
}

/** Respuesta 200 con ETag lista para guardar en la caché de borde. */
export async function respuestaConEtag(cuerpo: string, tipo: string, maxAge: number): Promise<Response> {
  const cabeceras = cabecerasBase(tipo, `public, max-age=${maxAge}`);
  cabeceras.set("ETag", await calcularEtag(cuerpo));
  // Siempre, se permita CORS o no: una caché intermedia no debe mezclar respuestas de orígenes distintos.
  cabeceras.set("Vary", "Origin");
  return new Response(cuerpo, { status: 200, headers: cabeceras });
}

function sinDebil(etiqueta: string): string {
  return etiqueta.trim().replace(/^W\//, "");
}

/** Si If-None-Match coincide con el ETag, devuelve 304 sin cuerpo con las mismas cabeceras. */
export function condicional(request: Request, respuesta: Response): Response {
  const etag = respuesta.headers.get("ETag");
  const pedido = request.headers.get("If-None-Match");
  if (!etag || !pedido || respuesta.status !== 200) return respuesta;
  const coincide = pedido.trim() === "*" || pedido.split(",").some((e) => sinDebil(e) === sinDebil(etag));
  if (!coincide) return respuesta;
  const cabeceras = new Headers();
  for (const nombre of ["Cache-Control", "ETag", "X-Content-Type-Options", "Vary"]) {
    const v = respuesta.headers.get(nombre);
    if (v !== null) cabeceras.set(nombre, v);
  }
  return new Response(null, { status: 304, headers: cabeceras });
}

// ---------------------------------------------------------------- CORS

export function origenPermitido(request: Request, env: Env): string | null {
  const origen = request.headers.get("Origin");
  if (!origen) return null;
  const propio = new URL(request.url).origin;
  const lista = (env.ORIGENES_PERMITIDOS ?? "")
    .split(",")
    .map((o) => o.trim())
    .filter(Boolean);
  return origen === propio || lista.includes(origen) ? origen : null;
}

/** Copia la respuesta (las de la caché son inmutables) y agrega CORS si el origen está permitido. */
export function conCors(request: Request, env: Env, respuesta: Response): Response {
  const r = new Response(respuesta.body, respuesta);
  const origen = origenPermitido(request, env);
  if (origen !== null) {
    r.headers.set("Access-Control-Allow-Origin", origen);
    const vary = (r.headers.get("Vary") ?? "").split(",").map((v) => v.trim().toLowerCase());
    if (!vary.includes("origin")) r.headers.append("Vary", "Origin");
  }
  return r;
}

export function respuestaOpciones(request: Request, env: Env): Response {
  const r = new Response(null, {
    status: 204,
    headers: {
      "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
      "Access-Control-Allow-Headers": "If-None-Match",
      "Access-Control-Max-Age": "86400",
      "X-Content-Type-Options": "nosniff",
    },
  });
  return conCors(request, env, r);
}

/** HEAD responde como GET pero sin cuerpo. */
export function sinCuerpoSiHead(request: Request, respuesta: Response): Response {
  if (request.method !== "HEAD") return respuesta;
  return new Response(null, { status: respuesta.status, headers: respuesta.headers });
}

// ---------------------------------------------------------------- caché de borde

/** Clave con solo la ruta y los parámetros conocidos, ordenados por nombre. */
export function claveCache(url: URL, parametros: Record<string, string | number | null>): Request {
  const pares = Object.entries(parametros)
    .filter(([, v]) => v !== null)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  const consulta = pares.length > 0 ? `?${pares.join("&")}` : "";
  return new Request(`${url.origin}${url.pathname}${consulta}`, { method: "GET" });
}
