import { BufferGeometry, Material, MeshBasicMaterial, Texture, Vector3 } from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { crearEscena } from '../src/nucleo/escena';
import type { ControlesMotor, RendererMotor } from '../src/nucleo/motor';
import { geoSintetico, snapshotSintetico } from './sinteticos';

const AHORA = Date.parse('2026-12-11T17:00:00Z');

/**
 * Cuenta geometrías, materiales y texturas vivos (creados menos liberados) sin renderer real.
 * Three.js numera cada objeto con un id correlativo: un objeto de sondeo da el siguiente id.
 */
type Tipo = 'geometrias' | 'materiales' | 'texturas';

class Contador {
  private readonly liberados: Record<Tipo, Set<number>> = { geometrias: new Set(), materiales: new Set(), texturas: new Set() };
  private readonly sondas: Record<Tipo, Set<number>> = { geometrias: new Set(), materiales: new Set(), texturas: new Set() };
  private readonly inicio: Record<Tipo, number>;

  constructor() {
    const liberados = this.liberados;
    const g = BufferGeometry.prototype.dispose;
    vi.spyOn(BufferGeometry.prototype, 'dispose').mockImplementation(function (this: BufferGeometry) {
      liberados.geometrias.add(this.id);
      g.call(this);
    });
    const m = Material.prototype.dispose;
    vi.spyOn(Material.prototype, 'dispose').mockImplementation(function (this: Material) {
      liberados.materiales.add(this.id);
      m.call(this);
    });
    const t = Texture.prototype.dispose;
    vi.spyOn(Texture.prototype, 'dispose').mockImplementation(function (this: Texture) {
      liberados.texturas.add(this.id);
      t.call(this);
    });
    this.inicio = this.sondear();
  }

  /** Crea un objeto de sondeo de cada tipo para leer el próximo id; las sondas no cuentan. */
  private sondear(): Record<Tipo, number> {
    const ids = {
      geometrias: new BufferGeometry().id,
      materiales: new MeshBasicMaterial().id,
      texturas: new Texture().id,
    };
    for (const k of Object.keys(ids) as Tipo[]) this.sondas[k].add(ids[k]);
    return ids;
  }

  vivos(): Record<Tipo, number> {
    const fin = this.sondear();
    const contar = (k: Tipo) => {
      let n = 0;
      for (let id = this.inicio[k] + 1; id < fin[k]; id++) {
        if (!this.liberados[k].has(id) && !this.sondas[k].has(id)) n++;
      }
      return n;
    };
    return { geometrias: contar('geometrias'), materiales: contar('materiales'), texturas: contar('texturas') };
  }
}

function rendererFalso(): RendererMotor & { renders: number } {
  // Un EventTarget real: el motor escucha la pérdida y la recuperación del contexto WebGL.
  const canvas = Object.assign(new EventTarget(), { remove: vi.fn(), style: {} }) as unknown as HTMLCanvasElement;
  return {
    renders: 0,
    domElement: canvas,
    info: { memory: { geometries: 0, textures: 0 }, render: { calls: 0, triangles: 0 } },
    setPixelRatio: vi.fn(),
    setSize: vi.fn(),
    setClearColor: vi.fn(),
    render() {
      this.renders++;
    },
    dispose: vi.fn(),
  };
}

function controlesFalsos(): ControlesMotor {
  return {
    target: new Vector3(),
    enableDamping: false,
    minDistance: 0,
    maxDistance: Infinity,
    maxPolarAngle: Math.PI,
    update: vi.fn(() => false),
    dispose: vi.fn(),
    saveState: vi.fn(),
    reset: vi.fn(),
  };
}

function contenedorFalso(): HTMLElement {
  return {
    clientWidth: 800,
    clientHeight: 600,
    appendChild: vi.fn(),
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 600 }),
  } as unknown as HTMLElement;
}

function nuevaEscena(reducirMovimiento = true) {
  const renderer = rendererFalso();
  const controles = controlesFalsos();
  const escena = crearEscena(contenedorFalso(), {
    renderer,
    crearControles: () => controles,
    reducirMovimiento,
    animar: false,
    ahora: () => AHORA,
  });
  return { escena, renderer, controles };
}

