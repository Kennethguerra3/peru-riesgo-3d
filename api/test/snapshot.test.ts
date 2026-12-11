import { beforeAll, describe, expect, it } from "vitest";
import { pedirJson } from "./ayuda";

const CLAVES_SISMO = [
  "id", "fecha_utc", "fecha_lima", "lat", "lon", "prof_km", "mag", "nivel_alerta", "ubigeo",
  "departamento", "provincia", "distrito", "en_mar", "fuente", "url", "nivel_riesgo",
];

describe("GET /api/v1/snapshot", () => {
  let r: Response;
  let s: any;

  beforeAll(async () => {
    ({ r, cuerpo: s } = await pedirJson("/api/v1/snapshot"));
  });

  it("responde 200 con todas las claves del contrato y caché de 60 s", () => {
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=60");
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    expect(Object.keys(s).sort()).toEqual(
      ["sismos", "ultimoSismo", "enso", "enfen", "avisos", "riesgos", "dengue", "nivelesAlerta",
        "lastUpdated", "sourceHealth", "mock"].sort(),
    );
    expect(s.mock).toBe(false);
  });

  it("sismos: solo zona Perú y últimos 30 días, más recientes primero", () => {
    const ids = s.sismos.map((x: any) => x.id);
    expect(ids).toEqual(["PRUEBA-RECIENTE", "PRUEBA-JUNIN", "PRUEBA-MAR"]);
    expect(Object.keys(s.sismos[0]).sort()).toEqual([...CLAVES_SISMO].sort());
  });

  it("sismo con datos del ubigeo, fuente y url", () => {
    const x = s.sismos[0];
    expect(x).toMatchObject({
      id: "PRUEBA-RECIENTE", mag: 4.5, ubigeo: "150101", departamento: "LIMA", provincia: "LIMA",
      distrito: "LIMA", fuente: "IGP", url: "https://example.org/sismo/1", nivel_alerta: "Verde",
    });
    expect(x.fecha_utc).toMatch(/Z$/);
    expect(x.fecha_lima).toMatch(/-05:00$/);
  });

  it("nivel_riesgo: toma el más alto entre varias filas del distrito y null si no hay filas", () => {
    const porId = Object.fromEntries(s.sismos.map((x: any) => [x.id, x]));
    expect(porId["PRUEBA-RECIENTE"].nivel_riesgo).toBe("Muy Alto"); // 150101: Medio y " muy alto "
    expect(porId["PRUEBA-JUNIN"].nivel_riesgo).toBe("Alto"); // 120101: ALTO
    expect(porId["PRUEBA-MAR"].nivel_riesgo).toBeNull(); // 040101: sin filas
  });

  it("ultimoSismo es el más reciente de zona Perú", () => {
    expect(s.ultimoSismo.id).toBe("PRUEBA-RECIENTE");
  });

  it("enso trae los dos últimos ICEN, RONI y RNINO34", () => {
    expect(s.enso.icen).toEqual({ anio: 2026, periodo: "10", mes: 10, valor: 0.8 });
    expect(s.enso.icenAnterior).toEqual({ anio: 2026, periodo: "09", mes: 9, valor: 0.6 });
    expect(s.enso.roni).toEqual({ anio: 2026, periodo: "ASO", mes: 9, valor: -0.2 });
    expect(s.enso.rnino34).toEqual({ anio: 2026, periodo: "10", mes: 10, valor: 0.5 });
  });

  it("enfen es el comunicado con mayor (anio, numero)", () => {
    expect(s.enfen).toEqual({
      anio: 2026, numero: 15, fecha: "2026-12-04", estado: "Alerta",
      frase_literal: "Frase de prueba más reciente.", url: "https://example.org/enfen/2026-15",
    });
  });

  it("avisos excluye el vencido y el antiguo sin fin; ubigeos es un arreglo", () => {
    const nros = s.avisos.map((a: any) => a.nro_aviso).sort();
    expect(nros).toEqual([301, 302]);
    const a301 = s.avisos.find((a: any) => a.nro_aviso === 301);
    expect(a301.ubigeos).toEqual(["150101", "120101"]);
    expect(Object.keys(a301).sort()).toEqual(
      ["anio", "nro_aviso", "titulo", "nivel", "inicio_utc", "fin_utc", "ubigeos", "url"].sort(),
    );
    expect(s.avisos.find((a: any) => a.nro_aviso === 302).ubigeos).toEqual([]);
  });

  it("riesgos cuenta por nivel sin distinguir mayúsculas ni espacios", () => {
    expect(s.riesgos).toEqual([
      { dep: "12", departamento: "JUNIN", muy_alto: 0, alto: 1, medio: 0, bajo: 0, muy_bajo: 1, total: 2 },
      { dep: "15", departamento: "LIMA", muy_alto: 1, alto: 0, medio: 1, bajo: 1, muy_bajo: 0, total: 3 },
    ]);
  });

  it("dengue suma el último corte", () => {
    expect(s.dengue).toEqual({ fecha_corte: "2026-12-01", total_casos: 15, fallecidos: 1 });
  });

  it("nivelesAlerta ordenados por magnitud mínima", () => {
    expect(s.nivelesAlerta.map((n: any) => n.nivel)).toEqual(["Verde", "Amarillo", "Rojo"]);
    expect(Object.keys(s.nivelesAlerta[0]).sort()).toEqual(["color", "mag_max", "mag_min", "nivel", "nota"]);
  });

  it("sourceHealth con nombre de la fuente y lastUpdated como el último éxito", () => {
    expect(s.lastUpdated).toBe("2026-12-11T00:00:00Z");
    expect(s.sourceHealth).toEqual([
      { fuente: "S1", nombre: "Fuente de prueba uno", estado: "ok", ultimo_intento_utc: "2026-12-10T12:00:00Z",
        ultimo_exito_utc: "2026-12-10T12:00:00Z", fecha_ultimo_dato_utc: "2026-12-10T11:00:00Z", desactualizada: 0 },
      { fuente: "S2", nombre: "Fuente de prueba dos", estado: "error", ultimo_intento_utc: "2026-12-11T01:00:00Z",
        ultimo_exito_utc: "2026-12-11T00:00:00Z", fecha_ultimo_dato_utc: "2026-12-09T00:00:00Z", desactualizada: 1 },
    ]);
  });
});
