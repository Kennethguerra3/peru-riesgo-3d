import { createExecutionContext, waitOnExecutionContext } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { describe, expect, it } from "vitest";
import { BaseD1, BasePostgres, type CrearClientePg, abrirBaseDatos, marcadoresPostgres } from "../src/bd";
import { TABLAS, consultarTabla } from "../src/consultas";
import worker from "../src/index";
import { BASE } from "./ayuda";

// Cadena inventada: no se conecta nunca (el cliente es falso o el puerto no escucha).
const CADENA = "postgres://lector:clave-falsa@127.0.0.1:1/base?sslmode=disable";

interface Pedido {
  text: string;
  values?: unknown[];
  rowMode?: "array";
}

function clienteFalso(respuestas: { fields: { name: string; dataTypeID: number }[]; rows: unknown[] }[]) {
  const registro = { configs: [] as unknown[], pedidos: [] as Pedido[], conectado: 0, cerrado: 0 };
  const crear: CrearClientePg = async (config) => {
    registro.configs.push(config);
    const cliente = {
      async connect() {
        registro.conectado += 1;
      },
      async query(pedido: Pedido) {
        registro.pedidos.push(pedido);
        const r = respuestas.shift() ?? { fields: [], rows: [] };
        return { ...r, rowCount: r.rows.length };
      },
      async end() {
        registro.cerrado += 1;
      },
      on() {
        return cliente;
      },
    };
    return cliente as unknown as Awaited<ReturnType<CrearClientePg>>;
  };
  return { crear, registro };
}

describe("marcadores de PostgreSQL", () => {
  it("pasa ? a $n fuera de literales e identificadores", () => {
    expect(marcadoresPostgres("SELECT a FROM t WHERE b = ? AND c = '¿?' AND \"d?\" > ? LIMIT ?")).toBe(
      "SELECT a FROM t WHERE b = $1 AND c = '¿?' AND \"d?\" > $2 LIMIT $3",
    );
    expect(marcadoresPostgres("SELECT 'it''s ?' WHERE x = ?")).toBe("SELECT 'it''s ?' WHERE x = $1");
  });
});

describe("BasePostgres con cliente falso", () => {
  it("normaliza bigint y numeric a number y conserva el resto", async () => {
    const { crear, registro } = clienteFalso([
      {
        fields: [
          { name: "dep", dataTypeID: 25 },
          { name: "total", dataTypeID: 20 },
          { name: "media", dataTypeID: 1700 },
          { name: "mag", dataTypeID: 701 },
        ],
        rows: [{ dep: "15", total: "42", media: "2.5", mag: 6.1 }],
      },
    ]);
    const bd = new BasePostgres(CADENA, true, crear);
    const filas = await bd.todas("SELECT dep, COUNT(*) AS total FROM t WHERE dep = ? LIMIT ?", ["15", 10]);
    expect(filas).toEqual([{ dep: "15", total: 42, media: 2.5, mag: 6.1 }]);
    expect(registro.pedidos[0]).toEqual({
      text: "SELECT dep, COUNT(*) AS total FROM t WHERE dep = $1 LIMIT $2",
      values: ["15", 10],
    });
  });

  it("exige TLS en la conexión directa y quita sslmode de la cadena", async () => {
    const { crear, registro } = clienteFalso([{ fields: [], rows: [] }]);
    await new BasePostgres(CADENA, true, crear).todas("SELECT 1");
    const config = registro.configs[0] as { connectionString: string; ssl: unknown };
    expect(config.ssl).toBe(true);
    expect(config.connectionString).not.toContain("sslmode");
  });

  it("con Hyperdrive usa la cadena tal cual y sin opción ssl", async () => {
    const { crear, registro } = clienteFalso([{ fields: [], rows: [] }]);
    await new BasePostgres("postgres://hyperdrive.local/x", false, crear).todas("SELECT 1");
    expect(registro.configs[0]).toEqual({ connectionString: "postgres://hyperdrive.local/x" });
  });

  it("tabla devuelve columnas y filas como arreglos, con números normalizados", async () => {
    const { crear, registro } = clienteFalso([
      { fields: [{ name: "anio", dataTypeID: 23 }, { name: "casos", dataTypeID: 20 }], rows: [[2026, "7"]] },
    ]);
    const bd = new BasePostgres(CADENA, true, crear);
    expect(await bd.tabla("SELECT anio, SUM(casos) AS casos FROM t WHERE anio >= ?", [2000])).toEqual([
      ["anio", "casos"],
      [2026, 7],
    ]);
    expect(registro.pedidos[0]?.rowMode).toBe("array");
  });

  it("varias usa una sola conexión y cerrar la libera; sin consultas no conecta", async () => {
    const { crear, registro } = clienteFalso([]);
    const sinUso = new BasePostgres(CADENA, true, crear);
    await sinUso.cerrar();
    expect(registro.conectado).toBe(0);

    const bd = new BasePostgres(CADENA, true, crear);
    const r = await bd.varias([{ sql: "SELECT 1" }, { sql: "SELECT ?", valores: [2] }]);
    expect(r).toHaveLength(2);
    expect(registro.conectado).toBe(1);
    await bd.cerrar();
    expect(registro.cerrado).toBe(1);
  });

  it("avisos_ubigeo usa la variante de PostgreSQL (sin json_each)", async () => {
    const { crear, registro } = clienteFalso([{ fields: [{ name: "anio", dataTypeID: 23 }], rows: [] }]);
    await consultarTabla(new BasePostgres(CADENA, true, crear), TABLAS.avisos_ubigeo!, new Date());
    expect(registro.pedidos[0]?.text).toContain("jsonb_array_elements_text");
    expect(registro.pedidos[0]?.text).not.toContain("json_each");
  });
});

describe("driver pg en workerd", () => {
  it("se carga con nodejs_compat", async () => {
    const { Client } = await import("pg");
    expect(typeof Client).toBe("function");
  });
});

describe("elección de la base", () => {
  it("D1 si no hay HYPERDRIVE ni DATABASE_URL; PostgreSQL si hay alguno", () => {
    expect(abrirBaseDatos({ ...env }).motor).toBe("d1");
    expect(abrirBaseDatos({ ...env }) instanceof BaseD1).toBe(true);
    expect(abrirBaseDatos({ ...env, DATABASE_URL: CADENA }).motor).toBe("postgres");
    const hyperdrive = { connectionString: "postgres://hyperdrive.local/x" } as unknown as Hyperdrive;
    expect(abrirBaseDatos({ ...env, HYPERDRIVE: hyperdrive }).motor).toBe("postgres");
  });

  it("con DATABASE_URL inalcanzable, /health da 503 sin detalles de la conexión", async () => {
    const ctx = createExecutionContext();
    const r = await worker.fetch(new Request(`${BASE}/api/v1/health`), { ...env, DATABASE_URL: CADENA }, ctx);
    await waitOnExecutionContext(ctx);
    expect(r.status).toBe(503);
    const texto = await r.text();
    expect(texto).not.toContain("127.0.0.1");
    expect(texto).not.toContain("clave-falsa");
  });
});
