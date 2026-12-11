import { crearEscena } from '../nucleo/escena';
import { ALERTA_POR_DEFECTO } from '../nucleo/colores';
import type { FeatureCollection, Filtro, Sismo, Snapshot } from '../nucleo/tipos';
import { crearServicioDatos, type ResultadoDatos } from './datos';
import { diaLima, formatearNumero } from './formato';
import { Interfaz } from './interfaz';

const base = (import.meta.env.VITE_API_BASE ?? '').trim();
const params = new URLSearchParams(location.search);
const depuracion = params.get('debug') === '1';

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Falta el elemento #${id}`);
  return el as T;
}

const ui = new Interfaz();
ui.prepararFiltros();
ui.leyenda(ALERTA_POR_DEFECTO);

const contenedor = $('escena');
const escena = crearEscena(contenedor);
const canvas = contenedor.querySelector('canvas');
canvas?.setAttribute('aria-label', 'Mapa 3D. Flechas: desplazar la vista.');

let snapshot: Snapshot | null = null;
let geoActual: FeatureCollection | null = null;

// --- Capas ---
const casillas = {
  departamentos: $<HTMLInputElement>('capa-departamentos'),
  sismos: $<HTMLInputElement>('capa-sismos'),
  nino: $<HTMLInputElement>('capa-nino'),
  extrusion: $<HTMLInputElement>('capa-extrusion'),
};
function aplicarCapas(): void {
  escena.setCapas({
    departamentos: casillas.departamentos.checked,
    sismos: casillas.sismos.checked,
    nino: casillas.nino.checked,
    extrusion: casillas.extrusion.checked,
  });
  ui.avisoNino(escena.ninoVisible());
  if (!casillas.sismos.checked) cerrarTooltip();
}
for (const c of Object.values(casillas)) c.addEventListener('change', aplicarCapas);

// --- Filtros ---
const mag = $<HTMLInputElement>('filtro-mag');
const magValor = $<HTMLOutputElement>('filtro-mag-valor');
const dep = $<HTMLSelectElement>('filtro-dep');
const desde = $<HTMLInputElement>('filtro-desde');
const hasta = $<HTMLInputElement>('filtro-hasta');

function filtroActual(): Filtro {
  const m = Number(mag.value);
  return {
    // En el mínimo del control (3,0) no se filtra por magnitud.
    magMin: m > 3 ? m : null,
    dep: dep.value || null,
    desde: desde.value || null,
    hasta: hasta.value || null,
  };
}

function aplicarFiltro(): void {
  const f = filtroActual();
  magValor.value = f.magMin === null ? 'todas' : formatearNumero(f.magMin, 1);
  escena.setFiltro(f);
  actualizarListaYConteo();
  if (tooltip.sismo && !escena.sismosVisibles().includes(tooltip.sismo)) cerrarTooltip();
}
for (const c of [mag, dep, desde, hasta]) c.addEventListener('input', aplicarFiltro);
desde.addEventListener('change', () => (hasta.min = desde.value || desde.min));
hasta.addEventListener('change', () => (desde.max = hasta.value || hasta.max));

function actualizarListaYConteo(): void {
  const visibles = escena.sismosVisibles();
  ui.conteo(visibles.length, snapshot?.sismos.length ?? 0);
  ui.lista(visibles, (s, boton) => {
    // Pliega la lista para que el sismo quede a la vista; la tabla sigue disponible para lectores de pantalla.
    plegarLista();
    abrirTooltip(s, true, boton);
  });
}

function plegarLista(): void {
  $('lista-sismos').classList.add('solo-lectores');
  verLista.setAttribute('aria-expanded', 'false');
  verLista.textContent = 'Ver lista';
}

$('restablecer').addEventListener('click', () => escena.resetCamara());

// --- Lista accesible ---
const verLista = $<HTMLButtonElement>('ver-lista');
verLista.addEventListener('click', () => {
  const panel = $('lista-sismos');
  const abierta = panel.classList.toggle('solo-lectores') === false;
  verLista.setAttribute('aria-expanded', String(abierta));
  verLista.textContent = abierta ? 'Ocultar lista' : 'Ver lista';
});

// --- Tooltip ---
const tooltip: { sismo: Sismo | null; fijo: boolean; origen: HTMLElement | null } = {
  sismo: null,
  fijo: false,
  origen: null,
};

function abrirTooltip(s: Sismo, fijo: boolean, origen: HTMLElement | null = null): void {
  tooltip.sismo = s;
  tooltip.fijo = fijo;
  tooltip.origen = origen;
  ui.contenidoTooltip(s);
  ui.tooltip.classList.toggle('tooltip--fijo', fijo);
  ui.tooltip.hidden = false;
  reposicionarTooltip();
  if (fijo && origen) $('tooltip-cerrar').focus();
}

function cerrarTooltip(): void {
  if (!tooltip.sismo) return;
  const origen = tooltip.origen;
  tooltip.sismo = null;
  tooltip.fijo = false;
  tooltip.origen = null;
  ui.tooltip.hidden = true;
  origen?.focus();
}