describe('escena', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it.each([true, false])('memoria (reducirMovimiento: %s): 50 llamadas a updateData con datos distintos no hacen crecer geometrías ni materiales vivos', (reducir) => {
    const contador = new Contador();
    const { escena } = nuevaEscena(reducir);
    escena.updateData(snapshotSintetico({ cantidad: 300, semilla: 1, ahora: AHORA }), geoSintetico(1));
    const trasPrimera = contador.vivos();
    expect(trasPrimera.geometrias).toBeGreaterThan(0);

    for (let i = 2; i <= 51; i++) {
      // Cantidades distintas (algunas superan la capacidad anterior) y, cada tanto, geometría nueva.
      const cantidad = 50 + ((i * 397) % 2000);
      const icen = i % 7 === 0 ? null : ((i % 9) - 4) / 2;
      escena.updateData(
        snapshotSintetico({ cantidad, semilla: i, ahora: AHORA, icen }),
        i % 3 === 0 ? geoSintetico(i) : undefined,
      );
    }
    escena.updateData(snapshotSintetico({ cantidad: 300, semilla: 1, ahora: AHORA }), geoSintetico(1));
    const final = contador.vivos();
    expect(final.geometrias).toBeLessThanOrEqual(trasPrimera.geometrias);
    expect(final.materiales).toBeLessThanOrEqual(trasPrimera.materiales);
    expect(final.texturas).toBeLessThanOrEqual(trasPrimera.texturas);
    escena.destroy();
  });

  it.each([true, false])('destroy() (reducirMovimiento: %s) libera todo: cero geometrías, materiales y texturas vivos', (reducir) => {
    const contador = new Contador();
    const { escena, renderer, controles } = nuevaEscena(reducir);
    escena.updateData(snapshotSintetico({ cantidad: 500, ahora: AHORA }), geoSintetico());
    escena.setCapas({ extrusion: false, nino: false });
    escena.setFiltro({ magMin: 5 });
    escena.destroy();
    expect(contador.vivos()).toEqual({ geometrias: 0, materiales: 0, texturas: 0 });
    expect(renderer.dispose).toHaveBeenCalled();
    expect(controles.dispose).toHaveBeenCalled();
    expect((renderer.domElement as unknown as { remove: () => void }).remove).toHaveBeenCalled();
  });

  it('con movimiento existen los anillos de onda (su ShaderMaterial y su geometría) además del shader de la zona Niño', () => {
    const vivosCon = (reducir: boolean) => {
      const contador = new Contador();
      const { escena } = nuevaEscena(reducir);
      escena.updateData(snapshotSintetico({ cantidad: 100, ahora: AHORA }), geoSintetico());
      const vivos = contador.vivos();
      escena.destroy();
      vi.restoreAllMocks();
      return vivos;
    };
    const quieto = vivosCon(true);
    const animado = vivosCon(false);
    expect(animado.materiales).toBe(quieto.materiales + 1);
    expect(animado.geometrias).toBe(quieto.geometrias + 1);
  });

  it('pérdida del contexto WebGL: evita la acción por omisión, expone el estado y no rompe', () => {
    const { escena, renderer } = nuevaEscena();
    const lienzo = renderer.domElement as unknown as EventTarget;
    expect(escena.contextoPerdido()).toBe(false);
    const perdida = new Event('webglcontextlost', { cancelable: true });
    lienzo.dispatchEvent(perdida);
    expect(perdida.defaultPrevented).toBe(true);
    expect(escena.contextoPerdido()).toBe(true);
    // Mientras tanto se pueden seguir recibiendo datos.
    expect(() => escena.updateData(snapshotSintetico({ cantidad: 20, ahora: AHORA }), geoSintetico())).not.toThrow();
    lienzo.dispatchEvent(new Event('webglcontextrestored'));
    expect(escena.contextoPerdido()).toBe(false);
    escena.destroy();
  });

  it('destroy() quita los listeners del contexto WebGL', () => {
    const { escena, renderer } = nuevaEscena();
    const lienzo = renderer.domElement as unknown as EventTarget;
    const quitar = vi.spyOn(lienzo, 'removeEventListener');
    escena.destroy();
    const tipos = quitar.mock.calls.map((c) => c[0]);
    expect(tipos).toContain('webglcontextlost');
    expect(tipos).toContain('webglcontextrestored');
    const perdida = new Event('webglcontextlost', { cancelable: true });
    lienzo.dispatchEvent(perdida);
    expect(perdida.defaultPrevented).toBe(false);
  });

  it('updateData nunca crea otro renderer', () => {
    const renderer = rendererFalso();
    const fabrica = vi.fn(() => renderer);
    const escena = crearEscena(contenedorFalso(), {
      crearRenderer: fabrica,
      crearControles: () => controlesFalsos(),
      reducirMovimiento: true,
      animar: false,
      ahora: () => AHORA,
    });
    for (let i = 0; i < 5; i++) escena.updateData(snapshotSintetico({ cantidad: 20, semilla: i, ahora: AHORA }));
    expect(fabrica).toHaveBeenCalledTimes(1);
    escena.destroy();
  });

  it('ajustarTamano aplica de inmediato el tamaño actual del contenedor, sin otro renderer', () => {
    const renderer = rendererFalso();
    const fabrica = vi.fn(() => renderer);
    const contenedor = contenedorFalso() as unknown as { clientWidth: number; clientHeight: number };
    const escena = crearEscena(contenedor as unknown as HTMLElement, {
      crearRenderer: fabrica,
      crearControles: () => controlesFalsos(),
      reducirMovimiento: true,
      animar: false,
      ahora: () => AHORA,
    });
    contenedor.clientWidth = 400;
    contenedor.clientHeight = 300;
    escena.ajustarTamano();
    expect(renderer.setSize).toHaveBeenLastCalledWith(400, 300);
    expect(fabrica).toHaveBeenCalledTimes(1);
    escena.destroy();
    // Tras destroy no vuelve a tocar el renderer.
    contenedor.clientWidth = 200;
    escena.ajustarTamano();
    expect(renderer.setSize).toHaveBeenLastCalledWith(400, 300);
  });

  it('elegir devuelve el sismo bajo el puntero y null en el vacío', () => {
    const { escena } = nuevaEscena();
    const snap = snapshotSintetico({ cantidad: 1, ahora: AHORA });
    const s = { ...snap.sismos[0]!, mag: 7.5, en_mar: 1 };
    escena.updateData({ ...snap, sismos: [s] }, geoSintetico());
    const p = escena.posicionEnPantalla(s);
    expect(p).not.toBeNull();
    expect(escena.elegir(p!.x, p!.y)?.id).toBe(s.id);
    expect(escena.elegir(1, 1)).toBeNull();
    escena.destroy();
  });

  it('con reducción de movimiento no hay amortiguación de cámara', () => {
    const { escena, controles } = nuevaEscena();
    expect(controles.enableDamping).toBe(false);
    expect(controles.minDistance).toBe(20);
    expect(controles.maxDistance).toBe(600);
    expect(controles.maxPolarAngle).toBeCloseTo(0.47 * Math.PI, 9);
    escena.destroy();
  });
});
