// Capa mínima de acceso a la base: PostgreSQL (producción) o D1 local (solo pruebas).
//
// Las consultas se escriben una sola vez con marcadores `?`; la implementación de PostgreSQL los pasa a $1, $2...
// Se usa PostgreSQL si existe env.HYPERDRIVE (cadena de Hyperdrive) o el secreto env.DATABASE_URL (conexión TCP
// directa con TLS obligatorio); si no, la D1 local de las pruebas (env.DB). La conexión se abre en la primera consulta, así que un acierto
// de caché no conecta, y se cierra al final de cada petición (ver index.ts).

import type { Env } from "./tipos";

export type Fila = Record<string, unknown>;

export interface Consulta {
  sql: string;
  valores?: unknown[];
}

export interface BaseDatos {
  readonly motor: "d1" | "postgres";
  /** Todas las filas como objetos. */
  todas<T = Fila>(sql: string, valores?: unknown[]): Promise<T[]>;
  /** La primera fila o null. */
  primera<T = Fila>(sql: string, valores?: unknown[]): Promise<T | null>;
  /** Varias consultas de lectura (en D1, un solo DB.batch()). Devuelve las filas de cada una, en orden. */
  varias(consultas: Consulta[]): Promise<Fila[][]>;
  /** [nombres de columna, ...filas como arreglos], aunque no haya filas. */
  tabla(sql: string, valores?: unknown[]): Promise<unknown[][]>;
  /** Libera la conexión, si se abrió. */
  cerrar(): Promise<void>;
}

// ---------------------------------------------------------------- D1

export class BaseD1 implements BaseDatos {
  readonly motor = "d1";

  constructor(private readonly db: D1Database) {}

  private preparar(sql: string, valores: unknown[] = []): D1PreparedStatement {
    return this.db.prepare(sql).bind(...valores);
  }

  async todas<T = Fila>(sql: string, valores?: unknown[]): Promise<T[]> {
    return (await this.preparar(sql, valores).all<T>()).results;
  }

  async primera<T = Fila>(sql: string, valores?: unknown[]): Promise<T | null> {
    return this.preparar(sql, valores).first<T>();
  }

  async varias(consultas: Consulta[]): Promise<Fila[][]> {
    const resultados = await this.db.batch(consultas.map((c) => this.preparar(c.sql, c.valores)));
    return resultados.map((r) => (r?.results ?? []) as Fila[]);
  }

  async tabla(sql: string, valores?: unknown[]): Promise<unknown[][]> {
    return this.preparar(sql, valores).raw({ columnNames: true });
  }

  async cerrar(): Promise<void> {}
}

// ---------------------------------------------------------------- PostgreSQL

/** Pasa los `?` a $1, $2... sin tocar los que estén dentro de literales ('...') o identificadores ("..."). */
export function marcadoresPostgres(sql: string): string {
  let salida = "";
  let n = 0;
  let comilla: string | null = null;
  for (const c of sql) {
    if (comilla) {
      if (c === comilla) comilla = null; // una comilla doble ('') cierra y vuelve a abrir: el resultado es el mismo
      salida += c;
    } else if (c === "'" || c === '"') {
      comilla = c;
      salida += c;
    } else if (c === "?") {
      n += 1;
      salida += `$${n}`;
    } else {
      salida += c;
    }
  }
  return salida;
}

// node-postgres entrega bigint (COUNT, SUM de integer) y numeric como texto; D1 los entrega como número.
// Se convierten a number para no cambiar el contrato de las respuestas JSON, CSV y GeoJSON.
const OID_INT8 = 20;
const OID_NUMERIC = 1700;

function aNumero(valor: unknown, oid: number): unknown {
  if ((oid === OID_INT8 || oid === OID_NUMERIC) && typeof valor === "string") return Number(valor);
  return valor;
}

