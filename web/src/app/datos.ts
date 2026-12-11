import type { FeatureCollection, Snapshot } from '../nucleo/tipos';

export const MENSAJE_SIN_DATOS = 'Sin datos: la API no respondió';

export type ResultadoDatos =
  | { tipo: 'ok'; snapshot: Snapshot; geo: FeatureCollection | null }
  | { tipo: 'sin-datos'; mensaje: string };

export interface OpcionesServicioDatos {
  /** URL base de la API; vacía = mismo origen. */
  base?: string;
  /** Intervalo de sondeo en ms (5 min por omisión). */
  intervaloMs?: number;
  fetch: typeof fetch;
  /** Copia de una respuesta real de /api/v1/snapshot, relativa a la página. */
  urlMock?: string;
}

export interface ServicioDatos {
  iniciar(cb: (r: ResultadoDatos) => void): void;
  detener(): void;
  refrescar(): void;
}

const TIEMPO_LIMITE_MS = 15_000;
const ESPERAS_MS = [1000, 2000, 4000];
const HORA_MS = 3_600_000;

class Detenido extends Error {}

export function crearServicioDatos({
  base = '',
  intervaloMs = 300_000,
  fetch: fetchFn,
  urlMock = 'mock/peru_sample.json',
}: OpcionesServicioDatos): ServicioDatos {
  const raiz = base.replace(/\/+$/, '');
  let cb: ((r: ResultadoDatos) => void) | null = null;
  let temporizador: ReturnType<typeof setTimeout> | null = null;
  let activo = false;
  let enCurso = false;
  let pendiente = false;
  let generacion = 0;
  const controladores = new Set<AbortController>();
  let geo: FeatureCollection | null = null;
  let geoCargadoEn = -Infinity;

  const esperas = new Map<ReturnType<typeof setTimeout>, (e: Error) => void>();
  const esperar = (ms: number, gen: number) =>
    new Promise<void>((resolver, rechazar) => {
      const t = setTimeout(() => {
        esperas.delete(t);
        if (gen !== generacion) rechazar(new Detenido());
        else resolver();
      }, ms);
      esperas.set(t, rechazar);
    });

  async function pedirJson<T>(url: string, gen: number): Promise<T> {
    const controlador = new AbortController();
    controladores.add(controlador);
    const limite = setTimeout(() => controlador.abort(), TIEMPO_LIMITE_MS);
    try {
      const r = await fetchFn(url, { signal: controlador.signal, headers: { Accept: 'application/json' } });
      if (gen !== generacion) throw new Detenido();
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return (await r.json()) as T;
    } finally {
      clearTimeout(limite);
      controladores.delete(controlador);
    }
  }

  /** Un intento y hasta 3 reintentos con esperas de 1, 2 y 4 s. */
  async function conReintentos<T>(url: string, gen: number): Promise<T> {
    let ultimoError: unknown;
    for (let intento = 0; intento <= ESPERAS_MS.length; intento++) {
      try {
        return await pedirJson<T>(url, gen);
      } catch (e) {
        if (e instanceof Detenido || gen !== generacion) throw new Detenido();
        ultimoError = e;
        const espera = ESPERAS_MS[intento];
        if (espera !== undefined) await esperar(espera, gen);
      }
    }
    throw ultimoError;
  }

  async function ciclo(gen: number): Promise<ResultadoDatos | null> {
    let snapshot: Snapshot | null = null;
    let deLaApi = false;
    try {
      snapshot = await conReintentos<Snapshot>(`${raiz}/api/v1/snapshot`, gen);
      deLaApi = true;
    } catch (e) {
      if (e instanceof Detenido) return null;
      try {
        snapshot = { ...(await pedirJson<Snapshot>(urlMock, gen)), mock: true };
      } catch (e2) {
        if (e2 instanceof Detenido) return null;
        snapshot = null;
      }
    }
    if (gen !== generacion) return null;
    if (!snapshot) return { tipo: 'sin-datos', mensaje: MENSAJE_SIN_DATOS };

    // El geojson se carga una vez y luego cada hora. Si la API no respondió, no se insiste.
    if (deLaApi && Date.now() - geoCargadoEn >= HORA_MS) {
      try {
        geo = await conReintentos<FeatureCollection>(`${raiz}/api/v1/riesgos.geojson`, gen);
        geoCargadoEn = Date.now();
      } catch (e) {
        if (e instanceof Detenido) return null;
        // Se conserva la geometría anterior, si la hay.
      }
    }
    if (gen !== generacion) return null;
    return { tipo: 'ok', snapshot, geo };
  }

  function programar(): void {
    if (!activo) return;
    if (temporizador !== null) clearTimeout(temporizador);
    temporizador = setTimeout(() => {
      temporizador = null;
      void ejecutar();
    }, intervaloMs);
  }

  async function ejecutar(): Promise<void> {
    if (!activo) return;
    if (enCurso) {
      pendiente = true;
      return;
    }
    enCurso = true;
    if (temporizador !== null) {
      clearTimeout(temporizador);
      temporizador = null;
    }
    const gen = generacion;
    try {
      const r = await ciclo(gen);
      if (r && activo && gen === generacion) cb?.(r);
    } finally {
      enCurso = false;
      if (activo && gen === generacion) {
        if (pendiente) {
          pendiente = false;
          void ejecutar();
        } else {
          programar();
        }
      }
    }
  }

  return {
    iniciar(fn) {
      cb = fn;
      if (activo) return;
      activo = true;
      void ejecutar();
    },
    detener() {
      activo = false;
      generacion++;
      pendiente = false;
      if (temporizador !== null) clearTimeout(temporizador);
      temporizador = null;
      for (const c of controladores) c.abort();
      controladores.clear();
      for (const [t, rechazar] of esperas) {
        clearTimeout(t);
        rechazar(new Detenido());
      }
      esperas.clear();
      enCurso = false;
    },
    refrescar() {
      void ejecutar();
    },
  };
}
