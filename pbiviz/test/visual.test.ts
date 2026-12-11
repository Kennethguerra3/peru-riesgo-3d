import type powerbi from 'powerbi-visuals-api';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Visual } from '../src/visual';
import type { OpcionesEscena } from '../../web/src/nucleo/escena';
import { Contador, controlesFalsos, rendererFalso } from './memoria';
import { filasSinteticas, tabla } from './tablas';

type Opciones = powerbi.extensibility.visual.VisualConstructorOptions;
type OpcionesUpdate = powerbi.extensibility.visual.VisualUpdateOptions;

const AHORA = Date.parse('2026-12-11T17:00:00Z');

function hostFalso() {
  return {
    eventService: {
      renderingStarted: vi.fn(),
      renderingFinished: vi.fn(),
      renderingFailed: vi.fn(),
    },
  };
}

function nuevoVisual(dependencias: OpcionesEscena = {}) {
  const element = document.createElement('div');
  document.body.append(element);
  const host = hostFalso();
  const renderer = rendererFalso();
  const fabrica = vi.fn(() => renderer);
  const controles = controlesFalsos();
  const visual = new Visual({ element, host } as unknown as Opciones, {
    crearRenderer: fabrica,
    crearControles: () => controles,
    reducirMovimiento: true,
    animar: false,
    ahora: () => AHORA,
    ...dependencias,
  });
  // happy-dom no calcula el diseño: el tamaño del lienzo sale del estilo que fija el visual.
  const lienzo = element.querySelector<HTMLElement>('.sismos3d__lienzo')!;
  Object.defineProperty(lienzo, 'clientWidth', { get: () => Number.parseFloat(lienzo.style.width) || 0 });
  Object.defineProperty(lienzo, 'clientHeight', { get: () => Number.parseFloat(lienzo.style.height) || 0 });
  return { visual, element, host, renderer, fabrica, controles };
}

function opcionesUpdate(filas: number, semilla = 1, ancho = 800, alto = 500): OpcionesUpdate {
  return {
    viewport: { width: ancho, height: alto },
    dataViews: [tabla(filasSinteticas(filas, semilla))],
    type: 2,
  } as unknown as OpcionesUpdate;
}

const visible = (el: Element | null) => el !== null && !(el as HTMLElement).hidden;

