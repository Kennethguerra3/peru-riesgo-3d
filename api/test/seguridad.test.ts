import { describe, expect, it } from "vitest";

// Vite incluye el texto de cada archivo de src/ al compilar la prueba.
const archivos = import.meta.glob("../src/**/*", { query: "?raw", import: "default", eager: true }) as Record<
  string,
  string
>;

// Formas de SQL que escriben o tocan la base, sin distinguir mayúsculas. No confunde el .replace( de JavaScript.
const SQL_DE_ESCRITURA =
  /\b(insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+|alter\s+table|create\s+|replace\s+into|pragma\s+|attach\s+)/i;

function buscarEscritura(texto: string): string | null {
  return SQL_DE_ESCRITURA.exec(texto)?.[0] ?? null;
}

describe("módulo principal", () => {
  it("solo exporta default: workerd rechaza otras exportaciones que no sean manejadores", async () => {
    const modulo = await import("../src/index");
    expect(Object.keys(modulo)).toEqual(["default"]);
  });
});

describe("solo lectura", () => {
  it("lee todos los archivos de src/", () => {
    const nombres = Object.keys(archivos);
    expect(nombres).toContain("../src/consultas.ts");
    expect(nombres).toContain("../src/index.ts");
    expect(nombres).toContain("../src/openapi.ts");
    expect(nombres).toContain("../src/datos/departamentos.json");
    expect(nombres.length).toBeGreaterThanOrEqual(7);
  });

  it.each([
    ["insert into t values (1)", true],
    ["DELETE FROM fact_sismos", true],
    ["Update dim_fuente Set nombre = 'x'", true],
    ["drop table x", true],
    ["Create Index i ON t (c)", true],
    ["REPLACE INTO t VALUES (1)", true],
    ["pragma table_info(t)", true],
    ["attach database 'x' AS y", true],
    ["alter table t add c", true],
    ["texto.replace(/a/g, 'b')", false],
    ['valor.replaceAll(\'"\', \'""\')', false],
    ["SELECT * FROM fact_sismos WHERE mag >= ?", false],
  ])("el detector clasifica %j como escritura: %s", (texto, esperado) => {
    expect(buscarEscritura(texto) !== null).toBe(esperado);
  });

  it("ningún archivo de src/ contiene SQL de escritura", () => {
    const hallazgos = Object.entries(archivos)
      .map(([nombre, texto]) => [nombre, buscarEscritura(texto)] as const)
      .filter(([, hallazgo]) => hallazgo !== null);
    expect(hallazgos).toEqual([]);
  });
});
