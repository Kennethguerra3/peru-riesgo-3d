import { createExecutionContext } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { describe, expect, it } from "vitest";
import worker from "../src/index";
import { BASE, pedirJson } from "./ayuda";

describe("GET /api/v1/health", () => {
  it("responde 200 con la base en ok y sin caché", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/health");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("no-store");
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    expect(r.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(cuerpo.estado).toBe("ok");
    expect(cuerpo.version).toBe("2.0.0");
    expect(cuerpo.bd).toBe("ok");
    expect(cuerpo.ahora_utc).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/);
  });

  it("responde 503 con bd en error si SELECT 1 falla", async () => {
    const dbRota = {
      prepare() {
        throw new Error("fallo simulado");
      },
    } as unknown as D1Database;
    const r = await worker.fetch(new Request(`${BASE}/api/v1/health`), { ...env, DB: dbRota }, createExecutionContext());
    expect(r.status).toBe(503);
    const cuerpo = (await r.json()) as Record<string, unknown>;
    expect(cuerpo.estado).toBe("error");
    expect(cuerpo.bd).toBe("error");
    expect(r.headers.get("Cache-Control")).toBe("no-store");
  });
});
