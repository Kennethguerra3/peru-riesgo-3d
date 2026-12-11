import { createExecutionContext, waitOnExecutionContext } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { describe, expect, it } from "vitest";
import worker from "../src/index";
import { BASE, pedir } from "./ayuda";

function limiteFalso(success: boolean, llamadas: string[] = []): RateLimit {
  return {
    async limit({ key }: RateLimitOptions) {
      llamadas.push(key);
      return { success };
    },
  } as RateLimit;
}

async function llamarDirecto(ruta: string, extra: Partial<Cloudflare.Env>, init: RequestInit = {}) {
  const ctx = createExecutionContext();
  const r = await worker.fetch(new Request(BASE + ruta, init), { ...env, ...extra }, ctx);
  await waitOnExecutionContext(ctx);
  return r;
}

describe("ETag", () => {
  it("If-None-Match igual al ETag da 304 sin cuerpo y con las mismas cabeceras de caché", async () => {
    const primera = await pedir("/api/v1/snapshot");
    const etag = primera.headers.get("ETag");
    expect(etag).toMatch(/^W\/"[0-9a-f]{16}"$/);
    const r = await pedir("/api/v1/snapshot", { headers: { "If-None-Match": etag! } });
    expect(r.status).toBe(304);
    expect(await r.text()).toBe("");
    expect(r.headers.get("ETag")).toBe(etag);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=60");
  });

  it("un If-None-Match distinto da 200", async () => {
    const r = await pedir("/api/v1/sismos", { headers: { "If-None-Match": 'W/"0000000000000000"' } });
    expect(r.status).toBe(200);
  });
});

describe("CORS", () => {
  it("un origen permitido recibe la cabecera y Vary: Origin", async () => {
    const r = await pedir("/api/v1/sismos", { headers: { Origin: "https://kennethguerra3.github.io" } });
    expect(r.headers.get("Access-Control-Allow-Origin")).toBe("https://kennethguerra3.github.io");
    expect(r.headers.get("Vary")).toContain("Origin");
  });

  it.each([
    ["sin Origin", undefined],
    ["origen permitido", "https://kennethguerra3.github.io"],
    ["origen no permitido", "https://otro.example"],
  ])("las respuestas cacheables llevan Vary: Origin una sola vez (%s)", async (_caso, origen) => {
    const cabeceras: Record<string, string> = origen ? { Origin: origen } : {};
    for (const ruta of ["/api/v1/snapshot", "/api/v1/sismos", "/api/v1/riesgos.geojson", "/api/v1/tablas/fuente.csv",
      "/api/v1/openapi.json"]) {
      const r = await pedir(ruta, { headers: cabeceras });
      expect(r.status).toBe(200);
      const vary = (r.headers.get("Vary") ?? "").split(",").map((v) => v.trim().toLowerCase());
      expect(vary.filter((v) => v === "origin")).toHaveLength(1);
      const etag = r.headers.get("ETag")!;
      const r304 = await pedir(ruta, { headers: { ...cabeceras, "If-None-Match": etag } });
      expect(r304.status).toBe(304);
      expect(r304.headers.get("Vary")).toContain("Origin");
    }
  });

  it("el mismo origen del Worker está permitido", async () => {
    const r = await pedir("/api/v1/sismos", { headers: { Origin: BASE } });
    expect(r.headers.get("Access-Control-Allow-Origin")).toBe(BASE);
  });

  it("https://otro.example no recibe cabecera CORS", async () => {
    const r = await pedir("/api/v1/sismos", { headers: { Origin: "https://otro.example" } });
    expect(r.status).toBe(200);
    expect(r.headers.get("Access-Control-Allow-Origin")).toBeNull();
  });

  it("OPTIONS responde 204 con métodos, cabeceras y max-age", async () => {
    const r = await pedir("/api/v1/sismos", { method: "OPTIONS", headers: { Origin: "http://localhost:5173" } });
    expect(r.status).toBe(204);
    expect(r.headers.get("Access-Control-Allow-Methods")).toBe("GET, HEAD, OPTIONS");
    expect(r.headers.get("Access-Control-Allow-Headers")).toBe("If-None-Match");
    expect(r.headers.get("Access-Control-Max-Age")).toBe("86400");
    expect(r.headers.get("Access-Control-Allow-Origin")).toBe("http://localhost:5173");
  });
});

