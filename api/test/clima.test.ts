import { describe, expect, it } from "vitest";
import { cacheMemoria } from "../src/cache-memoria";
import { atenderClima, claveClima, respuestaCompleta, urlOpenMeteo, validarClima } from "../src/clima";
import { ErrorApi } from "../src/respuestas";
import type { Env } from "../src/tipos";
import { pedir } from "./ayuda";

function elemento(hora = "2026-12-12T14:45"): unknown {
  return { current: { time: hora, temperature_2m: 26.1, precipitation: 0, weather_code: 3 }, hourly: {}, daily: {} };
}

/** KV falso en memoria. */
function kvFalso() {
  const datos = new Map<string, string>();
  const escrituras: { clave: string; ttl: number | undefined }[] = [];
  const kv = {
    get: async (clave: string) => datos.get(clave) ?? null,
    put: async (clave: string, valor: string, o?: { expirationTtl?: number }) => {
      datos.set(clave, valor);
      escrituras.push({ clave, ttl: o?.expirationTtl });
    },
  } as unknown as KVNamespace;
  return { kv, datos, escrituras };
}

function ctxFalso() {
  const pendientes: Promise<unknown>[] = [];
  const ctx = { waitUntil: (p: Promise<unknown>) => pendientes.push(p), passThroughOnException: () => {} } as unknown as ExecutionContext;
  return { ctx, esperar: () => Promise.all(pendientes) };
}

/** Coordenadas únicas por prueba para no chocar con la caché en memoria del módulo. */
let semilla = 0;
function puntosUnicos(n: number): string {
  semilla += 1;
  const lats = Array.from({ length: n }, (_, i) => (-5 - semilla * 0.13 - i * 0.01).toFixed(2));
  const lons = Array.from({ length: n }, (_, i) => (-75 - i * 0.01).toFixed(2));
  return `lat=${lats.join(",")}&lon=${lons.join(",")}`;
}

function contarFetch(respuesta: () => Response) {
  const urls: string[] = [];
  const fetchFalso = (async (u: RequestInfo | URL) => {
    urls.push(String(u));
    return respuesta();
  }) as typeof fetch;
  return { urls, fetchFalso };
}

const sinLimite = async () => false;

describe("validarClima", () => {
  it("redondea a 0,01° y conserva el orden", () => {
    const p = validarClima(new URL("https://x/api/v1/clima?lat=-12.0464,-3.7491&lon=-77.0428,-73.2516"));
    expect(p).toEqual([{ lat: -12.05, lon: -77.04 }, { lat: -3.75, lon: -73.25 }]);
  });

  it.each([
    ["sin parámetros", ""],
    ["parámetro desconocido", "lat=-12&lon=-77&x=1"],
    ["distinta cantidad", "lat=-12,-13&lon=-77"],
    ["texto que no es número", "lat=abc&lon=-77"],
    ["fuera del Perú", "lat=40.4&lon=-3.7"],
    ["más de 100 puntos", `lat=${Array(101).fill("-12").join(",")}&lon=${Array(101).fill("-77").join(",")}`],
  ])("rechaza con 400: %s", (_n, q) => {
    expect(() => validarClima(new URL(`https://x/api/v1/clima?${q}`))).toThrow(ErrorApi);
  });

  it("la URL a Open-Meteo pide el tiempo actual, por hora y del día, en hora de Lima", () => {
    const u = new URL(urlOpenMeteo([{ lat: -12.05, lon: -77.04 }, { lat: -3.75, lon: -73.25 }]));
    expect(u.origin + u.pathname).toBe("https://api.open-meteo.com/v1/forecast");
    expect(u.searchParams.get("latitude")).toBe("-12.05,-3.75");
    expect(u.searchParams.get("longitude")).toBe("-77.04,-73.25");
    expect(u.searchParams.get("timezone")).toBe("America/Lima");
    expect(u.searchParams.get("current")).toContain("precipitation");
    // Etapa 11: la dirección del viento, al final y en el mismo orden que web/src/app/climaVivo.ts.
    expect(u.searchParams.get("current")).toBe(
      "temperature_2m,apparent_temperature,precipitation,rain,cloud_cover,weather_code,wind_speed_10m,wind_direction_10m",
    );
    // La clave del dato guardado cambia de versión para no servir respuestas sin el campo nuevo.
    expect(claveClima([{ lat: -12.05, lon: -77.04 }])).toBe("clima:v2:-12.05,-77.04");
  });

  it("respuestaCompleta exige current.time en cada punto pedido", () => {
    expect(respuestaCompleta(elemento(), 1)).toBe(true);
    expect(respuestaCompleta([elemento(), elemento()], 2)).toBe(true);
    expect(respuestaCompleta([elemento()], 2)).toBe(false);
    expect(respuestaCompleta({ error: true, reason: "x" }, 1)).toBe(false);
  });
});

