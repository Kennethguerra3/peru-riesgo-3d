// @vitest-environment happy-dom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { montarAplicacion, type Aplicacion } from '../src/app/aplicacion';
import type { ResultadoDatos, ServicioDatos } from '../src/app/datos';
import type { Escena } from '../src/nucleo/escena';
import type { SaludFuente, Sismo, Snapshot } from '../src/nucleo/tipos';
import { geoSintetico, snapshotSintetico } from './sinteticos';

const HTML = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
const CUERPO = (/<body>([\s\S]*)<\/body>/.exec(HTML)?.[1] ?? '').replace(/<script[\s\S]*?<\/script>/g, '');

const MIN = 60_000;
// 17:00 UTC = 12:00 en Lima.
const AHORA = Date.parse('2026-12-11T17:00:00Z');

function escenaFalsa(contenedor: HTMLElement): Escena & { lienzo: HTMLCanvasElement } {
  const lienzo = document.createElement('canvas');
  lienzo.tabIndex = 0;
  contenedor.append(lienzo);
  let visibles: readonly Sismo[] = [];
  return {
    lienzo,
    updateData(s) {
      visibles = s.sismos;
    },
    setCapas() {},
    setFiltro() {},
    resetCamara() {},
    elegir: () => null,
    posicionEnPantalla: () => ({ x: 10, y: 10 }),
    sismosVisibles: () => visibles,
    departamentos: () => [],
    ninoVisible: () => true,
    contextoPerdido: () => false,
    infoMemoria: () => ({ geometrias: 0, texturas: 0, llamadas: 0, triangulos: 0 }),
    alCuadro: () => () => {},
    ajustarTamano() {},
    destroy() {
      lienzo.remove();
    },
  };
}

function servicioFalso() {
  const s = {
    cb: null as ((r: ResultadoDatos) => void) | null,
    iniciar: vi.fn((fn: (r: ResultadoDatos) => void) => {
      s.cb = fn;
    }),
    detener: vi.fn(),
    refrescar: vi.fn(),
  };
  const comprobado: ServicioDatos = s;
  void comprobado;
  return s;
}

function salud(fuente: string, haceMs: number): SaludFuente {
  const t = new Date(Date.now() - haceMs).toISOString();
  return { fuente, nombre: fuente, estado: 'ok', ultimo_intento_utc: t, ultimo_exito_utc: t, fecha_ultimo_dato_utc: t, desactualizada: 0 };
}

function ok(snapshot: Snapshot): ResultadoDatos {
  return { tipo: 'ok', snapshot, geo: geoSintetico() };
}

const SIN_DATOS: ResultadoDatos = { tipo: 'sin-datos', mensaje: 'Sin datos: la API no respondió' };

