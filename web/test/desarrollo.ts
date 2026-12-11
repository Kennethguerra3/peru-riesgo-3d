// Solo para `npm run dev`: un fetch que responde la API con datos de PRUEBA sintéticos.
// Lo importa main.ts dentro de `if (import.meta.env.DEV)`, así que nunca entra en el build.
import { geoSintetico, snapshotSintetico } from './sinteticos';

export interface OpcionesFetchDePrueba {
  cantidad: number;
  /** Simula que la API no responde (503) para ver el camino del mock y del mensaje sin datos. */
  fallar: boolean;
}

function json(cuerpo: unknown, status = 200): Response {
  return new Response(JSON.stringify(cuerpo), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

export function crearFetchDePrueba({ cantidad, fallar }: OpcionesFetchDePrueba): typeof fetch {
  const geo = geoSintetico();
  let semilla = 1;
  return async (entrada, init) => {
    const url = typeof entrada === 'string' ? entrada : entrada instanceof URL ? entrada.href : entrada.url;
    await new Promise((r) => setTimeout(r, 120));
    if (init?.signal?.aborted) throw new DOMException('abortado', 'AbortError');
    if (url.includes('/api/')) {
      if (fallar) return json({ error: 'Falla simulada en desarrollo' }, 503);
      // Cada sondeo trae datos distintos, como haría la API.
      if (url.endsWith('/api/v1/snapshot')) return json(snapshotSintetico({ cantidad, semilla: semilla++ }));
      if (url.endsWith('/api/v1/riesgos.geojson')) return json(geo);
      return json({ error: 'Ruta no encontrada' }, 404);
    }
    return fetch(entrada, init);
  };
}
