// Mismo patrón que web/test/escena.test.ts: cuenta geometrías, materiales y texturas vivos
// (creados menos liberados) sin renderer real. Three.js numera cada objeto con un id correlativo.
import { BufferGeometry, Material, MeshBasicMaterial, Texture, Vector3 } from 'three';
import { vi } from 'vitest';
import type { ControlesMotor, RendererMotor } from '../../web/src/nucleo/motor';

type Tipo = 'geometrias' | 'materiales' | 'texturas';

export class Contador {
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

export function rendererFalso(): RendererMotor & { renders: number } {
  const canvas = document.createElement('canvas');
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

export function controlesFalsos(): ControlesMotor {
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
