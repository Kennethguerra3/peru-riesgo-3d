import { describe, expect, it } from "vitest";

// Vite incluye el texto de cada archivo de src/ al compilar la prueba.
const archivos = import.meta.glob("../src/**/*", { query: "?raw", import: "default", eager: true }) as Record<
  string,
  string
>;

const PALABRAS_DE_ESCRITURA = ["INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE"];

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

  it.each(PALABRAS_DE_ESCRITURA)("ningún archivo de src/ contiene %s", (palabra) => {
    const patron = new RegExp(`\\b${palabra}\\b`);
    const conPalabra = Object.entries(archivos)
      .filter(([, texto]) => patron.test(texto))
      .map(([nombre]) => nombre);
    expect(conPalabra).toEqual([]);
  });
});
