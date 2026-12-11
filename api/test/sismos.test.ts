import { describe, expect, it } from "vitest";
import { pedir, pedirJson } from "./ayuda";

async function ids(consulta: string): Promise<string[]> {
  const { r, cuerpo } = await pedirJson(`/api/v1/sismos${consulta}`);
  expect(r.status).toBe(200);
  return cuerpo.sismos.map((s: any) => s.id);
}

describe("GET /api/v1/sismos", () => {
  it("por omisión: zona Perú, últimos 30 días, límite 1000, más recientes primero", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=60");
    expect(cuerpo.limite).toBe(1000);
    expect(cuerpo.total).toBe(3);
    expect(cuerpo.sismos.map((s: any) => s.id)).toEqual(["PRUEBA-RECIENTE", "PRUEBA-JUNIN", "PRUEBA-MAR"]);
  });

  it("cada sismo trae nivel_riesgo: el más alto del distrito o null", async () => {
    const { cuerpo } = await pedirJson("/api/v1/sismos");
    const porId = Object.fromEntries(cuerpo.sismos.map((s: any) => [s.id, s.nivel_riesgo]));
    expect(porId).toEqual({ "PRUEBA-RECIENTE": "Muy Alto", "PRUEBA-JUNIN": "Alto", "PRUEBA-MAR": null });
  });

  it("filtra por mag_min", async () => {
    expect(await ids("?mag_min=4.5")).toEqual(["PRUEBA-RECIENTE", "PRUEBA-JUNIN"]);
  });

  it("filtra por departamento con código, con nombre con tilde y sin tilde", async () => {
    expect(await ids("?departamento=12")).toEqual(["PRUEBA-JUNIN"]);
    expect(await ids("?departamento=JUN%C3%8DN")).toEqual(["PRUEBA-JUNIN"]);
    expect(await ids("?departamento=junin")).toEqual(["PRUEBA-JUNIN"]);
    expect(await ids("?departamento=Lima")).toEqual(["PRUEBA-RECIENTE"]);
  });

  it("desde y hasta incluyen todo el día de hasta", async () => {
    expect(await ids("?desde=2025-03-10&hasta=2025-03-12")).toEqual(["PRUEBA-2025B", "PRUEBA-2025A"]);
  });

  it("acepta los años límite 1900 y 2100", async () => {
    expect((await pedir("/api/v1/sismos?desde=1900-01-01&hasta=2100-12-31")).status).toBe(200);
  });

  it("zona=todas incluye los de fuera de Perú", async () => {
    expect(await ids("?zona=todas")).toEqual(["PRUEBA-FUERA", "PRUEBA-RECIENTE", "PRUEBA-JUNIN", "PRUEBA-MAR"]);
  });

  it("total cuenta sin aplicar el límite", async () => {
    const { cuerpo } = await pedirJson("/api/v1/sismos?desde=2025-01-01&limite=2");
    expect(cuerpo.limite).toBe(2);
    expect(cuerpo.sismos).toHaveLength(2);
    expect(cuerpo.total).toBe(7);
  });

  it.each([
    ["limite=0", "limite"],
    ["limite=5001", "limite"],
    ["mag_min=abc", "mag_min"],
    ["desde=2026-13-01", "desde"],
    ["departamento=Atlantida", "departamento"],
    ["hasta=9999-12-31", "hasta"],
    ["desde=1899-12-31", "desde"],
    ["desde=2101-01-01", "desde"],
    ["color=rojo", "color"],
  ])("%s da 400 con el nombre del parámetro", async (consulta, parametro) => {
    const r = await pedir(`/api/v1/sismos?${consulta}`);
    expect(r.status).toBe(400);
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    const cuerpo = (await r.json()) as { error: string };
    expect(cuerpo.error).toContain(parametro);
  });
});
