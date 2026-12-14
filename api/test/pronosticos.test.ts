import { env } from "cloudflare:workers";
import { beforeAll, describe, expect, it } from "vitest";
import { BaseD1 } from "../src/bd";
import { isoUtc } from "../src/consultas";
import {
  AVISO_PRONOSTICO, claseDe, consultarEvaluacionesPronostico, consultarPronosticoVigente, contarPorUnidad, rango95,
} from "../src/pronosticos";
import { pedir, pedirJson } from "./ayuda";

// DATOS DE PRUEBA SINTÉTICOS. Tablas pron_* mínimas en SQLite (la D1 local no las trae: viven en
// etl/pronostico/esquema_pronostico.sql, solo en PostgreSQL). La vista emula el DISTINCT ON de PostgreSQL
// con ROW_NUMBER: revisión, luego definitiva, luego preliminar; a igual tipo, la evaluación más reciente.
const ESQUEMA = [
  "DROP VIEW IF EXISTS pron_evaluacion_vigente",
  "DROP TABLE IF EXISTS pron_evaluaciones",
  "DROP TABLE IF EXISTS pron_emitidos",
  "DROP TABLE IF EXISTS pron_emisiones",
  "DROP TABLE IF EXISTS pron_modelos",
  `CREATE TABLE pron_modelos (modelo TEXT NOT NULL, version TEXT NOT NULL, hash_parametros TEXT NOT NULL,
    rol TEXT NOT NULL, registrado_utc TEXT NOT NULL, PRIMARY KEY (modelo, version))`,
  `CREATE TABLE pron_emisiones (emision_id TEXT PRIMARY KEY, modelo TEXT NOT NULL, version TEXT NOT NULL,
    emitido_utc TEXT NOT NULL, plazo TEXT NOT NULL, ventana_inicio_utc TEXT NOT NULL, ventana_fin_utc TEXT NOT NULL,
    catalogo_hasta_utc TEXT NOT NULL, hash_contenido TEXT NOT NULL)`,
  `CREATE TABLE pron_emitidos (emision_id TEXT NOT NULL, unidad_tipo TEXT NOT NULL, unidad TEXT NOT NULL,
    mag_min REAL NOT NULL, tasa_esperada REAL NOT NULL, probabilidad REAL NOT NULL)`,
  `CREATE TABLE pron_evaluaciones (emision_id TEXT NOT NULL, tipo TEXT NOT NULL, evaluado_utc TEXT NOT NULL,
    mag_min REAL NOT NULL, unidad_tipo TEXT NOT NULL, n_observado INTEGER NOT NULL, n_esperado REAL NOT NULL,
    n_delta1 REAL, n_delta2 REAL, l_cuantil REAL, s_cuantil REAL, m_cuantil REAL, brier REAL,
    sismos_json TEXT NOT NULL, nb_delta1 REAL, nb_delta2 REAL, nb_dispersion REAL)`,
  `CREATE VIEW pron_evaluacion_vigente AS
    SELECT * FROM (
      SELECT e.*, m.modelo, m.version, m.plazo, m.ventana_inicio_utc, m.ventana_fin_utc,
        ROW_NUMBER() OVER (PARTITION BY e.emision_id, e.mag_min, e.unidad_tipo
          ORDER BY CASE e.tipo WHEN 'revision' THEN 0 WHEN 'definitiva' THEN 1 ELSE 2 END, e.evaluado_utc DESC) AS orden
      FROM pron_evaluaciones e JOIN pron_emisiones m USING (emision_id)
    ) AS t WHERE orden = 1`,
];

const DIA = 86_400_000;
const ahora = new Date();
const VIGENTE_INICIO = isoUtc(new Date(ahora.getTime() - 10 * DIA));
const VIGENTE_FIN = isoUtc(new Date(ahora.getTime() + 20 * DIA));
const VIGENTE_EMITIDO = isoUtc(new Date(ahora.getTime() - 12 * DIA));

