import { describe, expect, it } from "vitest";
import type { BaseDatos } from "../src/bd";
import { CAMPOS_HISTORIA, consultarHistoriaSismos, redondear } from "../src/consultas";
import { claveCache } from "../src/respuestas";
import { validarHistoria } from "../src/validar";
import { pedir, pedirJson } from "./ayuda";

describe("GET /api/v1/sismos/historia", () => {
  it("devuelve todo el catálogo por columnas, de lo más antiguo a lo más reciente, con caché de una hora", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos/historia");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=3600");
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    expect(cuerpo.campos).toEqual(["fecha_lima", "lat", "lon", "prof_km", "mag", "ubigeo", "en_mar"]);
    // Sin filtro de zona: entran también los de fuera del Perú (PRUEBA-FUERA).
    expect(cuerpo.total).toBe(8);
    expect(cuerpo.filas).toHaveLength(8);
    expect(cuerpo.filas[0]).toEqual(["2025-03-09T19:00:00", -12.5, -76.9, 30, 4, "150101", 0]);
    expect(cuerpo.filas.some((f: unknown[]) => f[5] === null && f[6] === 1)).toBe(true);
    const fechas = cuerpo.filas.map((f: unknown[]) => f[0] as string);
    expect(fechas).toEqual([...fechas].sort());
    for (const f of fechas) expect(f).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
  });

  it("anios resume cada año con sismos: total y magnitud máxima", async () => {
    const { cuerpo } = await pedirJson("/api/v1/sismos/historia");
    const esperado = new Map<number, { anio: number; total: number; mag_max: number | null }>();
    for (const f of cuerpo.filas as [string, number, number, number, number, string | null, number][]) {
      const anio = Number(f[0].slice(0, 4));
      const a = esperado.get(anio) ?? { anio, total: 0, mag_max: null };
      a.total += 1;
      a.mag_max = a.mag_max === null ? f[4] : Math.max(a.mag_max, f[4]);
      esperado.set(anio, a);
    }
    expect(cuerpo.anios).toEqual([...esperado.values()].sort((a, b) => a.anio - b.anio));
    expect(cuerpo.anios.reduce((s: number, a: { total: number }) => s + a.total, 0)).toBe(cuerpo.total);
  });

  it("filtra por mag_min", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos/historia?mag_min=5");
    expect(r.status).toBe(200);
    expect(cuerpo.total).toBe(3);
    for (const f of cuerpo.filas) expect(f[4]).toBeGreaterThanOrEqual(5);
  });

  it("mag_min=4.51 se trata como 4.5: mismo resultado que mag_min=4.5", async () => {
    const a = await pedirJson("/api/v1/sismos/historia?mag_min=4.51");
    const b = await pedirJson("/api/v1/sismos/historia?mag_min=4.5");
    expect(a.r.status).toBe(200);
    expect(a.cuerpo).toEqual(b.cuerpo);
  });

  it.each([
    ["mag_min=abc", "mag_min"],
    ["mag_min=11", "mag_min"],
    ["mag_min=4&mag_min=5", "mag_min"],
    ["desde=2025-01-01", "desde"],
    ["limite=10", "limite"],
  ])("%s da 400 con el nombre del parámetro", async (consulta, parametro) => {
    const r = await pedir(`/api/v1/sismos/historia?${consulta}`);
    expect(r.status).toBe(400);
    const cuerpo = (await r.json()) as { error: string };
    expect(cuerpo.error).toContain(parametro);
  });
});

describe("validarHistoria", () => {
  const leer = (consulta: string) => validarHistoria(new URL(`https://x.test/api/v1/sismos/historia${consulta}`));

  it("redondea mag_min a un decimal", () => {
    expect(leer("?mag_min=4.51").mag_min).toBe(4.5);
    expect(leer("?mag_min=4.50").mag_min).toBe(4.5);
    expect(leer("?mag_min=4.56").mag_min).toBe(4.6);
    expect(leer("?mag_min=5").mag_min).toBe(5);
    expect(leer("").mag_min).toBeNull();
  });

  it("4.51 y 4.5 comparten la clave de caché", () => {
    const url = (c: string) => new URL(`https://x.test/api/v1/sismos/historia?mag_min=${c}`);
    const clave = (c: string) => claveCache(url(c), { mag_min: validarHistoria(url(c)).mag_min }).url;
    expect(clave("4.51")).toBe(clave("4.5"));
    expect(clave("4.51")).not.toBe(clave("4.6"));
  });
});

describe("consultarHistoriaSismos", () => {
  function baseFalsa(filas: unknown[][]): BaseDatos & { pedidos: { sql: string; valores: unknown[] }[] } {
    const pedidos: { sql: string; valores: unknown[] }[] = [];
    return {
      motor: "postgres",
      pedidos,
      todas: async () => [],
      primera: async () => null,
      varias: async () => [],
      tabla: async (sql: string, valores: unknown[] = []) => {
        pedidos.push({ sql, valores });
        return [[...CAMPOS_HISTORIA], ...filas];
      },
      cerrar: async () => {},
    };
  }

  it("redondea lat y lon a 3 decimales, magnitud a 1 y profundidad a 0, y quita el -05:00", async () => {
    const bd = baseFalsa([
      ["1970-05-31T15:23:27-05:00", -9.36412, -78.87108, 64.4, 7.94, "020101", 1],
      ["1970-06-01T04:45:35-05:00", "-10.4333", "-79.0731", "33.6", "5.06", null, null],
    ]);
    const h = await consultarHistoriaSismos(bd, null);
    expect(h.filas).toEqual([
      ["1970-05-31T15:23:27", -9.364, -78.871, 64, 7.9, "020101", 1],
      ["1970-06-01T04:45:35", -10.433, -79.073, 34, 5.1, null, null],
    ]);
    expect(h.total).toBe(2);
    expect(h.anios).toEqual([{ anio: 1970, total: 2, mag_max: 7.9 }]);
    expect(bd.pedidos[0]!.valores).toEqual([]);
  });

  it("pasa mag_min como valor enlazado, nunca dentro del SQL", async () => {
    const bd = baseFalsa([]);
    const h = await consultarHistoriaSismos(bd, 4.5);
    expect(bd.pedidos[0]!.valores).toEqual([4.5]);
    expect(bd.pedidos[0]!.sql).toContain("s.mag >= ?");
    expect(bd.pedidos[0]!.sql).not.toContain("4.5");
    expect(h).toEqual({ campos: CAMPOS_HISTORIA, filas: [], total: 0, anios: [] });
  });

  it("redondear deja null lo que no es número y no devuelve -0", () => {
    expect(redondear(-12.34567, 3)).toBe(-12.346);
    expect(Object.is(redondear(-0.0001, 3), 0)).toBe(true);
    expect(redondear(null, 1)).toBeNull();
    expect(redondear("abc", 1)).toBeNull();
    expect(redondear("", 1)).toBeNull();
  });
});