function reposicionarTooltip(): void {
  if (!tooltip.sismo) return;
  const p = escena.posicionEnPantalla(tooltip.sismo);
  if (!p) {
    ui.tooltip.style.visibility = 'hidden';
    return;
  }
  ui.tooltip.style.visibility = '';
  const r = contenedor.getBoundingClientRect();
  ui.posicionarTooltip(r.left + p.x, r.top + p.y);
}
escena.alCuadro(reposicionarTooltip);

$('tooltip-cerrar').addEventListener('click', cerrarTooltip);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') cerrarTooltip();
});

let pendientePuntero: { x: number; y: number } | null = null;
let inicioArrastre: { x: number; y: number } | null = null;

function puntoLocal(e: PointerEvent): { x: number; y: number } {
  const r = contenedor.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

contenedor.addEventListener('pointermove', (e) => {
  if (e.pointerType !== 'mouse' || e.buttons !== 0) return;
  const primero = pendientePuntero === null;
  pendientePuntero = puntoLocal(e);
  if (!primero) return;
  requestAnimationFrame(() => {
    const p = pendientePuntero;
    pendientePuntero = null;
    if (!p || tooltip.fijo) return;
    const s = escena.elegir(p.x, p.y);
    if (s) {
      if (s !== tooltip.sismo) abrirTooltip(s, false);
    } else cerrarTooltip();
    contenedor.style.cursor = s ? 'pointer' : '';
  });
});
contenedor.addEventListener('pointerleave', () => {
  if (!tooltip.fijo) cerrarTooltip();
});
contenedor.addEventListener('pointerdown', (e) => {
  inicioArrastre = { x: e.clientX, y: e.clientY };
});
contenedor.addEventListener('pointerup', (e) => {
  const i = inicioArrastre;
  inicioArrastre = null;
  if (!i || Math.hypot(e.clientX - i.x, e.clientY - i.y) > 5) return;
  const p = puntoLocal(e);
  const s = escena.elegir(p.x, p.y);
  if (s) abrirTooltip(s, true);
  else cerrarTooltip();
});

// --- Depuración (?debug=1) ---
if (depuracion) {
  const panel = $('depuracion');
  panel.hidden = false;
  let cuadros = 0;
  let desdeT = performance.now();
  escena.alCuadro(() => {
    cuadros++;
    const t = performance.now();
    if (t - desdeT >= 500) {
      const fps = (cuadros * 1000) / (t - desdeT);
      cuadros = 0;
      desdeT = t;
      const m = escena.infoMemoria();
      panel.textContent =
        `FPS ${fps.toFixed(0)}\n` +
        `geometrías ${m.geometrias}\n` +
        `texturas ${m.texturas}\n` +
        `llamadas ${m.llamadas}\n` +
        `triángulos ${m.triangulos}\n` +
        `sismos visibles ${escena.sismosVisibles().length}`;
    }
  });
}

// --- Datos ---
function alRecibir(r: ResultadoDatos): void {
  if (r.tipo === 'sin-datos') {
    // Si ya hay datos en pantalla se conservan; si no, se avisa.
    if (!snapshot) ui.mostrarSinDatos(r.mensaje);
    return;
  }
  ui.mostrarSinDatos(null);
  snapshot = r.snapshot;
  const geoNuevo = r.geo && r.geo !== geoActual ? r.geo : undefined;
  geoActual = r.geo ?? geoActual;
  escena.updateData(r.snapshot, geoNuevo);
  const ahora = Date.now();
  ui.mostrarMock(r.snapshot.mock === true);
  ui.barra(r.snapshot, ahora);
  ui.leyenda(r.snapshot.nivelesAlerta?.length ? r.snapshot.nivelesAlerta : ALERTA_POR_DEFECTO);
  ui.pie(r.snapshot, base);
  ui.avisoNino(escena.ninoVisible());
  ui.limitarFechas(diaLima(ahora - 30 * 86_400_000), diaLima(ahora));
  actualizarListaYConteo();
  if (tooltip.sismo) {
    const id = tooltip.sismo.id;
    const nuevo = escena.sismosVisibles().find((s) => s.id === id);
    if (nuevo) {
      tooltip.sismo = nuevo;
      ui.contenidoTooltip(nuevo);
    } else cerrarTooltip();
  }
}

async function obtenerFetch(): Promise<typeof fetch> {
  // Solo en desarrollo (npm run dev): datos sintéticos de prueba, salvo con ?api=1.
  // Este bloque no entra en el build de producción.
  if (import.meta.env.DEV && params.get('api') !== '1') {
    const { crearFetchDePrueba } = await import('../../test/desarrollo');
    ui.mostrarDesarrollo();
    return crearFetchDePrueba({ cantidad: Number(params.get('n')) || 400, fallar: params.has('fallar') });
  }
  return window.fetch.bind(window);
}

void obtenerFetch().then((fetchFn) => {
  const servicio = crearServicioDatos({ base, fetch: fetchFn });
  servicio.iniciar(alRecibir);
  addEventListener('pagehide', () => servicio.detener());
});