const E_ENE = "poisson_suavizado@1.0.0|mes|2025-01-01T05:00:00Z";
const E_FEB = "poisson_suavizado@1.0.0|mes|2025-02-01T05:00:00Z";
const E_VIG = `poisson_suavizado@1.0.0|mes|${VIGENTE_INICIO}`;

// sismos_json: [sismo_id, fecha_utc, lat, lon, mag, unidad]; en la fila de departamento, unidad = código o null.
const SISMOS_DEP_ENE = JSON.stringify([
  ["a", "2025-01-03T00:00:00Z", -12.1, -77.0, 5.2, "15"],
  ["b", "2025-01-09T00:00:00Z", -12.3, -76.9, 5.0, "15"],
  ["c", "2025-01-12T00:00:00Z", -16.4, -71.5, 5.4, "04"],
  ["d", "2025-01-20T00:00:00Z", -5.0, -82.5, 5.1, null],
  ["e", "2025-01-28T00:00:00Z", -16.0, -72.0, 5.6, "04"],
]);

interface Insercion {
  sql: string;
  valores: unknown[];
}

function emitido(emision: string, tipo: string, unidad: string, mag: number, tasa: number, prob: number): Insercion {
  return {
    sql: "INSERT INTO pron_emitidos VALUES (?, ?, ?, ?, ?, ?)",
    valores: [emision, tipo, unidad, mag, tasa, prob],
  };
}

