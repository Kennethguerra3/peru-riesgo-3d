// Tipos mínimos de node-postgres (`pg`) para lo que usa src/bd.ts. El paquete no trae tipos propios y así no
// hace falta sumar @types/pg como dependencia.
declare module "pg" {
  export interface CampoPg {
    name: string;
    dataTypeID: number;
  }

  export interface ResultadoPg<R> {
    rows: R[];
    fields: CampoPg[];
    rowCount: number | null;
  }

  export interface ConfigCliente {
    connectionString?: string;
    ssl?: boolean | { rejectUnauthorized?: boolean };
  }

  export interface ConsultaPg {
    text: string;
    values?: unknown[];
    rowMode?: "array";
  }

  export class Client {
    constructor(config?: ConfigCliente);
    connect(): Promise<void>;
    query<R = Record<string, unknown>>(consulta: ConsultaPg): Promise<ResultadoPg<R>>;
    end(): Promise<void>;
    on(evento: "error", escucha: (error: Error) => void): this;
  }
}
