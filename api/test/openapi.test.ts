import { describe, expect, it } from "vitest";
import { pedir } from "./ayuda";

const RUTAS = [
  "/api/v1/health",
  "/api/v1/snapshot",
  "/api/v1/sismos",
  "/api/v1/sismos/historia",
  "/api/v1/sismos/pronosticos/vigente",
  "/api/v1/sismos/pronosticos/evaluaciones",
  "/api/v1/riesgos.geojson",
  "/api/v1/tablas/{nombre}.csv",
  "/api/v1/openapi.json",
  "/api/v1/clima",
];

describe("GET /api/v1/openapi.json", () => {
  it("es JSON válido OpenAPI 3.1.0 y declara cada ruta del contrato", async () => {
    const r = await pedir("/api/v1/openapi.json");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=3600");
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    const doc = JSON.parse(await r.text());
    expect(doc.openapi).toBe("3.1.0");
    expect(doc.info.version).toBe("2.0.0");
    expect(Object.keys(doc.paths).sort()).toEqual([...RUTAS].sort());
    for (const ruta of RUTAS) expect(doc.paths[ruta].get.responses["200"]).toBeDefined();
  });

  it("documenta los parámetros de sismos, riesgos y tablas", async () => {
    const doc = (await (await pedir("/api/v1/openapi.json")).json()) as any;
    const nombres = (ruta: string) => doc.paths[ruta].get.parameters.map((p: any) => p.name).sort();
    expect(nombres("/api/v1/sismos")).toEqual(["departamento", "desde", "hasta", "limite", "mag_min", "zona"]);
    expect(nombres("/api/v1/sismos/historia")).toEqual(["mag_min"]);
    expect(nombres("/api/v1/sismos/pronosticos/evaluaciones")).toEqual(["desde"]);
    expect(nombres("/api/v1/riesgos.geojson")).toEqual(["departamento", "nivel"]);
    const tabla = doc.paths["/api/v1/tablas/{nombre}.csv"].get.parameters[0];
    expect(tabla.in).toBe("path");
    expect(tabla.schema.enum).toHaveLength(16);
    expect(doc.components.schemas.Sismo.properties.nivel_riesgo).toBeDefined();
  });
});