function evaluacion(
  emision: string, tipo: string, evaluado: string, mag: number, unidadTipo: string, nObs: number, nEsp: number,
  extra: Partial<Record<"n_delta1" | "n_delta2" | "l_cuantil" | "s_cuantil" | "m_cuantil" | "brier" | "nb_delta1" |
    "nb_delta2" | "nb_dispersion", number>>, sismosJson: string,
): Insercion {
  return {
    sql: `INSERT INTO pron_evaluaciones (emision_id, tipo, evaluado_utc, mag_min, unidad_tipo, n_observado, n_esperado,
      n_delta1, n_delta2, l_cuantil, s_cuantil, m_cuantil, brier, sismos_json, nb_delta1, nb_delta2, nb_dispersion)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    valores: [
      emision, tipo, evaluado, mag, unidadTipo, nObs, nEsp, extra.n_delta1 ?? null, extra.n_delta2 ?? null,
      extra.l_cuantil ?? null, extra.s_cuantil ?? null, extra.m_cuantil ?? null, extra.brier ?? null, sismosJson,
      extra.nb_delta1 ?? null, extra.nb_delta2 ?? null, extra.nb_dispersion ?? null,
    ],
  };
}

const DATOS: Insercion[] = [
  { sql: "INSERT INTO pron_modelos VALUES (?, ?, ?, ?, ?)", valores: ["poisson_suavizado", "1.0.0", "abc123def4567890", "referencia", "2024-12-01T00:00:00Z"] },
  { sql: "INSERT INTO pron_modelos VALUES (?, ?, ?, ?, ?)", valores: ["viejo", "0.1.0", "000000000000", "retirado", "2025-06-01T00:00:00Z"] },
  ...[
    [E_ENE, "2024-12-25T12:00:00Z", "2025-01-01T05:00:00Z", "2025-02-01T05:00:00Z"],
    [E_FEB, "2025-01-25T12:00:00Z", "2025-02-01T05:00:00Z", "2025-03-01T05:00:00Z"],
    [E_VIG, VIGENTE_EMITIDO, VIGENTE_INICIO, VIGENTE_FIN],
  ].map(([id, emitidoUtc, inicio, fin]) => ({
    sql: "INSERT INTO pron_emisiones VALUES (?, ?, ?, ?, 'mes', ?, ?, ?, ?)",
    valores: [id, "poisson_suavizado", "1.0.0", emitidoUtc, inicio, fin, emitidoUtc, `hash-${id}`],
  })),
  // Lo emitido: país, tres departamentos y una celda (la celda no debe salir en ninguna respuesta).
  ...[E_ENE, E_FEB, E_VIG].flatMap((e) => [
    emitido(e, "pais", "PE", 4.5, 12.32, 0.9988),
    emitido(e, "pais", "PE", 5, 3.89, 0.9796),
    emitido(e, "departamento", "15", 5, 0.41, 0.33),
    emitido(e, "departamento", "04", 5, 0.2, 0.18),
    emitido(e, "departamento", "12", 5, 0.05, 0.05),
    emitido(e, "departamento", "15", 4.5, 1.2, 0.7),
    emitido(e, "celda", "1234", 5, 0.01, 0.01),
  ]),
  // Enero: una preliminar vieja y la definitiva (la vista debe tomar la definitiva).
  evaluacion(E_ENE, "preliminar", "2025-02-08T12:00:00Z", 5, "pais", 4, 3.89, { n_delta1: 0.5, n_delta2: 0.7 }, "[]"),
  evaluacion(E_ENE, "definitiva", "2025-03-01T12:00:00Z", 5, "pais", 5, 3.89,
    { n_delta1: 0.3, n_delta2: 0.8, nb_delta1: 0.4, nb_delta2: 0.7, nb_dispersion: 5.1, m_cuantil: 0.6 }, "[]"),
  evaluacion(E_ENE, "definitiva", "2025-03-01T12:00:00Z", 5, "departamento", 4, 0.66,
    { brier: 0.12, l_cuantil: 0.4 }, SISMOS_DEP_ENE),
  evaluacion(E_ENE, "definitiva", "2025-03-01T12:00:00Z", 5, "celda", 5, 3.89,
    { l_cuantil: 0.3, s_cuantil: 0.5 }, "esto no es JSON: la fila de celdas no se lee"),
  evaluacion(E_ENE, "definitiva", "2025-03-01T12:00:00Z", 4.5, "pais", 25, 12.32, { n_delta1: 0.001, n_delta2: 0.9995 }, "[]"),
  // Febrero: solo preliminar.
  evaluacion(E_FEB, "preliminar", "2025-03-08T12:00:00Z", 5, "pais", 0, 3.89, { n_delta1: 1, n_delta2: 0.0204 }, "[]"),
  evaluacion(E_FEB, "preliminar", "2025-03-08T12:00:00Z", 5, "departamento", 0, 0.66, { brier: 0.05 }, "[]"),
];

async function ejecutar(sentencias: Insercion[]): Promise<void> {
  const db = env.DB!;
  await db.batch(sentencias.map((s) => db.prepare(s.sql).bind(...s.valores)));
}

beforeAll(async () => {
  await ejecutar(ESQUEMA.map((sql) => ({ sql, valores: [] })));
});

// ---------------------------------------------------------------- funciones puras

describe("rango95", () => {
  it("Poisson con media 4 da [1, 8]", () => {
    expect(rango95(4)).toEqual([1, 8]);
    expect(rango95(4, null)).toEqual([1, 8]);
    // Dispersión 1 o menor no es binomial negativa: queda Poisson.
    expect(rango95(4, 1)).toEqual([1, 8]);
  });

  it("la binomial negativa con la misma media es más ancha que Poisson", () => {
    const [pi, ps] = rango95(4)!;
    const [bi, bs] = rango95(4, 3)!;
    expect(bi).toBeLessThanOrEqual(pi);
    expect(bs).toBeGreaterThan(ps);
    expect(bs - bi).toBeGreaterThan(ps - pi);
  });

  it("cumple la definición de cuantil con la función de distribución", () => {
    // Poisson media 3.89: F(0) = 0,0204 < 0,025 y F(1) = 0,1 ≥ 0,025.
    expect(rango95(3.89)![0]).toBe(1);
    // Media grande: e^-μ no cabe en un double, pero el cálculo en logaritmos sí.
    const [i, s] = rango95(1000)!;
    expect(i).toBeGreaterThan(930);
    expect(i).toBeLessThan(945);
    expect(s).toBeGreaterThan(1055);
    expect(s).toBeLessThan(1070);
  });

  it("media 0 da [0, 0] y una media inválida da null", () => {
    expect(rango95(0)).toEqual([0, 0]);
    expect(rango95(Number.NaN)).toBeNull();
    expect(rango95(-1)).toBeNull();
  });
});

describe("contarPorUnidad y claseDe", () => {
  it("cuenta por el sexto elemento y salta los null", () => {
    const c = contarPorUnidad(SISMOS_DEP_ENE)!;
    expect(Object.fromEntries(c)).toEqual({ "15": 2, "04": 2 });
    expect(contarPorUnidad("no es JSON")).toBeNull();
    expect(contarPorUnidad(null)).toBeNull();
  });

  it("agrupa por décimas y deja 1 en la última clase", () => {
    expect(claseDe(0)).toBe(0);
    expect(claseDe(0.0999)).toBe(0);
    expect(claseDe(0.1)).toBe(1);
    expect(claseDe(0.33)).toBe(3);
    expect(claseDe(0.7)).toBe(7);
    expect(claseDe(1)).toBe(9);
  });
});

// ---------------------------------------------------------------- tablas vacías

describe("registro vacío (antes de la primera emisión)", () => {
  it("vigente: modelo, emisión y última emisión en null, listas vacías", async () => {
    const v = await consultarPronosticoVigente(new BaseD1(env.DB!), new Date());
    expect(v).toEqual({
      modelo: null, emision: null, pais: [], departamentos: [], ultima_emision_utc: null, aviso: AVISO_PRONOSTICO,
    });
  });

  it("evaluaciones: sin ventanas y resumen en cero", async () => {
    const e = await consultarEvaluacionesPronostico(new BaseD1(env.DB!), null);
    expect(e).toEqual({ ventanas: [], resumen: { ventanas_definitivas: 0, por_magnitud: [], confiabilidad: [] } });
  });
});

// ---------------------------------------------------------------- con datos

describe("con dos ventanas evaluadas y una vigente", () => {
  beforeAll(async () => {
    await ejecutar(DATOS);
  });

  it("GET /vigente: modelo de referencia, emisión cuya ventana contiene ahora, país y departamentos sin celdas", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos/pronosticos/vigente");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=3600");
    expect(r.headers.get("Content-Type")).toBe("application/json; charset=utf-8");
    expect(cuerpo.modelo).toEqual({
      modelo: "poisson_suavizado", version: "1.0.0", rol: "referencia", hash_parametros: "abc123def4567890",
      registrado_utc: "2024-12-01T00:00:00Z",
    });
    expect(cuerpo.emision).toEqual({
      emision_id: E_VIG, emitido_utc: VIGENTE_EMITIDO, ventana_inicio_utc: VIGENTE_INICIO, ventana_fin_utc: VIGENTE_FIN,
      plazo: "mes", hash_contenido: `hash-${E_VIG}`, catalogo_hasta_utc: VIGENTE_EMITIDO,
    });
    expect(cuerpo.pais).toEqual([
      { mag_min: 4.5, tasa_esperada: 12.32, probabilidad: 0.9988 },
      { mag_min: 5, tasa_esperada: 3.89, probabilidad: 0.9796 },
    ]);
    expect(cuerpo.departamentos.map((d: { unidad: string; mag_min: number }) => `${d.unidad}/${d.mag_min}`))
      .toEqual(["04/5", "12/5", "15/4.5", "15/5"]);
    expect(cuerpo.departamentos[3]).toEqual({ unidad: "15", nombre: "Lima", mag_min: 5, tasa_esperada: 0.41, probabilidad: 0.33 });
    expect(JSON.stringify(cuerpo)).not.toContain("1234");
    expect(cuerpo.ultima_emision_utc).toBe(VIGENTE_EMITIDO);
    expect(cuerpo.aviso).toBe(AVISO_PRONOSTICO);
  });

  it("vigente sin emisión para ahora: modelo presente, emisión null, última emisión conservada", async () => {
    const v = await consultarPronosticoVigente(new BaseD1(env.DB!), new Date("2030-06-15T00:00:00Z"));
    expect(v.modelo?.rol).toBe("referencia");
    expect(v.emision).toBeNull();
    expect(v.pais).toEqual([]);
    expect(v.departamentos).toEqual([]);
    expect(v.ultima_emision_utc).toBe(VIGENTE_EMITIDO);
  });

  it("GET /evaluaciones sin desde: ventanas evaluadas de la más reciente a la más antigua", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos/pronosticos/evaluaciones");
    expect(r.status).toBe(200);
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=3600");
    // La vigente aún no tiene evaluación: no aparece.
    expect(cuerpo.ventanas.map((v: { emision_id: string }) => v.emision_id)).toEqual([E_FEB, E_ENE]);

    const feb = cuerpo.ventanas[0];
    expect(feb.tipo).toBe("preliminar");
    expect(feb.magnitudes[0]).toMatchObject({
      mag_min: 5, n_observado: 0, distribucion: "poisson", rango_95: [1, 8], dentro_del_rango: false,
    });

    const ene = cuerpo.ventanas[1];
    expect(ene).toMatchObject({
      modelo: "poisson_suavizado", version: "1.0.0", ventana_inicio_utc: "2025-01-01T05:00:00Z",
      ventana_fin_utc: "2025-02-01T05:00:00Z", tipo: "definitiva", evaluado_utc: "2025-03-01T12:00:00Z",
    });
    expect(ene.magnitudes.map((m: { mag_min: number }) => m.mag_min)).toEqual([4.5, 5]);
    const m5 = ene.magnitudes[1];
    // La definitiva gana a la preliminar vieja (n_observado 5, no 4).
    expect(m5).toMatchObject({
      mag_min: 5, n_observado: 5, n_esperado: 3.89, distribucion: "binomial_negativa", dentro_del_rango: true,
      n_delta1: 0.3, n_delta2: 0.8, nb_delta1: 0.4, nb_delta2: 0.7, nb_dispersion: 5.1, probabilidad_pais: 0.9796,
      brier_departamentos: 0.12, l_cuantil_departamentos: 0.4, l_cuantil_celdas: 0.3, s_cuantil: 0.5, m_cuantil: 0.6,
    });
    expect(m5.rango_95).toEqual(rango95(3.89, 5.1));
    const poisson = rango95(3.89)!;
    expect(m5.rango_95[1] - m5.rango_95[0]).toBeGreaterThan(poisson[1] - poisson[0]);
    // Conteo por departamento desde sismos_json; ordenados por código.
    expect(m5.departamentos).toEqual([
      { unidad: "04", nombre: "Arequipa", probabilidad: 0.18, tasa_esperada: 0.2, n_observado: 2 },
      { unidad: "12", nombre: "Junín", probabilidad: 0.05, tasa_esperada: 0.05, n_observado: 0 },
      { unidad: "15", nombre: "Lima", probabilidad: 0.33, tasa_esperada: 0.41, n_observado: 2 },
    ]);
    // M4.5: sin deltas de binomial negativa, Poisson; delta1 < 0,025, fuera del rango. Sin fila de departamento: null.
    const m45 = ene.magnitudes[0];
    expect(m45).toMatchObject({ distribucion: "poisson", dentro_del_rango: false, nb_dispersion: null, brier_departamentos: null });
    expect(m45.departamentos).toEqual([
      { unidad: "15", nombre: "Lima", probabilidad: 0.7, tasa_esperada: 1.2, n_observado: null },
    ]);
  });

  it("resumen: solo definitivas; dentro del rango por magnitud y confiabilidad por décimas", async () => {
    const { cuerpo } = await pedirJson("/api/v1/sismos/pronosticos/evaluaciones");
    expect(cuerpo.resumen).toEqual({
      ventanas_definitivas: 1,
      por_magnitud: [
        { mag_min: 4.5, ventanas: 1, dentro_del_rango: 0 },
        { mag_min: 5, ventanas: 1, dentro_del_rango: 1 },
      ],
      confiabilidad: [
        {
          mag_min: 5,
          clases: [
            { desde: 0, hasta: 0.1, casos: 1, ocurrio: 0 },
            { desde: 0.1, hasta: 0.2, casos: 1, ocurrio: 1 },
            { desde: 0.3, hasta: 0.4, casos: 1, ocurrio: 1 },
          ],
        },
      ],
    });
  });

  it("GET /evaluaciones?desde=2025-02 deja solo las ventanas desde febrero", async () => {
    const { r, cuerpo } = await pedirJson("/api/v1/sismos/pronosticos/evaluaciones?desde=2025-02");
    expect(r.status).toBe(200);
    expect(cuerpo.ventanas.map((v: { emision_id: string }) => v.emision_id)).toEqual([E_FEB]);
    expect(cuerpo.resumen.ventanas_definitivas).toBe(0);
    const todas = await pedirJson("/api/v1/sismos/pronosticos/evaluaciones?desde=2024-12");
    expect(todas.cuerpo.ventanas).toHaveLength(2);
  });

  it.each([
    ["desde=2025-13", "desde"],
    ["desde=2025-1", "desde"],
    ["desde=2025-01-01", "desde"],
    ["desde=abc", "desde"],
    ["desde=2025-01&desde=2025-02", "desde"],
    ["mag_min=5", "mag_min"],
  ])("%s da 400 con el nombre del parámetro", async (consulta, parametro) => {
    const r = await pedir(`/api/v1/sismos/pronosticos/evaluaciones?${consulta}`);
    expect(r.status).toBe(400);
    const cuerpo = (await r.json()) as { error: string };
    expect(cuerpo.error).toContain(parametro);
  });

  it("el campeón tiene prioridad sobre la referencia", async () => {
    await ejecutar([{
      sql: "INSERT INTO pron_modelos VALUES (?, ?, ?, ?, ?)",
      valores: ["etas", "1.0.0", "fedcba9876543210", "campeon", "2024-11-01T00:00:00Z"],
    }]);
    const v = await consultarPronosticoVigente(new BaseD1(env.DB!), new Date());
    expect(v.modelo).toMatchObject({ modelo: "etas", rol: "campeon" });
    // Ese modelo no tiene emisiones.
    expect(v.emision).toBeNull();
    expect(v.ultima_emision_utc).toBeNull();
  });

  it("dentro_del_rango usa el delta sin redondear: 0,02497 queda fuera aunque se muestre 0,025", async () => {
    const E_MAR = "poisson_suavizado@1.0.0|mes|2025-03-01T05:00:00Z";
    await ejecutar([
      {
        sql: "INSERT INTO pron_emisiones VALUES (?, ?, ?, ?, 'mes', ?, ?, ?, ?)",
        valores: [E_MAR, "poisson_suavizado", "1.0.0", "2025-02-25T12:00:00Z", "2025-03-01T05:00:00Z",
          "2025-04-01T05:00:00Z", "2025-02-25T12:00:00Z", "hash-mar"],
      },
      emitido(E_MAR, "pais", "PE", 5, 3.69, 0.975),
      evaluacion(E_MAR, "definitiva", "2025-05-08T12:00:00Z", 5, "pais", 0, 3.69, { n_delta1: 1, n_delta2: 0.02497 }, "[]"),
    ]);
    const e = await consultarEvaluacionesPronostico(new BaseD1(env.DB!), "2025-03");
    const m5 = e.ventanas.find((v) => v.emision_id === E_MAR)?.magnitudes.find((m) => m.mag_min === 5);
    expect(m5).toMatchObject({ n_delta2: 0.025, dentro_del_rango: false, rango_95: [1, 8] });
  });
});