describe('Visual', () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  it('50 llamadas a update() no crean otro renderer ni dejan geometrías, materiales o texturas de más', () => {
    const contador = new Contador();
    const { visual, fabrica, host } = nuevoVisual();
    visual.update(opcionesUpdate(300, 1));
    const trasPrimera = contador.vivos();
    expect(trasPrimera.geometrias).toBeGreaterThan(0);

    for (let i = 2; i <= 51; i++) {
      // Cantidades distintas (algunas superan la capacidad anterior), a veces vacío, y tamaños distintos.
      const filas = i % 11 === 0 ? 0 : 50 + ((i * 397) % 2000);
      visual.update(opcionesUpdate(filas, i, 400 + i * 10, 300 + i * 5));
    }
    visual.update(opcionesUpdate(300, 1));
    const final = contador.vivos();

    expect(fabrica).toHaveBeenCalledTimes(1);
    expect(final.geometrias).toBeLessThanOrEqual(trasPrimera.geometrias);
    expect(final.materiales).toBeLessThanOrEqual(trasPrimera.materiales);
    expect(final.texturas).toBeLessThanOrEqual(trasPrimera.texturas);
    expect(host.eventService.renderingStarted).toHaveBeenCalledTimes(52);
    expect(host.eventService.renderingFinished).toHaveBeenCalledTimes(52);
    expect(host.eventService.renderingFailed).not.toHaveBeenCalled();
    visual.destroy();
  });

  it('destroy() libera todo y quita el contenido del elemento', () => {
    const contador = new Contador();
    const { visual, renderer, controles, element } = nuevoVisual();
    visual.update(opcionesUpdate(500));
    visual.destroy();
    expect(contador.vivos()).toEqual({ geometrias: 0, materiales: 0, texturas: 0 });
    expect(renderer.dispose).toHaveBeenCalled();
    expect(controles.dispose).toHaveBeenCalled();
    expect(element.childElementCount).toBe(0);
    // Un update tardío después de destroy no falla ni vuelve a dibujar.
    expect(() => visual.update(opcionesUpdate(10))).not.toThrow();
    expect(element.childElementCount).toBe(0);
  });

  it('aplica el tamaño del viewport en cada update', () => {
    const { visual, renderer } = nuevoVisual();
    visual.update(opcionesUpdate(10, 1, 640, 360));
    expect(renderer.setSize).toHaveBeenLastCalledWith(640, 360);
    visual.update(opcionesUpdate(10, 1, 300, 200));
    expect(renderer.setSize).toHaveBeenLastCalledWith(300, 200);
  });

  it('sin filas muestra "Sin sismos en el filtro actual" y lo quita cuando vuelven los datos', () => {
    const { visual, element } = nuevoVisual();
    visual.update(opcionesUpdate(0));
    const mensaje = element.querySelector('.sismos3d__mensaje');
    expect(visible(mensaje)).toBe(true);
    expect(mensaje!.textContent).toBe('Sin sismos en el filtro actual');
    visual.update(opcionesUpdate(12));
    expect(visible(mensaje)).toBe(false);
    expect(element.querySelector('.sismos3d__resumen')!.textContent).toContain('12 sismos');
    visual.destroy();
  });

  it('sin dataViews tampoco inventa datos', () => {
    const { visual, element } = nuevoVisual();
    visual.update({ viewport: { width: 400, height: 300 }, dataViews: [], type: 2 } as unknown as OpcionesUpdate);
    expect(visible(element.querySelector('.sismos3d__mensaje'))).toBe(true);
    visual.destroy();
  });

  it('pide Latitud y Longitud si faltan esos campos', () => {
    const { visual, element } = nuevoVisual();
    visual.update({
      viewport: { width: 400, height: 300 },
      dataViews: [tabla([{ id: 'a', magnitud: 5 }], ['id', 'magnitud'])],
      type: 2,
    } as unknown as OpcionesUpdate);
    const mensaje = element.querySelector('.sismos3d__mensaje')!;
    expect(visible(mensaje)).toBe(true);
    expect(mensaje.textContent).toContain('Latitud');
    expect(mensaje.textContent).toContain('Longitud');
    visual.destroy();
  });

  it('avisa cuando se alcanza el límite de 5000 filas', () => {
    const { visual, element } = nuevoVisual();
    visual.update(opcionesUpdate(120));
    const aviso = element.querySelector('.sismos3d__aviso');
    expect(visible(aviso)).toBe(false);
    visual.update(opcionesUpdate(5200));
    expect(visible(aviso)).toBe(true);
    expect(aviso!.textContent).toContain('5000');
    visual.destroy();
  });

  it('el contenedor tiene rol y nombre accesibles, y el resumen se anuncia', () => {
    const { visual, element } = nuevoVisual();
    const region = element.querySelector('[role="region"]')!;
    expect(region.getAttribute('aria-label')).toBe('Escena 3D de sismos del Perú');
    const resumen = element.querySelector('.sismos3d__resumen')!;
    expect(resumen.getAttribute('aria-live')).toBe('polite');
    expect(region.getAttribute('aria-describedby')).toContain(resumen.id);
    expect(element.querySelector('canvas')).not.toBeNull();
    visual.destroy();
  });

  it.each([
    [true, false],
    [false, true],
  ])('prefers-reduced-motion = %s → amortiguación de cámara %s', (reducir, amortiguar) => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: reducir && q.includes('reduce'), media: q }));
    const { visual, controles } = nuevoVisual({ reducirMovimiento: undefined });
    expect(controles.enableDamping).toBe(amortiguar);
    visual.destroy();
  });

  it('panel de formato: la leyenda se muestra por omisión y se oculta con leyenda.mostrar = false', () => {
    const { visual, element } = nuevoVisual();
    const leyenda = element.querySelector('.sismos3d__leyenda');
    visual.update(opcionesUpdate(10));
    expect(visible(leyenda)).toBe(true);
    const tarjeta = () => visual.getFormattingModel().cards[0] as powerbi.visuals.FormattingCard;
    const control = () =>
      ((tarjeta().groups[0] as powerbi.visuals.FormattingGroup).slices![0] as powerbi.visuals.SimpleVisualFormattingSlice).control;
    expect(tarjeta().displayName).toBe('Leyenda');
    expect(control().properties).toMatchObject({ descriptor: { objectName: 'leyenda', propertyName: 'mostrar' }, value: true });

    const opciones = opcionesUpdate(10);
    (opciones.dataViews[0] as { metadata?: unknown }).metadata = { columns: [], objects: { leyenda: { mostrar: false } } };
    visual.update(opciones);
    expect(visible(leyenda)).toBe(false);
    expect(control().properties).toMatchObject({ value: false });
    visual.destroy();
  });

  it('en alto contraste usa los colores del tema de Power BI en los textos superpuestos', () => {
    const element = document.createElement('div');
    const host = {
      ...hostFalso(),
      colorPalette: {
        isHighContrast: true,
        foreground: { value: '#ffff00' },
        background: { value: '#000000' },
      },
    };
    const visual = new Visual({ element, host } as unknown as Opciones, {
      crearRenderer: () => rendererFalso(),
      crearControles: () => controlesFalsos(),
      reducirMovimiento: true,
      animar: false,
    });
    const raiz = element.querySelector<HTMLElement>('.sismos3d')!;
    expect(raiz.classList.contains('sismos3d--alto-contraste')).toBe(true);
    expect(raiz.style.getPropertyValue('--sismos3d-texto')).toBe('#ffff00');
    expect(raiz.style.getPropertyValue('--sismos3d-panel')).toBe('#000000');
    visual.destroy();
  });

  it('si la conversión falla avisa a Power BI con renderingFailed', () => {
    const { visual, host } = nuevoVisual();
    const roto = { viewport: { width: 400, height: 300 }, type: 2 } as unknown as OpcionesUpdate;
    Object.defineProperty(roto, 'dataViews', {
      get() {
        throw new Error('vista rota');
      },
    });
    expect(() => visual.update(roto)).not.toThrow();
    expect(host.eventService.renderingFailed).toHaveBeenCalledTimes(1);
    visual.destroy();
  });
});
