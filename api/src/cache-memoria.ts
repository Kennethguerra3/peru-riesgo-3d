// Caché en memoria del isolate, delante de caches.default.
// En *.workers.dev la Cache API no guarda nada, así que este primer nivel es el que protege el cupo de D1.
// Vive mientras viva el isolate; cada isolate tiene la suya.

interface Entrada {
  cuerpo: string;
  estado: number;
  cabeceras: [string, string][];
  vence: number;
  bytes: number;
}

export interface OpcionesCacheMemoria {
  maxEntradas: number;
  maxBytes: number;
  /** Milisegundos actuales; se puede cambiar en las pruebas. */
  reloj?: () => number;
}

function maxAgeSegundos(respuesta: Response): number {
  const control = respuesta.headers.get("Cache-Control") ?? "";
  if (/\bno-store\b/i.test(control)) return 0;
  const m = /\bmax-age=(\d+)/i.exec(control);
  return m ? Number(m[1]) : 0;
}

export class CacheMemoria {
  readonly maxEntradas: number;
  readonly maxBytes: number;
  private readonly reloj: () => number;
  // Map conserva el orden de inserción: la primera clave es la más vieja.
  private readonly entradas = new Map<string, Entrada>();
  private bytesUsados = 0;

  constructor(opciones: OpcionesCacheMemoria) {
    this.maxEntradas = opciones.maxEntradas;
    this.maxBytes = opciones.maxBytes;
    this.reloj = opciones.reloj ?? (() => Date.now());
  }

  get tamanio(): number {
    return this.entradas.size;
  }

  get bytes(): number {
    return this.bytesUsados;
  }

  private quitar(clave: string): void {
    const e = this.entradas.get(clave);
    if (!e) return;
    this.bytesUsados -= e.bytes;
    this.entradas.delete(clave);
  }

  /** Devuelve una respuesta nueva si la clave está guardada y vigente. */
  obtener(clave: string): Response | null {
    const e = this.entradas.get(clave);
    if (!e) return null;
    if (this.reloj() >= e.vence) {
      this.quitar(clave);
      return null;
    }
    return new Response(e.cuerpo, { status: e.estado, headers: e.cabeceras });
  }

  /** Guarda solo respuestas 200 con max-age; el TTL es ese max-age. Consume el cuerpo de la respuesta. */
  async guardar(clave: string, respuesta: Response): Promise<void> {
    if (respuesta.status !== 200) return;
    const maxAge = maxAgeSegundos(respuesta);
    if (maxAge <= 0) return;
    const cuerpo = await respuesta.text();
    const cabeceras = [...respuesta.headers];
    const bytes =
      new TextEncoder().encode(cuerpo).byteLength + cabeceras.reduce((s, [k, v]) => s + k.length + v.length, 0);
    if (bytes > this.maxBytes) return;

    this.quitar(clave);
    while (this.entradas.size >= this.maxEntradas || this.bytesUsados + bytes > this.maxBytes) {
      const masVieja = this.entradas.keys().next().value;
      if (masVieja === undefined) break;
      this.quitar(masVieja);
    }
    this.entradas.set(clave, { cuerpo, estado: 200, cabeceras, vence: this.reloj() + maxAge * 1000, bytes });
    this.bytesUsados += bytes;
  }
}

/** Instancia del módulo: 64 entradas y unos 8 MB como máximo. */
export const cacheMemoria = new CacheMemoria({ maxEntradas: 64, maxBytes: 8 * 1024 * 1024 });
