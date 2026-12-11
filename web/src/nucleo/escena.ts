import { Raycaster, Vector2, Vector3 } from 'three';
import { CapaDepartamentos } from './capas/departamentos';
import { CapaNino } from './capas/nino';
import { CapaSismos, depDe } from './capas/sismos';
import { ALERTA_POR_DEFECTO } from './colores';
import { Motor, type OpcionesMotor } from './motor';
import type { Capas, FeatureCollection, Filtro, NivelRiesgo, Sismo, Snapshot } from './tipos';

export interface OpcionesEscena extends OpcionesMotor {
  /** Reloj para decidir qué sismos son de las últimas 24 h. */
  ahora?: () => number;
}

export interface Escena {
  /** Reemplaza los datos. `geo` (riesgos.geojson) solo cuando cambia. */
  updateData(payload: Snapshot, geo?: FeatureCollection): void;
  setCapas(capas: Partial<Capas>): void;
  setFiltro(filtro: Filtro): void;
  resetCamara(): void;
  /** Sismo bajo el punto (x, y) en píxeles CSS relativos al contenedor, o null. */
  elegir(x: number, y: number): Sismo | null;
  /** Posición en pantalla (píxeles CSS relativos al contenedor) del sismo, o null si queda fuera. */
  posicionEnPantalla(sismo: Sismo): { x: number; y: number } | null;
  /** Sismos que pasan el filtro, en el orden recibido. */
  sismosVisibles(): readonly Sismo[];
  /** Departamentos cargados con su nivel máximo de riesgo. */
  departamentos(): { dep: string; nombre: string; nivel: NivelRiesgo | null }[];
  /** Si la zona Niño 1+2 se está dibujando. */
  ninoVisible(): boolean;
  /** true mientras el navegador tiene retirado el contexto WebGL (la escena deja de dibujar). */
  contextoPerdido(): boolean;
  /** Geometrías y texturas que mantiene el renderer (renderer.info.memory). */
  infoMemoria(): { geometrias: number; texturas: number; llamadas: number; triangulos: number };
  /** Registra una función por cuadro (por ejemplo, para reposicionar un tooltip). */
  alCuadro(fn: (tiempo: number, delta: number) => void): () => void;
  /** Aplica ya el tamaño actual del contenedor, sin esperar al ResizeObserver (visual de Power BI). */
  ajustarTamano(): void;
  destroy(): void;
}

/**
 * Crea la escena 3D dentro de `contenedor`. No depende de la interfaz ni de fetch:
 * los datos entran por `updateData`. La reutiliza el visual de Power BI.
 */
export function crearEscena(contenedor: HTMLElement, opciones: OpcionesEscena = {}): Escena {
  const motor = new Motor(contenedor, opciones);
  const ahora = opciones.ahora ?? (() => Date.now());
  const departamentos = new CapaDepartamentos();
  const sismos = new CapaSismos({ reducirMovimiento: motor.reducirMovimiento, ahora });
  const nino = new CapaNino(motor.reducirMovimiento);
  motor.escena.add(departamentos.grupo, nino.grupo, sismos.grupo);

  const capas: Capas = { departamentos: true, sismos: true, nino: true, extrusion: true };

  // Superficie bajo el epicentro: 0 en el mar; en tierra, la tapa del departamento.
  const alturaSuperficie = (s: Sismo): number => {
    if (s.en_mar === 1) return 0;
    if (!capas.departamentos) return 0;
    return departamentos.alturaDe(depDe(s)) ?? 0;
  };
  sismos.setAlturas(alturaSuperficie);

  const quitar = motor.alCuadro((t) => {
    sismos.actualizar(t);
    nino.actualizar(t);
  });

  const raycaster = new Raycaster();
  const ndc = new Vector2();
  const v = new Vector3();
  let destruida = false;

  return {
    updateData(payload, geo) {
      if (destruida) return;
      const niveles = payload.nivelesAlerta?.length ? payload.nivelesAlerta : ALERTA_POR_DEFECTO;
      if (geo) departamentos.setGeo(geo, payload.riesgos ?? []);
      else departamentos.setResumenes(payload.riesgos ?? []);
      sismos.setDatos(payload.sismos ?? [], niveles);
      nino.setIcen(payload.enso?.icen?.valor ?? null);
    },

    setCapas(nuevas) {
      if (destruida) return;
      Object.assign(capas, nuevas);
      departamentos.grupo.visible = capas.departamentos;
      sismos.grupo.visible = capas.sismos;
      nino.setActiva(capas.nino);
      departamentos.setExtrusion(capas.extrusion);
      sismos.setAlturas(alturaSuperficie);
    },

    setFiltro(filtro) {
      if (!destruida) sismos.setFiltro(filtro);
    },

    resetCamara() {
      if (!destruida) motor.resetCamara();
    },

    elegir(x, y) {
      if (destruida) return null;
      const { ancho, alto } = motor.tamanoLienzo();
      ndc.set((x / ancho) * 2 - 1, -(y / alto) * 2 + 1);
      motor.camara.updateMatrixWorld();
      motor.escena.updateMatrixWorld();
      raycaster.setFromCamera(ndc, motor.camara);
      return sismos.elegir(raycaster);
    },

    posicionEnPantalla(sismo) {
      if (destruida) return null;
      const { ancho, alto } = motor.tamanoLienzo();
      motor.camara.updateMatrixWorld();
      sismos.posicion(sismo, v).project(motor.camara);
      if (v.z < -1 || v.z > 1) return null;
      return { x: ((v.x + 1) / 2) * ancho, y: ((1 - v.y) / 2) * alto };
    },

    sismosVisibles: () => sismos.visibles(),
    departamentos: () => departamentos.lista(),
    ninoVisible: () => nino.visible(),
    contextoPerdido: () => motor.contextoPerdido(),

    infoMemoria() {
      const i = motor.renderer.info;
      return {
        geometrias: i.memory.geometries,
        texturas: i.memory.textures,
        llamadas: i.render.calls,
        triangulos: i.render.triangles,
      };
    },

    alCuadro: (fn) => motor.alCuadro(fn),

    ajustarTamano() {
      if (!destruida) motor.ajustarTamano();
    },

    destroy() {
      if (destruida) return;
      destruida = true;
      quitar();
      sismos.dispose();
      departamentos.dispose();
      nino.dispose();
      motor.destroy();
    },
  };
}