describe("métodos y rutas", () => {
  it("POST da 405", async () => {
    const r = await pedir("/api/v1/snapshot", { method: "POST", body: "{}" });
    expect(r.status).toBe(405);
    expect(((await r.json()) as { error: string }).error).toBeTruthy();
  });

  it("/api/v1/nada da 404 con el mensaje del contrato", async () => {
    const r = await pedir("/api/v1/nada");
    expect(r.status).toBe(404);
    expect(await r.json()).toEqual({ error: "Ruta no encontrada" });
  });

  it("HEAD responde como GET sin cuerpo", async () => {
    const r = await pedir("/api/v1/riesgos.geojson", { method: "HEAD" });
    expect(r.status).toBe(200);
    expect(r.headers.get("Content-Type")).toBe("application/geo+json; charset=utf-8");
    expect(await r.text()).toBe("");
  });

  it("toda respuesta lleva X-Content-Type-Options: nosniff", async () => {
    for (const ruta of ["/api/v1/snapshot", "/api/v1/nada", "/api/v1/tablas/fuente.csv"]) {
      expect((await pedir(ruta)).headers.get("X-Content-Type-Options")).toBe("nosniff");
    }
  });
});

describe("límite de solicitudes", () => {
  it("si el límite no da éxito: 429 con Retry-After: 60, y health sigue en 200", async () => {
    const r = await llamarDirecto("/api/v1/sismos?limite=4321", { LIMITE: limiteFalso(false) });
    expect(r.status).toBe(429);
    expect(r.headers.get("Retry-After")).toBe("60");
    expect(await r.json()).toEqual({ error: "Demasiadas solicitudes; espera un minuto" });

    const salud = await llamarDirecto("/api/v1/health", { LIMITE: limiteFalso(false) });
    expect(salud.status).toBe(200);
  });

  it("usa CF-Connecting-IP como clave, o 'anonimo' si falta", async () => {
    const llamadas: string[] = [];
    await llamarDirecto("/api/v1/nada", { LIMITE: limiteFalso(true, llamadas) }, {
      headers: { "CF-Connecting-IP": "203.0.113.7" },
    });
    await llamarDirecto("/api/v1/nada", { LIMITE: limiteFalso(true, llamadas) });
    expect(llamadas).toEqual(["203.0.113.7", "anonimo"]);
  });

  it("una respuesta en caché no gasta cupo", async () => {
    const ruta = "/api/v1/sismos?limite=4322";
    expect((await llamarDirecto(ruta, { LIMITE: limiteFalso(true) })).status).toBe(200);
    const llamadas: string[] = [];
    const r = await llamarDirecto(ruta, { LIMITE: limiteFalso(false, llamadas) });
    expect(r.status).toBe(200);
    expect(llamadas).toEqual([]);
  });

  it("sin enlace LIMITE se omite el límite", async () => {
    const r = await llamarDirecto("/api/v1/sismos?limite=4324", { LIMITE: undefined });
    expect(r.status).toBe(200);
  });
});

describe("errores de D1", () => {
  it("503 sin detalles internos", async () => {
    const dbRota = {
      prepare() {
        throw new Error("detalle interno que no debe salir");
      },
      batch() {
        throw new Error("detalle interno que no debe salir");
      },
    } as unknown as D1Database;
    const r = await llamarDirecto("/api/v1/sismos?limite=4323", { DB: dbRota, LIMITE: undefined });
    expect(r.status).toBe(503);
    expect(await r.json()).toEqual({ error: "La base de datos no respondió" });
  });
});
