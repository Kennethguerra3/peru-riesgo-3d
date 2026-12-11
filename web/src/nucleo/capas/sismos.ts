import {
  BufferAttribute,
  BufferGeometry,
  Color,
  DoubleSide,
  Group,
  InstancedMesh,
  LineBasicMaterial,
  LineSegments,
  Matrix4,
  MeshLambertMaterial,
  Quaternion,
  Raycaster,
  RingGeometry,
  ShaderMaterial,
  SphereGeometry,
  Vector3,
} from 'three';
import { COLOR_LINEA_PROFUNDIDAD, colorAlerta } from '../colores';
import { lonAX, latAZ, profundidadAY } from '../geo';
import type { Filtro, NivelAlerta, Sismo } from '../tipos';

const DIA_MS = 86_400_000;
const CAPACIDAD_MINIMA = 256;

/** Radio de la esfera: 0,6 · 1,5^(mag − 4), acotado entre 0,3 y 6. */
export function escalaSismo(mag: number | null | undefined): number {
  if (mag === null || mag === undefined || !Number.isFinite(mag)) return 0.3;
  return Math.min(6, Math.max(0.3, 0.6 * 1.5 ** (mag - 4)));
}

/** Fecha de Lima `YYYY-MM-DD` del sismo. */
export function fechaLimaDe(s: Sismo): string {
  if (s.fecha_lima && /^\d{4}-\d{2}-\d{2}/.test(s.fecha_lima)) return s.fecha_lima.slice(0, 10);
  const t = Date.parse(s.fecha_utc);
  if (!Number.isFinite(t)) return '';
  return new Date(t - 5 * 3600_000).toISOString().slice(0, 10);
}

/** Código de departamento (2 dígitos) del sismo, o null. */
export function depDe(s: Sismo): string | null {
  return s.ubigeo && s.ubigeo.length >= 2 ? s.ubigeo.slice(0, 2) : null;
}

/** Aplica el filtro sin modificar la lista. */
export function filtrarSismos(sismos: readonly Sismo[], f: Filtro): Sismo[] {
  const magMin = f.magMin ?? null;
  const dep = f.dep || null;
  const desde = f.desde || null;
  const hasta = f.hasta || null;
  return sismos.filter((s) => {
    if (magMin !== null && !((s.mag ?? -Infinity) >= magMin)) return false;
    if (dep !== null && depDe(s) !== dep) return false;
    if (desde !== null || hasta !== null) {
      const d = fechaLimaDe(s);
      if (desde !== null && d < desde) return false;
      if (hasta !== null && d > hasta) return false;
    }
    return true;
  });
}

const VERTICE_ANILLO = /* glsl */ `
uniform float uTiempo;
varying float vAlfa;
varying vec3 vColor;
void main() {
  // Fase distinta por sismo, derivada de su posición: no hace falta otro atributo.
  float fase = fract(instanceMatrix[3].x * 0.137 + instanceMatrix[3].z * 0.071);
  float t = fract(uTiempo * 0.4 + fase);
  vAlfa = (1.0 - t) * 0.85;
  #ifdef USE_INSTANCING_COLOR
    vColor = instanceColor;
  #else
    vColor = vec3(1.0);
  #endif
  vec3 p = position * (1.0 + t * 3.0);
  gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(p, 1.0);
}
`;

const FRAGMENTO_ANILLO = /* glsl */ `
varying float vAlfa;
varying vec3 vColor;
void main() {
  gl_FragColor = vec4(vColor, vAlfa);
  #include <colorspace_fragment>
}
`;

export interface OpcionesCapaSismos {
  reducirMovimiento: boolean;
  ahora: () => number;
}

/**
 * Sismos como un InstancedMesh de esferas, con una línea por sismo hasta su profundidad
 * y anillos de onda para los de las últimas 24 h. Filtrar cambia `count` y las matrices,
 * sin crear geometrías.
 */
export class CapaSismos {
  readonly grupo = new Group();
  malla: InstancedMesh;
  readonly lineas: LineSegments;
  private anillos: InstancedMesh | null = null;

