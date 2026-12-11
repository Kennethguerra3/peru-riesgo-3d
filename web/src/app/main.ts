import { crearEscena } from '../nucleo/escena';
import { montarAplicacion } from './aplicacion';
import { crearServicioDatos } from './datos';

const base = (import.meta.env.VITE_API_BASE ?? '').trim();
const params = new URLSearchParams(location.search);

async function obtenerFetch(): Promise<typeof fetch> {
  // Solo en desarrollo (npm run dev): datos sintéticos de prueba, salvo con ?api=1.
  // Este bloque no entra en el build de producción.
  if (import.meta.env.DEV && params.get('api') !== '1') {
    const { crearFetchDePrueba } = await import('../../test/desarrollo');
    const aviso = document.getElementById('banner-desarrollo');
    if (aviso) aviso.hidden = false;
    return crearFetchDePrueba({ cantidad: Number(params.get('n')) || 400, fallar: params.has('fallar') });
  }
  return window.fetch.bind(window);
}

void obtenerFetch().then((fetchFn) => {
  montarAplicacion({
    crearEscena: (contenedor) => crearEscena(contenedor),
    servicio: crearServicioDatos({ base, fetch: fetchFn }),
    base,
    depuracion: params.get('debug') === '1',
  });
});
