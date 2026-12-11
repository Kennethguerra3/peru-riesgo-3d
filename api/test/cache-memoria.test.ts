import { describe, expect, it } from "vitest";
import { CacheMemoria, cacheMemoria } from "../src/cache-memoria";

function respuesta(cuerpo: string, maxAge: number | null, estado = 200): Response {
  const cabeceras: Record<string, string> = { "Content-Type": "application/json; charset=utf-8", ETag: 'W/"abc"' };
  if (maxAge !== null) cabeceras["Cache-Control"] = `public, max-age=${maxAge}`;
  return new Response(cuerpo, { status: estado, headers: cabeceras });
}

function conReloj(opciones: { maxEntradas?: number; maxBytes?: number } = {}) {
  let ahora = 1_000_000;
  const cache = new CacheMemoria({ maxEntradas: 64, maxBytes: 8 * 1024 * 1024, ...opciones, reloj: () => ahora });
  return { cache, avanzar: (ms: number) => (ahora += ms) };
}

describe("CacheMemoria", () => {
  it("la instancia del módulo tiene tope de 64 entradas y 8 MB", () => {
    expect(cacheMemoria.maxEntradas).toBe(64);
    expect(cacheMemoria.maxBytes).toBe(8 * 1024 * 1024);
  });

  it("dentro del TTL devuelve el cuerpo, los encabezados y el ETag, cada vez en una respuesta nueva", async () => {
    const { cache, avanzar } = conReloj();
    await cache.guardar("https://x/a", respuesta('{"a":1}', 60));
    avanzar(59_000);
    const r1 = cache.obtener("https://x/a")!;
    const r2 = cache.obtener("https://x/a")!;
    expect(r1.status).toBe(200);
    expect(await r1.text()).toBe('{"a":1}');
    expect(await r2.text()).toBe('{"a":1}');
    expect(r1.headers.get("ETag")).toBe('W/"abc"');
    expect(r1.headers.get("Cache-Control")).toBe("public, max-age=60");
    expect(r1.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
  });

  it("vence al cumplirse el max-age de la ruta", async () => {
    const { cache, avanzar } = conReloj();
    await cache.guardar("https://x/a", respuesta("uno", 60));
    await cache.guardar("https://x/b", respuesta("dos", 3600));
    avanzar(60_000);
    expect(cache.obtener("https://x/a")).toBeNull();
    expect(cache.obtener("https://x/b")).not.toBeNull();
    expect(cache.tamanio).toBe(1);
  });

  it("con el tope de entradas expulsa la más vieja", async () => {
    const { cache } = conReloj({ maxEntradas: 3 });
    for (const k of ["a", "b", "c", "d"]) await cache.guardar(`https://x/${k}`, respuesta(k, 60));
    expect(cache.tamanio).toBe(3);
    expect(cache.obtener("https://x/a")).toBeNull();
    expect(cache.obtener("https://x/d")).not.toBeNull();
  });

  it("con el tope de bytes expulsa las más viejas y no guarda una entrada mayor que el tope", async () => {
    const { cache } = conReloj({ maxBytes: 1000 });
    await cache.guardar("https://x/a", respuesta("a".repeat(400), 60));
    await cache.guardar("https://x/b", respuesta("b".repeat(400), 60));
    await cache.guardar("https://x/c", respuesta("c".repeat(400), 60));
    expect(cache.obtener("https://x/a")).toBeNull();
    expect(cache.obtener("https://x/c")).not.toBeNull();
    expect(cache.bytes).toBeLessThanOrEqual(1000);
    await cache.guardar("https://x/enorme", respuesta("z".repeat(2000), 60));
    expect(cache.obtener("https://x/enorme")).toBeNull();
  });

  it.each([400, 404, 429, 500, 503])("no guarda respuestas %i", async (estado) => {
    const { cache } = conReloj();
    await cache.guardar("https://x/e", respuesta('{"error":"x"}', 60, estado));
    expect(cache.obtener("https://x/e")).toBeNull();
    expect(cache.tamanio).toBe(0);
  });

  it("no guarda respuestas sin max-age o con no-store", async () => {
    const { cache } = conReloj();
    await cache.guardar("https://x/sin", respuesta("x", null));
    await cache.guardar("https://x/cero", respuesta("x", 0));
    await cache.guardar(
      "https://x/nostore",
      new Response("x", { headers: { "Cache-Control": "no-store" } }),
    );
    expect(cache.tamanio).toBe(0);
  });

  it("guardar la misma clave reemplaza la entrada", async () => {
    const { cache } = conReloj();
    await cache.guardar("https://x/a", respuesta("uno", 60));
    await cache.guardar("https://x/a", respuesta("dos", 60));
    expect(cache.tamanio).toBe(1);
    expect(await cache.obtener("https://x/a")!.text()).toBe("dos");
  });
});
