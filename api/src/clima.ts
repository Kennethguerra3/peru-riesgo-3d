// Tiempo actual de Open-Meteo (https://open-meteo.com, CC BY 4.0) guardado en el servidor.
// GET /api/v1/clima?lat=-12.05,-13.16&lon=-77.04,-74.22 → la misma respuesta JSON de Open-Meteo
// (un objeto con un punto o un arreglo en el mismo orden), con los parámetros que usa la web.
//
// Para que los visitantes no gasten cada uno el cupo de Open-Meteo, la respuesta se guarda 15 min:
// primero en la memoria del isolate y, si existe el enlace CLIMA (Workers KV), en KV, que comparten
// todos los servidores de Cloudflare. Solo puntos dentro del Perú y su mar cercano: no es un proxy
// abierto de Open-Meteo. Si Open-Meteo falla, responde un error y la web pide el dato directamente.

import { cacheMemoria } from "./cache-memoria";
import { ErrorApi, TIPO_JSON } from "./respuestas";
import type { Env } from "./tipos";

export const URL_OPEN_METEO = "https://api.open-meteo.com/v1/forecast";
// El mismo orden que web/src/app/climaVivo.ts (etapa 11 agrega wind_direction_10m al final).
const CURRENT = "temperature_2m,apparent_temperature,precipitation,rain,cloud_cover,weather_code,wind_speed_10m,wind_direction_10m";
const HOURLY = "precipitation_probability,precipitation,cloud_cover";
const DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum";

/** Puntos por pedido (lo mismo que pide la web en cada lote). */
export const MAX_PUNTOS_CLIMA = 100;
/** Vida del dato guardado: Open-Meteo renueva el tiempo actual cada 15 min. */
export const VIDA_CLIMA_S = 15 * 60;
/** Tiempo máximo del pedido a Open-Meteo. */
export const TIEMPO_MAXIMO_OPEN_METEO_MS = 12_000;
/** Perú y su mar cercano, con margen (grados). */
const LIMITES = { latMin: -19.5, latMax: 1, lonMin: -83, lonMax: -68 };
const NUMERO = /^-?\d{1,3}(\.\d+)?$/;
const PARAMETROS = new Set(["lat", "lon"]);

export interface Punto {
  lat: number;
  lon: number;
}

/** Lee y valida lat y lon. Redondea a 0,01° (unos 1,1 km), como la web. Lanza ErrorApi 400. */
export function validarClima(url: URL): Punto[] {
  for (const clave of url.searchParams.keys()) {
    if (!PARAMETROS.has(clave)) throw new ErrorApi(400, `Parámetro desconocido: ${clave}`);
  }
  const lat = url.searchParams.get("lat");
  const lon = url.searchParams.get("lon");
  if (!lat || !lon) throw new ErrorApi(400, "Faltan lat y lon (números separados por coma)");
  const lats = lat.split(",");
  const lons = lon.split(",");
  if (lats.length !== lons.length) throw new ErrorApi(400, "lat y lon deben tener la misma cantidad de valores");
  if (lats.length > MAX_PUNTOS_CLIMA) throw new ErrorApi(400, `Como máximo ${MAX_PUNTOS_CLIMA} puntos por pedido`);
  return lats.map((textoLat, i) => {
    const textoLon = lons[i]!;
    if (!NUMERO.test(textoLat) || !NUMERO.test(textoLon)) throw new ErrorApi(400, `Punto no válido: ${textoLat}, ${textoLon}`);
    const p = { lat: Number(Number(textoLat).toFixed(2)), lon: Number(Number(textoLon).toFixed(2)) };
    if (p.lat < LIMITES.latMin || p.lat > LIMITES.latMax || p.lon < LIMITES.lonMin || p.lon > LIMITES.lonMax) {
      throw new ErrorApi(400, `Punto fuera del Perú: ${textoLat}, ${textoLon}`);
    }
    return p;
  });
}

/** URL de Open-Meteo para los puntos, con los mismos parámetros que usa la web (web/src/app/climaVivo.ts). */
export function urlOpenMeteo(puntos: readonly Punto[]): string {
  const lat = puntos.map((p) => p.lat.toFixed(2)).join(",");
  const lon = puntos.map((p) => p.lon.toFixed(2)).join(",");
  return (
    `${URL_OPEN_METEO}?latitude=${lat}&longitude=${lon}&current=${CURRENT}&hourly=${HOURLY}&daily=${DAILY}` +
    `&forecast_days=2&timezone=America/Lima`
  );
}