/** Quita de la URL los parámetros de TLS: el Worker exige TLS siempre en la conexión directa. */
function sinParametrosTls(cadena: string): string {
  try {
    const url = new URL(cadena);
    for (const p of ["sslmode", "ssl", "sslnegotiation", "uselibpqcompat"]) url.searchParams.delete(p);
    return url.toString();
  } catch {
    return cadena;
  }
}

type ClientePg = Pick<import("pg").Client, "connect" | "query" | "end" | "on">;
export type CrearClientePg = (config: import("pg").ConfigCliente) => Promise<ClientePg>;

// pg se importa solo cuando se usa PostgreSQL: con D1 el módulo no se evalúa.
const crearClientePg: CrearClientePg = async (config) => new (await import("pg")).Client(config);

export class BasePostgres implements BaseDatos {
  readonly motor = "postgres";
  private cliente: Promise<ClientePg> | null = null;

  /**
   * `tlsObligatorio`: true en la conexión directa; con Hyperdrive el TLS hacia la base lo pone Hyperdrive.
   * `crear` se sustituye en las pruebas.
   */
  constructor(
    private readonly cadena: string,
    private readonly tlsObligatorio: boolean,
    private readonly crear: CrearClientePg = crearClientePg,
  ) {}

  private conectar(): Promise<ClientePg> {
    this.cliente ??= (async () => {
      const cliente = await this.crear(
        this.tlsObligatorio
          ? { connectionString: sinParametrosTls(this.cadena), ssl: true }
          : { connectionString: this.cadena },
      );
      // Un error del socket fuera de una consulta no debe tumbar el isolate: la consulta en curso ya falla sola.
      cliente.on("error", () => {});
      await cliente.connect();
      return cliente;
    })();
    return this.cliente;
  }

  async todas<T = Fila>(sql: string, valores: unknown[] = []): Promise<T[]> {
    const cliente = await this.conectar();
    const r = await cliente.query<Fila>({ text: marcadoresPostgres(sql), values: valores });
    const oids = new Map(r.fields.map((f) => [f.name, f.dataTypeID]));
    return r.rows.map((fila) => {
      const salida: Fila = {};
      for (const [k, v] of Object.entries(fila)) salida[k] = aNumero(v, oids.get(k) ?? 0);
      return salida as T;
    });
  }

  async primera<T = Fila>(sql: string, valores?: unknown[]): Promise<T | null> {
    return (await this.todas<T>(sql, valores))[0] ?? null;
  }

  async varias(consultas: Consulta[]): Promise<Fila[][]> {
    // Un cliente atiende una consulta a la vez: van en orden por la misma conexión.
    const salida: Fila[][] = [];
    for (const c of consultas) salida.push(await this.todas(c.sql, c.valores));
    return salida;
  }

  async tabla(sql: string, valores: unknown[] = []): Promise<unknown[][]> {
    const cliente = await this.conectar();
    const r = await cliente.query<unknown[]>({ text: marcadoresPostgres(sql), values: valores, rowMode: "array" });
    const oids = r.fields.map((f) => f.dataTypeID);
    return [r.fields.map((f) => f.name), ...r.rows.map((fila) => fila.map((v, i) => aNumero(v, oids[i] ?? 0)))];
  }

  async cerrar(): Promise<void> {
    if (!this.cliente) return;
    const pendiente = this.cliente;
    this.cliente = null;
    try {
      await (await pendiente).end();
    } catch {
      // La conexión nunca se abrió o ya estaba cerrada.
    }
  }
}

// ---------------------------------------------------------------- elección

export function abrirBaseDatos(env: Env): BaseDatos {
  const hyperdrive = env.HYPERDRIVE?.connectionString;
  if (hyperdrive) return new BasePostgres(hyperdrive, false);
  if (env.DATABASE_URL) return new BasePostgres(env.DATABASE_URL, true);
  if (env.DB) return new BaseD1(env.DB);
  throw new Error("No hay base configurada: falta HYPERDRIVE o DATABASE_URL");
}