  // Pocos segmentos: con 2000 instancias el costo está en los triángulos.
  private readonly geoEsfera = new SphereGeometry(1, 12, 8);
  private readonly matEsfera = new MeshLambertMaterial({ color: 0xffffff });
  private readonly matLineas = new LineBasicMaterial({
    color: COLOR_LINEA_PROFUNDIDAD,
    transparent: true,
    opacity: 0.32,
    depthWrite: false,
  });
  private readonly geoAnillo: RingGeometry | null = null;
  private readonly matAnillo: ShaderMaterial | null = null;

  private capacidad = 0;
  private datos: Sismo[] = [];
  private visiblesActuales: Sismo[] = [];
  private filtro: Filtro = {};
  private niveles: readonly NivelAlerta[] = [];
  private alturaDe: (s: Sismo) => number = () => 0;

  private readonly m = new Matrix4();
  private readonly q = new Quaternion();
  private readonly p = new Vector3();
  private readonly e = new Vector3();
  private readonly c = new Color();

  constructor(private readonly opciones: OpcionesCapaSismos) {
    this.grupo.name = 'sismos';
    this.malla = this.crearMalla(CAPACIDAD_MINIMA);
    this.lineas = new LineSegments(new BufferGeometry(), this.matLineas);
    this.lineas.frustumCulled = false;
    this.lineas.renderOrder = 1;
    this.prepararLineas(CAPACIDAD_MINIMA);
    if (!opciones.reducirMovimiento) {
      const geo = new RingGeometry(0.95, 1.1, 40);
      geo.rotateX(-Math.PI / 2);
      this.geoAnillo = geo;
      this.matAnillo = new ShaderMaterial({
        uniforms: { uTiempo: { value: 0 } },
        vertexShader: VERTICE_ANILLO,
        fragmentShader: FRAGMENTO_ANILLO,
        transparent: true,
        depthWrite: false,
        side: DoubleSide,
      });
    }
    this.capacidad = CAPACIDAD_MINIMA;
    this.grupo.add(this.lineas);
    this.grupo.add(this.malla);
    this.reemplazarAnillos(CAPACIDAD_MINIMA);
  }

  private crearMalla(capacidad: number): InstancedMesh {
    const malla = new InstancedMesh(this.geoEsfera, this.matEsfera, capacidad);
    malla.name = 'sismos-esferas';
    malla.count = 0;
    malla.frustumCulled = false;
    // Crea instanceColor desde el inicio.
    malla.setColorAt(0, this.c.set(0xffffff));
    return malla;
  }

  private prepararLineas(capacidad: number): void {
    const viejo = this.lineas.geometry;
    const geo = new BufferGeometry();
    geo.setAttribute('position', new BufferAttribute(new Float32Array(capacidad * 2 * 3), 3));
    geo.setDrawRange(0, 0);
    this.lineas.geometry = geo;
    viejo.dispose();
  }

  private reemplazarAnillos(capacidad: number): void {
    if (!this.geoAnillo || !this.matAnillo) return;
    if (this.anillos) {
      this.grupo.remove(this.anillos);
      this.anillos.dispose();
    }
    const a = new InstancedMesh(this.geoAnillo, this.matAnillo, capacidad);
    a.name = 'sismos-anillos';
    a.count = 0;
    a.frustumCulled = false;
    a.renderOrder = 2;
    a.setColorAt(0, this.c.set(0xffffff));
    this.anillos = a;
    this.grupo.add(a);
  }

  private asegurarCapacidad(n: number): void {
    if (n <= this.capacidad) return;
    let cap = this.capacidad;
    while (cap < n) cap *= 2;
    this.grupo.remove(this.malla);
    this.malla.dispose();
    this.malla = this.crearMalla(cap);
    this.grupo.add(this.malla);
    this.prepararLineas(cap);
    this.reemplazarAnillos(cap);
    this.capacidad = cap;
  }

