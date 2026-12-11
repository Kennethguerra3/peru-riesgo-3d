import { ALERTA_POR_DEFECTO } from '../nucleo/colores';
import type { Escena } from '../nucleo/escena';
import type { FeatureCollection, Filtro, Sismo, Snapshot } from '../nucleo/tipos';
import type { ResultadoDatos, ServicioDatos } from './datos';
import { diaLima, formatearHoraLima, formatearNumero } from './formato';
import { Interfaz } from './interfaz';

export interface DependenciasAplicacion {
  /** Crea la escena 3D dentro del contenedor (la real o una falsa en pruebas). */
  crearEscena: (contenedor: HTMLElement) => Escena;
  servicio: ServicioDatos;
  /** URL base de la API (para el enlace a OpenAPI). */
  base: string;
  /** `?debug=1`: contador de cuadros y memoria del renderer. */
  depuracion?: boolean;
  reloj?: () => number;
  /** Cada cuánto se recalcula la frescura de las fuentes sin datos nuevos. */
  intervaloFrescuraMs?: number;
}

export interface Aplicacion {
  /** Quita listeners y temporizadores, detiene el servicio y destruye la escena. */
  desmontar(): void;
}

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Falta el elemento #${id}`);
  return el as T;
}

export function montarAplicacion({
  crearEscena,
  servicio,
  base,
  depuracion = false,
  reloj = () => Date.now(),
  intervaloFrescuraMs = 60_000,
}: DependenciasAplicacion): Aplicacion {
  const quitar: (() => void)[] = [];
  function escuchar<K extends string>(objetivo: EventTarget, tipo: K, fn: (e: Event) => void): void {
    objetivo.addEventListener(tipo, fn);
    quitar.push(() => objetivo.removeEventListener(tipo, fn));
  }

  const ui = new Interfaz();
  ui.prepararFiltros();
  ui.leyenda(ALERTA_POR_DEFECTO);

  const contenedor = $('escena');
  const escena = crearEscena(contenedor);
  const lienzo = (): HTMLElement | null => contenedor.querySelector('canvas');
  lienzo()?.setAttribute('aria-label', 'Mapa 3D. Flechas: desplazar la vista.');

  let snapshot: Snapshot | null = null;
  let geoActual: FeatureCollection | null = null;
  /** Momento en que llegaron los datos que se están mostrando. */
  let recibidoEn: number | null = null;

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
  for (const c of Object.values(casillas)) escuchar(c, 'change', aplicarCapas);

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
  for (const c of [mag, dep, desde, hasta]) escuchar(c, 'input', aplicarFiltro);
  escuchar(desde, 'change', () => {
    hasta.min = desde.value || desde.min;
  });
  escuchar(hasta, 'change', () => {
    desde.max = hasta.value || hasta.max;
  });

  escuchar($('restablecer'), 'click', () => escena.resetCamara());

  // --- Lista accesible ---
  // Plegada, la tabla queda solo para lectores de pantalla y sus botones salen del orden de tabulación.
  const verLista = $<HTMLButtonElement>('ver-lista');
  const panelLista = $('lista-sismos');
  let listaAbierta = false;

  function ponerLista(abierta: boolean): void {
    listaAbierta = abierta;
    panelLista.classList.toggle('solo-lectores', !abierta);
    verLista.setAttribute('aria-expanded', String(abierta));
    verLista.textContent = abierta ? 'Ocultar lista' : 'Ver lista';
    ui.tabulacionLista(abierta);
  }
  escuchar(verLista, 'click', () => ponerLista(!listaAbierta));

  function actualizarListaYConteo(): void {
    const visibles = escena.sismosVisibles();
    ui.conteo(visibles.length, snapshot?.sismos.length ?? 0);
    ui.lista(
      visibles,
      (s, boton) => {
        // Pliega la lista para que el sismo quede a la vista.
        ponerLista(false);
        abrirTooltip(s, true, boton);
      },
      listaAbierta,
    );
  }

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

  /** Un elemento al que tiene sentido devolver el foco: conectado y dentro del orden de tabulación. */
  function enfocable(el: HTMLElement | null): el is HTMLElement {
    return !!el && el.isConnected && el.tabIndex >= 0 && !el.closest('.solo-lectores');
  }

  function cerrarTooltip(): void {
    if (!tooltip.sismo) return;
    const { origen, fijo } = tooltip;
    const focoDentro = ui.tooltip.contains(document.activeElement);
    tooltip.sismo = null;
    tooltip.fijo = false;
    tooltip.origen = null;
    ui.tooltip.hidden = true;
    if (!fijo) return;
    if (enfocable(origen)) origen.focus();
    else if (focoDentro || origen) lienzo()?.focus();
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
  quitar.push(escena.alCuadro(reposicionarTooltip));

  escuchar($('tooltip-cerrar'), 'click', cerrarTooltip);
  escuchar(document, 'keydown', (e) => {
    if ((e as KeyboardEvent).key === 'Escape') cerrarTooltip();
  });

  let pendientePuntero: { x: number; y: number } | null = null;
  let inicioArrastre: { x: number; y: number } | null = null;

  function puntoLocal(e: PointerEvent): { x: number; y: number } {
    const r = contenedor.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  escuchar(contenedor, 'pointermove', (ev) => {
    const e = ev as PointerEvent;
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
  escuchar(contenedor, 'pointerleave', () => {
    if (!tooltip.fijo) cerrarTooltip();
  });
  escuchar(contenedor, 'pointerdown', (ev) => {
    const e = ev as PointerEvent;
    inicioArrastre = { x: e.clientX, y: e.clientY };
  });
  escuchar(contenedor, 'pointerup', (ev) => {
    const e = ev as PointerEvent;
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
    quitar.push(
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
            `sismos visibles ${escena.sismosVisibles().length}` +
            (escena.contextoPerdido() ? '\ncontexto WebGL perdido' : '');
        }
      }),
    );
  }

  // --- Frescura de las fuentes ---
  // "atrasada" depende de la hora actual: se recalcula aunque no lleguen datos nuevos.
  let temporizadorFrescura: ReturnType<typeof setInterval> | null = null;
  function iniciarFrescura(): void {
    detenerFrescura();
    temporizadorFrescura = setInterval(() => {
      if (snapshot) ui.barra(snapshot, reloj());
    }, intervaloFrescuraMs);
  }
  function detenerFrescura(): void {
    if (temporizadorFrescura !== null) clearInterval(temporizadorFrescura);
    temporizadorFrescura = null;
  }

  // --- Datos ---
  function alRecibir(r: ResultadoDatos): void {
    if (r.tipo === 'sin-datos') {
      if (snapshot && recibidoEn !== null) {
        // Se conservan los datos en pantalla, pero se dice que no son de ahora.
        ui.mostrarDesactualizado(`No se pudo actualizar; datos de ${formatearHoraLima(recibidoEn)} (hora de Lima)`);
        ui.barra(snapshot, reloj());
      } else {
        ui.mostrarSinDatos(r.mensaje);
      }
      return;
    }
    const ahora = reloj();
    recibidoEn = ahora;
    ui.mostrarSinDatos(null);
    ui.mostrarDesactualizado(null);
    snapshot = r.snapshot;
    const geoNuevo = r.geo && r.geo !== geoActual ? r.geo : undefined;
    geoActual = r.geo ?? geoActual;
    escena.updateData(r.snapshot, geoNuevo);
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

  // --- Ciclo de vida de la página ---
  escuchar(window, 'pagehide', () => {
    servicio.detener();
    detenerFrescura();
  });
  // Al volver desde la caché de ida y vuelta (bfcache) la página no se recarga: se reanuda.
  escuchar(window, 'pageshow', (e) => {
    if ((e as PageTransitionEvent).persisted === true) {
      servicio.iniciar(alRecibir);
      iniciarFrescura();
    }
  });

  servicio.iniciar(alRecibir);
  iniciarFrescura();

  return {
    desmontar() {
      for (const q of quitar.splice(0)) q();
      detenerFrescura();
      servicio.detener();
      escena.destroy();
    },
  };
}