/**
 * Clave del dato guardado: los puntos redondeados, en orden. La versión sube cuando cambian los
 * parámetros pedidos (v2, etapa 11: wind_direction_10m), para no servir respuestas sin el campo nuevo.
 */
export function claveClima(puntos: readonly Punto[]): string {
  return `clima:v2:${puntos.map((p) => `${p.lat.toFixed(2)},${p.lon.toFixed(2)}`).join(";")}`;
}

/** true si la respuesta de Open-Meteo tiene el tiempo actual de cada punto pedido. */
export function respuestaCompleta(json: unknown, cantidad: number): boolean {
  const elementos = Array.isArray(json) ? json : json !== null && typeof json === "object" ? [json] : [];
  if (elementos.length !== cantidad) return false;
  return elementos.every((e) => {
    const actual = (e as { current?: { time?: unknown } } | null)?.current;
    return typeof actual?.time === "string";
  });
}

function respuestaClima(cuerpo: string, origen: "open-meteo" | "kv" | "memoria"): Response {
  return new Response(cuerpo, {
    status: 200,
    headers: {
      "Content-Type": TIPO_JSON,
      "Cache-Control": `public, max-age=${VIDA_CLIMA_S}`,
      "X-Content-Type-Options": "nosniff",
      "X-Clima-Origen": origen,
    },
  });
}

export interface DependenciasClima {
  fetch: typeof fetch;
  /** true si la IP ya pasó el límite de solicitudes por minuto. */
  limiteSuperado: () => Promise<boolean>;
}

/**
 * Atiende /api/v1/clima. Busca el dato en memoria y en KV; si no está o venció, lo pide a Open-Meteo
 * (eso sí gasta cupo del límite por IP) y lo guarda 15 min. Los errores de Open-Meteo salen como
 * 502 o 503 con un mensaje claro; no se guardan.
 */
export async function atenderClima(url: URL, env: Env, ctx: ExecutionContext, dep: DependenciasClima): Promise<Response> {
  const puntos = validarClima(url);
  const clave = claveClima(puntos);
  const claveMemoria = `https://clima.interno/${encodeURIComponent(clave)}`;

  const enMemoria = cacheMemoria.obtener(claveMemoria);
  if (enMemoria) return enMemoria;

  if (env.CLIMA) {
    try {
      const guardado = await env.CLIMA.get(clave);
      if (guardado !== null) {
        await cacheMemoria.guardar(claveMemoria, respuestaClima(guardado, "memoria"));
        return respuestaClima(guardado, "kv");
      }
    } catch (e) {
      console.warn("No se pudo leer el clima guardado en KV", e);
    }
  }

  if (await dep.limiteSuperado()) {
    throw new ErrorApi(429, "Demasiadas solicitudes; espera un minuto", { "Retry-After": "60" });
  }

  const controlador = new AbortController();
  const limite = setTimeout(() => controlador.abort(), TIEMPO_MAXIMO_OPEN_METEO_MS);
  let cuerpo: string;
  try {
    let r: Response;
    try {
      r = await dep.fetch(urlOpenMeteo(puntos), {
        signal: controlador.signal,
        headers: { Accept: "application/json", "User-Agent": "peru-riesgo-3d/2.0" },
      });
    } catch {
      throw new ErrorApi(502, "No se pudo consultar Open-Meteo");
    }
    if (r.status === 429) throw new ErrorApi(503, "Open-Meteo alcanzó su límite; reintenta en un minuto", { "Retry-After": "60" });
    if (!r.ok) throw new ErrorApi(502, `Open-Meteo respondió con el código HTTP ${r.status}`);
    cuerpo = await r.text().catch(() => {
      throw new ErrorApi(502, "Open-Meteo no terminó de responder");
    });
  } finally {
    clearTimeout(limite);
  }

  let json: unknown;
  try {
    json = JSON.parse(cuerpo);
  } catch {
    throw new ErrorApi(502, "La respuesta de Open-Meteo no es JSON válido");
  }
  if (!respuestaCompleta(json, puntos.length)) {
    throw new ErrorApi(502, "Open-Meteo no devolvió el tiempo actual de todos los puntos");
  }

  await cacheMemoria.guardar(claveMemoria, respuestaClima(cuerpo, "memoria"));
  if (env.CLIMA) {
    ctx.waitUntil(
      env.CLIMA.put(clave, cuerpo, { expirationTtl: VIDA_CLIMA_S }).catch((e: unknown) => {
        console.warn("No se pudo guardar el clima en KV", e);
      }),
    );
  }
  return respuestaClima(cuerpo, "open-meteo");
}
