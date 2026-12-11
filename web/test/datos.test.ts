import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { crearServicioDatos, type ResultadoDatos } from '../src/app/datos';
import { geoSintetico, snapshotSintetico } from './sinteticos';

type Llamada = { url: string; signal: AbortSignal | undefined; t: number };

function respuesta(cuerpo: unknown, status = 200): Response {
  return new Response(JSON.stringify(cuerpo), { status, headers: { 'Content-Type': 'application/json' } });
}

/** Un fetch falso que nunca responde: solo termina si lo abortan. */
function colgado(signal: AbortSignal | undefined): Promise<Response> {
  return new Promise((_, rechazar) => {
    signal?.addEventListener('abort', () => rechazar(new DOMException('abortado', 'AbortError')));
  });
}

describe('servicio de datos', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse('2026-12-11T17:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('carga snapshot y geojson de la API', async () => {
    const snap = snapshotSintetico({ cantidad: 10, ahora: Date.now() });
    const geo = geoSintetico();
    const fetchFalso = vi.fn(async (url: string) =>
      url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta(geo),
    );
    const resultados: ResultadoDatos[] = [];
    const servicio = crearServicioDatos({ base: 'https://api.ejemplo', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar((r) => resultados.push(r));
    await vi.advanceTimersByTimeAsync(10);
    servicio.detener();
    expect(resultados).toHaveLength(1);
    const r = resultados[0]!;
    expect(r.tipo).toBe('ok');
    if (r.tipo !== 'ok') return;
    expect(r.snapshot.sismos).toHaveLength(10);
    expect(r.snapshot.mock).toBe(false);
    expect(r.geo?.features).toHaveLength(25);
    expect(fetchFalso.mock.calls.map((c) => c[0])).toEqual([
      'https://api.ejemplo/api/v1/snapshot',
      'https://api.ejemplo/api/v1/riesgos.geojson',
    ]);
  });

  it('reintenta 3 veces con esperas de 1, 2 y 4 s y luego cae al mock con mock: true', async () => {
    const llamadas: Llamada[] = [];
    const inicio = Date.now();
    const mock = { ...snapshotSintetico({ cantidad: 3, ahora: Date.now() }), mock: false };
    const fetchFalso = vi.fn(async (url: string, init?: RequestInit) => {
      llamadas.push({ url, signal: init?.signal ?? undefined, t: Date.now() - inicio });
      if (url === 'mock/peru_sample.json') return respuesta(mock);
      throw new TypeError('red caída');
    });
    const resultados: ResultadoDatos[] = [];
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar((r) => resultados.push(r));

    await vi.advanceTimersByTimeAsync(0);
    expect(llamadas.filter((l) => l.url === '/api/v1/snapshot')).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(999);
    expect(llamadas.filter((l) => l.url === '/api/v1/snapshot')).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(llamadas.filter((l) => l.url === '/api/v1/snapshot')).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(2000);
    expect(llamadas.filter((l) => l.url === '/api/v1/snapshot')).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(4000);
    servicio.detener();

    const api = llamadas.filter((l) => l.url === '/api/v1/snapshot');
    expect(api.map((l) => l.t)).toEqual([0, 1000, 3000, 7000]);
    expect(llamadas.some((l) => l.url === 'mock/peru_sample.json')).toBe(true);
    expect(resultados).toHaveLength(1);
    const r = resultados[0]!;
    expect(r.tipo).toBe('ok');
    if (r.tipo === 'ok') expect(r.snapshot.mock).toBe(true);
  });

  it('aborta cada intento a los 15 s', async () => {
    const llamadas: Llamada[] = [];
    const fetchFalso = vi.fn((url: string, init?: RequestInit) => {
      llamadas.push({ url, signal: init?.signal ?? undefined, t: Date.now() });
      return colgado(init?.signal ?? undefined);
    });
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar(() => {});
    await vi.advanceTimersByTimeAsync(0);
    const primera = llamadas[0]!;
    expect(primera.signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(14_999);
    expect(primera.signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(primera.signal?.aborted).toBe(true);
    // Tras abortar, espera 1 s y reintenta.
    await vi.advanceTimersByTimeAsync(1000);
    expect(llamadas).toHaveLength(2);
    servicio.detener();
  });

  it('sin API ni mock avisa "Sin datos: la API no respondió"', async () => {
    const fetchFalso = vi.fn(async () => respuesta({ error: 'x' }, 503));
    const resultados: ResultadoDatos[] = [];
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar((r) => resultados.push(r));
    await vi.advanceTimersByTimeAsync(8000);
    servicio.detener();
    expect(resultados).toEqual([{ tipo: 'sin-datos', mensaje: 'Sin datos: la API no respondió' }]);
  });

  it('sondea cada intervalo, carga el geojson una vez por hora y detener() corta el sondeo', async () => {
    const snap = snapshotSintetico({ cantidad: 2, ahora: Date.now() });
    const geo = geoSintetico();
    const fetchFalso = vi.fn(async (url: string) =>
      url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta(geo),
    );
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    const cb = vi.fn();
    servicio.iniciar(cb);
    await vi.advanceTimersByTimeAsync(10);
    expect(cb).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(300_000);
    expect(cb).toHaveBeenCalledTimes(2);

    // Al cabo de una hora (12 ciclos) vuelve a pedir el geojson.
    await vi.advanceTimersByTimeAsync(300_000 * 11);
    const urls = fetchFalso.mock.calls.map((c) => c[0] as string);
    expect(urls.filter((u) => u.endsWith('/snapshot'))).toHaveLength(13);
    expect(urls.filter((u) => u.endsWith('/riesgos.geojson'))).toHaveLength(2);

    servicio.detener();
    const antes = fetchFalso.mock.calls.length;
    await vi.advanceTimersByTimeAsync(300_000 * 10);
    expect(fetchFalso.mock.calls.length).toBe(antes);
    expect(cb).toHaveBeenCalledTimes(13);
  });

  it('un snapshot sin la forma mínima cuenta como fallo del intento y nunca se entrega a medias', async () => {
    const snap = snapshotSintetico({ cantidad: 3, ahora: Date.now() });
    const invalidos: unknown[] = [
      null,
      'texto',
      { ...snap, sismos: 'no' },
      { ...snap, sismos: [{ id: 'x' }] },
      { ...snap, riesgos: null },
      { ...snap, nivelesAlerta: [{ nivel: 3 }] },
      { ...snap, enso: null },
    ];
    for (const malo of invalidos) {
      const llamadas: string[] = [];
      const fetchFalso = vi.fn(async (url: string) => {
        llamadas.push(url);
        return respuesta(malo);
      });
      const resultados: ResultadoDatos[] = [];
      const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
      servicio.iniciar((r) => resultados.push(r));
      await vi.advanceTimersByTimeAsync(8000);
      servicio.detener();
      expect(llamadas.filter((u) => u === '/api/v1/snapshot')).toHaveLength(4);
      expect(resultados).toEqual([{ tipo: 'sin-datos', mensaje: 'Sin datos: la API no respondió' }]);
    }
  });

  it('un geojson sin la forma mínima no reemplaza la geometría', async () => {
    const snap = snapshotSintetico({ cantidad: 2, ahora: Date.now() });
    const fetchFalso = vi.fn(async (url: string) =>
      url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta({ type: 'Feature' }),
    );
    const resultados: ResultadoDatos[] = [];
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar((r) => resultados.push(r));
    await vi.advanceTimersByTimeAsync(8000);
    servicio.detener();
    expect(resultados).toHaveLength(1);
    const r = resultados[0]!;
    expect(r.tipo === 'ok' && r.geo).toBe(null);
  });

  it('el mock solo se usa si todavía no hubo datos reales', async () => {
    const snap = snapshotSintetico({ cantidad: 2, ahora: Date.now() });
    let apiViva = true;
    const llamadas: string[] = [];
    const fetchFalso = vi.fn(async (url: string) => {
      llamadas.push(url);
      if (url === 'mock/peru_sample.json') return respuesta({ ...snap, mock: false });
      if (!apiViva) throw new TypeError('red caída');
      return url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta(geoSintetico());
    });
    const resultados: ResultadoDatos[] = [];
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar((r) => resultados.push(r));
    await vi.advanceTimersByTimeAsync(10);
    expect(resultados[0]?.tipo).toBe('ok');

    apiViva = false;
    await vi.advanceTimersByTimeAsync(300_000 + 8000);
    servicio.detener();
    expect(llamadas).not.toContain('mock/peru_sample.json');
    expect(resultados).toHaveLength(2);
    expect(resultados[1]).toEqual({ tipo: 'sin-datos', mensaje: 'Sin datos: la API no respondió' });
  });

  it('detener() seguido de iniciar() no deja dos ciclos en paralelo', async () => {
    let activas = 0;
    let maximo = 0;
    const snap = snapshotSintetico({ cantidad: 2, ahora: Date.now() });
    // Fetch que tarda 1 s y respeta el abort, como el real.
    const fetchFalso = vi.fn(
      (url: string, init?: RequestInit) =>
        new Promise<Response>((resolver, rechazar) => {
          activas++;
          maximo = Math.max(maximo, activas);
          const t = setTimeout(() => {
            activas--;
            resolver(url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta(geoSintetico()));
          }, 1000);
          init?.signal?.addEventListener('abort', () => {
            clearTimeout(t);
            activas--;
            rechazar(new DOMException('abortado', 'AbortError'));
          });
        }),
    );
    const cb = vi.fn();
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    servicio.iniciar(cb);
    await vi.advanceTimersByTimeAsync(10);
    servicio.detener();
    servicio.iniciar(cb);
    await vi.advanceTimersByTimeAsync(10);
    maximo = activas;
    servicio.refrescar();
    await vi.advanceTimersByTimeAsync(10);
    expect(maximo).toBe(1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(maximo).toBe(1);
    servicio.detener();
  });

  it('refrescar() pide los datos de inmediato', async () => {
    const snap = snapshotSintetico({ cantidad: 2, ahora: Date.now() });
    const fetchFalso = vi.fn(async (url: string) =>
      url.endsWith('/api/v1/snapshot') ? respuesta(snap) : respuesta(geoSintetico()),
    );
    const servicio = crearServicioDatos({ base: '', fetch: fetchFalso as unknown as typeof fetch });
    const cb = vi.fn();
    servicio.iniciar(cb);
    await vi.advanceTimersByTimeAsync(10);
    servicio.refrescar();
    await vi.advanceTimersByTimeAsync(10);
    expect(cb).toHaveBeenCalledTimes(2);
    servicio.detener();
  });
});