describe('aplicación', () => {
  let app: Aplicacion | null = null;
  let escena: ReturnType<typeof escenaFalsa> | null = null;
  let servicio: ReturnType<typeof servicioFalso>;

  function montar() {
    servicio = servicioFalso();
    app = montarAplicacion({
      crearEscena: (c) => (escena = escenaFalsa(c)),
      servicio,
      base: '',
    });
    return { servicio, escena: escena! };
  }

  const el = (id: string) => document.getElementById(id)!;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(AHORA);
    document.body.innerHTML = CUERPO;
  });
  afterEach(() => {
    app?.desmontar();
    app = null;
    vi.useRealTimers();
  });

  describe('datos viejos', () => {
    it('si falla un ciclo y ya hay datos, avisa con la hora de los datos y lo quita al llegar datos nuevos', () => {
      const { servicio } = montar();
      servicio.cb!(ok(snapshotSintetico({ cantidad: 5, ahora: Date.now() })));
      expect(el('banner-desactualizado').hidden).toBe(true);

      vi.setSystemTime(AHORA + 20 * MIN);
      servicio.cb!(SIN_DATOS);
      const aviso = el('banner-desactualizado');
      expect(aviso.hidden).toBe(false);
      expect(aviso.getAttribute('role')).toBe('status');
      expect(aviso.textContent?.trim()).toBe('No se pudo actualizar; datos de 12:00 (hora de Lima)');
      expect(el('sin-datos').hidden).toBe(true);

      servicio.cb!(ok(snapshotSintetico({ cantidad: 5, ahora: Date.now() })));
      expect(el('banner-desactualizado').hidden).toBe(true);
    });

    it('sin datos previos muestra "Sin datos" y no el aviso de datos viejos', () => {
      const { servicio } = montar();
      servicio.cb!(SIN_DATOS);
      expect(el('sin-datos').hidden).toBe(false);
      expect(el('banner-desactualizado').hidden).toBe(true);
    });

    it('la frescura de las fuentes se recalcula con el paso del tiempo aunque no lleguen datos', () => {
      const { servicio } = montar();
      const snap = { ...snapshotSintetico({ cantidad: 5, ahora: Date.now() }), sourceHealth: [salud('S1', 50 * MIN)] };
      servicio.cb!(ok(snap));
      expect(el('sincro-resumen').textContent).not.toContain('atrasada');
      vi.advanceTimersByTime(11 * MIN);
      expect(el('sincro-resumen').textContent).toContain('1 fuente atrasada');
    });

    it('pagehide detiene el servicio y el temporizador de frescura; pageshow desde la caché vuelve a iniciar', () => {
      const { servicio } = montar();
      const snap = { ...snapshotSintetico({ cantidad: 5, ahora: Date.now() }), sourceHealth: [salud('S1', 50 * MIN)] };
      servicio.cb!(ok(snap));
      expect(servicio.iniciar).toHaveBeenCalledTimes(1);

      window.dispatchEvent(new Event('pagehide'));
      expect(servicio.detener).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(11 * MIN);
      expect(el('sincro-resumen').textContent).not.toContain('atrasada');

      const normal = new Event('pageshow');
      Object.defineProperty(normal, 'persisted', { value: false });
      window.dispatchEvent(normal);
      expect(servicio.iniciar).toHaveBeenCalledTimes(1);

      const desdeCache = new Event('pageshow');
      Object.defineProperty(desdeCache, 'persisted', { value: true });
      window.dispatchEvent(desdeCache);
      expect(servicio.iniciar).toHaveBeenCalledTimes(2);
      expect(servicio.iniciar.mock.calls[1]![0]).toBe(servicio.iniciar.mock.calls[0]![0]);
      // El temporizador de frescura vuelve a correr.
      vi.advanceTimersByTime(60_000);
      expect(el('sincro-resumen').textContent).toContain('1 fuente atrasada');
    });
  });

  describe('lista accesible', () => {
    const botones = () => [...document.querySelectorAll<HTMLButtonElement>('#lista-cuerpo button')];

    it('plegada, sus botones quedan fuera del orden de tabulación; desplegada, dentro', () => {
      const { servicio } = montar();
      servicio.cb!(ok(snapshotSintetico({ cantidad: 30, ahora: Date.now() })));
      expect(botones()).toHaveLength(20);
      expect(botones().every((b) => b.tabIndex === -1)).toBe(true);

      el('ver-lista').click();
      expect(el('ver-lista').getAttribute('aria-expanded')).toBe('true');
      expect(botones().every((b) => b.tabIndex === 0)).toBe(true);

      // Una actualización de datos con la lista abierta mantiene los botones tabulables.
      servicio.cb!(ok(snapshotSintetico({ cantidad: 30, semilla: 2, ahora: Date.now() })));
      expect(botones().every((b) => b.tabIndex === 0)).toBe(true);

      el('ver-lista').click();
      expect(botones().every((b) => b.tabIndex === -1)).toBe(true);
    });

    it('al cerrar el detalle abierto desde la lista, el foco vuelve al lienzo y no a un botón oculto', () => {
      const { servicio, escena } = montar();
      servicio.cb!(ok(snapshotSintetico({ cantidad: 30, ahora: Date.now() })));
      el('ver-lista').click();
      botones()[0]!.click();
      // Elegir un sismo pliega la lista para dejarlo a la vista.
      expect(el('ver-lista').getAttribute('aria-expanded')).toBe('false');
      expect(botones().every((b) => b.tabIndex === -1)).toBe(true);
      expect(el('tooltip').hidden).toBe(false);
      expect(document.activeElement).toBe(el('tooltip-cerrar'));

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      expect(el('tooltip').hidden).toBe(true);
      expect(document.activeElement).toBe(escena.lienzo);
    });
  });
});