describe("atenderClima", () => {
  it("pide a Open-Meteo una vez y después responde desde memoria durante 15 min", async () => {
    const { urls, fetchFalso } = contarFetch(() => new Response(JSON.stringify(elemento())));
    const url = new URL(`https://x/api/v1/clima?${puntosUnicos(1)}`);
    const { ctx } = ctxFalso();
    const r1 = await atenderClima(url, {} as Env, ctx, { fetch: fetchFalso, limiteSuperado: sinLimite });
    expect(r1.status).toBe(200);
    expect(r1.headers.get("X-Clima-Origen")).toBe("open-meteo");
    expect(r1.headers.get("Cache-Control")).toBe("public, max-age=900");
    const r2 = await atenderClima(url, {} as Env, ctx, { fetch: fetchFalso, limiteSuperado: sinLimite });
    expect(r2.headers.get("X-Clima-Origen")).toBe("memoria");
    expect(await r2.json()).toEqual(elemento());
    expect(urls).toHaveLength(1);
  });

  it("guarda en KV con vida de 15 min y lo usa sin volver a pedir a Open-Meteo", async () => {
    const { kv, escrituras } = kvFalso();
    const env = { CLIMA: kv } as Env;
    const q = puntosUnicos(2);
    const { urls, fetchFalso } = contarFetch(() => new Response(JSON.stringify([elemento(), elemento()])));
    const { ctx, esperar } = ctxFalso();
    await atenderClima(new URL(`https://x/api/v1/clima?${q}`), env, ctx, { fetch: fetchFalso, limiteSuperado: sinLimite });
    await esperar();
    expect(escrituras).toHaveLength(1);
    expect(escrituras[0]!.ttl).toBe(900);
    expect(escrituras[0]!.clave).toBe(claveClima(validarClima(new URL(`https://x/?${q}`))));

    // Otro isolate (memoria vacía para esa clave): lee de KV.
    const clave = `https://clima.interno/${encodeURIComponent(escrituras[0]!.clave)}`;
    expect(cacheMemoria.obtener(clave)).not.toBeNull();
    const otro = new URL(`https://x/api/v1/clima?${q}`);
    // Se fuerza a buscar en KV quitando la entrada de memoria con una vida vencida.
    (cacheMemoria as unknown as { entradas: Map<string, unknown> }).entradas.delete(clave);
    const r = await atenderClima(otro, env, ctx, { fetch: fetchFalso, limiteSuperado: sinLimite });
    expect(r.headers.get("X-Clima-Origen")).toBe("kv");
    expect(urls).toHaveLength(1);
  });

  it("no guarda una respuesta incompleta ni un error de Open-Meteo", async () => {
    const { kv, escrituras } = kvFalso();
    const env = { CLIMA: kv } as Env;
    const { ctx, esperar } = ctxFalso();
    const q = puntosUnicos(2);
    const incompleta = contarFetch(() => new Response(JSON.stringify([elemento()])));
    await expect(atenderClima(new URL(`https://x/api/v1/clima?${q}`), env, ctx, { fetch: incompleta.fetchFalso, limiteSuperado: sinLimite }))
      .rejects.toMatchObject({ estado: 502 });
    const limite = contarFetch(() => new Response("{}", { status: 429 }));
    await expect(atenderClima(new URL(`https://x/api/v1/clima?${q}`), env, ctx, { fetch: limite.fetchFalso, limiteSuperado: sinLimite }))
      .rejects.toMatchObject({ estado: 503 });
    const caida = contarFetch(() => { throw new TypeError("red"); });
    await expect(atenderClima(new URL(`https://x/api/v1/clima?${q}`), env, ctx, { fetch: caida.fetchFalso, limiteSuperado: sinLimite }))
      .rejects.toMatchObject({ estado: 502 });
    await esperar();
    expect(escrituras).toHaveLength(0);
  });

  it("con el límite por IP superado responde 429 sin pedir a Open-Meteo", async () => {
    const { urls, fetchFalso } = contarFetch(() => new Response(JSON.stringify(elemento())));
    const { ctx } = ctxFalso();
    await expect(
      atenderClima(new URL(`https://x/api/v1/clima?${puntosUnicos(1)}`), {} as Env, ctx, { fetch: fetchFalso, limiteSuperado: async () => true }),
    ).rejects.toMatchObject({ estado: 429 });
    expect(urls).toHaveLength(0);
  });
});

describe("GET /api/v1/clima por el Worker", () => {
  it("un parámetro inválido da 400 en JSON", async () => {
    const r = await pedir("/api/v1/clima?lat=40&lon=-3");
    expect(r.status).toBe(400);
    expect(((await r.json()) as { error: string }).error).toContain("fuera del Perú");
  });
});