  /** Reemplaza los sismos; conserva el filtro vigente. */
  setDatos(sismos: readonly Sismo[], niveles: readonly NivelAlerta[]): void {
    this.datos = sismos.slice();
    this.niveles = niveles;
    this.asegurarCapacidad(this.datos.length);
    this.reconstruir();
  }

  setFiltro(f: Filtro): void {
    this.filtro = { ...f };
    this.reconstruir();
  }

  /** Altura de la superficie bajo cada sismo (tierra extruida o mar). */
  setAlturas(fn: (s: Sismo) => number): void {
    this.alturaDe = fn;
    this.reconstruir();
  }

  visibles(): readonly Sismo[] {
    return this.visiblesActuales;
  }

  /** Posición del centro de la esfera de un sismo. */
  posicion(s: Sismo, destino = new Vector3()): Vector3 {
    return destino.set(lonAX(s.lon), this.alturaDe(s), latAZ(s.lat));
  }

  private reconstruir(): void {
    const visibles = filtrarSismos(this.datos, this.filtro);
    this.visiblesActuales = visibles;
    const malla = this.malla;
    const pos = this.lineas.geometry.getAttribute('position') as BufferAttribute;
    const arr = pos.array as Float32Array;
    const ahora = this.opciones.ahora();
    const anillos = this.anillos;
    let nAnillos = 0;
    for (let i = 0; i < visibles.length; i++) {
      const s = visibles[i]!;
      const r = escalaSismo(s.mag);
      this.posicion(s, this.p);
      this.e.set(r, r, r);
      this.m.compose(this.p, this.q, this.e);
      malla.setMatrixAt(i, this.m);
      this.c.set(colorAlerta(s.nivel_alerta, this.niveles));
      malla.setColorAt(i, this.c);

      const yFondo = s.prof_km !== null && Number.isFinite(s.prof_km) ? profundidadAY(s.prof_km) : this.p.y;
      const k = i * 6;
      arr[k] = this.p.x;
      arr[k + 1] = this.p.y;
      arr[k + 2] = this.p.z;
      arr[k + 3] = this.p.x;
      arr[k + 4] = yFondo;
      arr[k + 5] = this.p.z;

      if (anillos) {
        const t = Date.parse(s.fecha_utc);
        if (Number.isFinite(t) && ahora - t <= DIA_MS && ahora - t >= 0) {
          anillos.setMatrixAt(nAnillos, this.m);
          anillos.setColorAt(nAnillos, this.c);
          nAnillos++;
        }
      }
    }
    malla.count = visibles.length;
    malla.instanceMatrix.needsUpdate = true;
    if (malla.instanceColor) malla.instanceColor.needsUpdate = true;
    malla.computeBoundingSphere();
    pos.needsUpdate = true;
    this.lineas.geometry.setDrawRange(0, visibles.length * 2);
    this.lineas.geometry.computeBoundingSphere();
    if (anillos) {
      anillos.count = nAnillos;
      anillos.instanceMatrix.needsUpdate = true;
      if (anillos.instanceColor) anillos.instanceColor.needsUpdate = true;
    }
  }

  /** Avanza la animación de los anillos (segundos). */
  actualizar(tiempo: number): void {
    if (this.matAnillo) this.matAnillo.uniforms.uTiempo!.value = tiempo;
  }

  /** Sismo intersecado por el rayo, o null. */
  elegir(raycaster: Raycaster): Sismo | null {
    if (!this.grupo.visible || this.malla.count === 0) return null;
    const hits = raycaster.intersectObject(this.malla, false);
    for (const h of hits) {
      if (h.instanceId !== undefined) return this.visiblesActuales[h.instanceId] ?? null;
    }
    return null;
  }

  dispose(): void {
    this.grupo.removeFromParent();
    this.malla.dispose();
    this.anillos?.dispose();
    this.geoEsfera.dispose();
    this.matEsfera.dispose();
    this.lineas.geometry.dispose();
    this.matLineas.dispose();
    this.geoAnillo?.dispose();
    this.matAnillo?.dispose();
    this.datos = [];
    this.visiblesActuales = [];
  }
}
