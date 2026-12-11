import { describe, expect, it } from "vitest";
import { pedir } from "./ayuda";

async function geojson(consulta = ""): Promise<{ r: Response; g: any }> {
  const r = await pedir(`/api/v1/riesgos.geojson${consulta}`);
  return { r, g: await r.json() };
}

describe("GET /api/v1/riesgos.geojson", () => {
  it("trae los 25 departamentos con conteos y nivel_max", async () => {
    const { r, g } = await geojson();
    expect(r.status).toBe(200);
    expect(r.headers.get("Content-Type")).toBe("application/geo+json; charset=utf-8");
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=3600");
    expect(g.type).toBe("FeatureCollection");
    expect(g.features).toHaveLength(25);
    const porDep = Object.fromEntries(g.features.map((f: any) => [f.properties.dep, f.properties]));
    expect(porDep["15"]).toEqual({
      dep: "15", departamento: "LIMA", muy_alto: 1, alto: 0, medio: 1, bajo: 1, muy_bajo: 0, total: 3, nivel_max: "Muy Alto",
    });
    expect(porDep["12"]).toMatchObject({ alto: 1, muy_bajo: 1, total: 2, nivel_max: "Alto" });
    expect(porDep["04"]).toEqual({
      dep: "04", departamento: "AREQUIPA", muy_alto: 0, alto: 0, medio: 0, bajo: 0, muy_bajo: 0, total: 0, nivel_max: null,
    });
    expect(porDep["15"] && g.features[14].geometry.type).toBe("MultiPolygon");
  });

  it("nivel=muy_alto deja solo los departamentos con ese nivel", async () => {
    const { g } = await geojson("?nivel=muy_alto");
    expect(g.features.map((f: any) => f.properties.dep)).toEqual(["15"]);
  });

  it("departamento=15 deja uno", async () => {
    const { g } = await geojson("?departamento=15");
    expect(g.features).toHaveLength(1);
    expect(g.features[0].properties.departamento).toBe("LIMA");
  });

  it("parámetros inválidos dan 400", async () => {
    expect((await pedir("/api/v1/riesgos.geojson?nivel=extremo")).status).toBe(400);
    expect((await pedir("/api/v1/riesgos.geojson?departamento=99")).status).toBe(400);
  });
});
