import {
  AmbientLight,
  BufferAttribute,
  BufferGeometry,
  CanvasTexture,
  Color,
  DirectionalLight,
  HemisphereLight,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshBasicMaterial,
  PerspectiveCamera,
  PlaneGeometry,
  SRGBColorSpace,
  Scene,
  Sprite,
  SpriteMaterial,
  Vector3,
  WebGLRenderer,
  type Camera,
  type ColorRepresentation,
  type Material,
  type Object3D,
  type Texture,
} from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { COLOR_GRILLA, COLOR_MAR, FONDO_ESCENA } from './colores';
import { latAZ, lonAX } from './geo';

/** Lo que el motor usa del renderer. WebGLRenderer lo cumple; las pruebas inyectan uno falso. */
export interface RendererMotor {
  readonly domElement: HTMLCanvasElement;
  readonly info: { memory: { geometries: number; textures: number }; render: { calls: number; triangles: number } };
  setPixelRatio(valor: number): void;
  setSize(ancho: number, alto: number, actualizarEstilo?: boolean): void;
  setClearColor(color: ColorRepresentation, alfa?: number): void;
  render(escena: Object3D, camara: Camera): void;
  dispose(): void;
}

/** Lo que el motor usa de los controles de cámara. OrbitControls lo cumple. */
export interface ControlesMotor {
  readonly target: Vector3;
  enableDamping: boolean;
  minDistance: number;
  maxDistance: number;
  maxPolarAngle: number;
  update(delta?: number | null): boolean;
  saveState(): void;
  reset(): void;
  dispose(): void;
}

export interface OpcionesMotor {
  /** Renderer ya creado (pruebas). */
  renderer?: RendererMotor;
  /** Fábrica del renderer; por omisión, WebGLRenderer({ antialias: true }). */
  crearRenderer?: () => RendererMotor;
  /** Fábrica de controles; por omisión, OrbitControls. */
  crearControles?: (camara: PerspectiveCamera, elemento: HTMLElement) => ControlesMotor;
  /** Si es true: sin amortiguación ni animaciones. Por omisión, prefers-reduced-motion. */
  reducirMovimiento?: boolean;
  /** Bucle de cuadros con requestAnimationFrame. Por omisión, true si existe. */
  animar?: boolean;
  /** Desplazar la vista con las flechas cuando el lienzo tiene el foco. Por omisión, true. */
  teclado?: boolean;
}

export type FuncionCuadro = (tiempo: number, delta: number) => void;

/** Límites de la grilla de coordenadas, en grados. */
const GRILLA = { latS: -25, latN: 5, lonO: -95, lonE: -65, paso: 5 };

/** Posición inicial de la cámara: Perú y la región Niño 1+2 en el cuadro. */
const OBJETIVO_INICIAL = new Vector3(-22, 0, 6);
const CAMARA_INICIAL = new Vector3(-22, 250, 262);

export function prefiereMenosMovimiento(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function etiquetaGrado(valor: number, eje: 'lat' | 'lon'): string {
  if (valor === 0) return eje === 'lat' ? '0°' : '0°';
  const sufijo = eje === 'lat' ? (valor < 0 ? 'S' : 'N') : valor < 0 ? 'O' : 'E';
  return `${Math.abs(valor)}° ${sufijo}`;
}

/**
 * Motor de la escena: un solo WebGLRenderer en toda su vida, cámara, controles,
 * luces, el plano del mar con su grilla y el bucle de cuadros.
 */
export class Motor {
  readonly escena = new Scene();
  readonly camara: PerspectiveCamera;
  readonly renderer: RendererMotor;
  readonly controles: ControlesMotor;
  readonly reducirMovimiento: boolean;

  private readonly propios: { geometrias: BufferGeometry[]; materiales: Material[]; texturas: Texture[] } = {
    geometrias: [],
    materiales: [],
    texturas: [],
  };
  private readonly funciones = new Set<FuncionCuadro>();
  private observador: ResizeObserver | null = null;
  private idCuadro: number | null = null;
  private anterior = 0;
  private destruido = false;
  private perdido = false;

  // El navegador puede quitar el contexto WebGL (GPU reiniciada, muchas pestañas). Se evita la acción
  // por omisión para poder recuperarlo; WebGLRenderer vuelve a subir geometrías y texturas al usarlas.
  private readonly alPerderContexto = (e: Event): void => {
    e.preventDefault();
    this.perdido = true;
  };
  private readonly alRecuperarContexto = (): void => {
    this.perdido = false;
    for (const t of this.propios.texturas) t.needsUpdate = true;
    this.ajustarTamano();
  };

  constructor(
    private readonly contenedor: HTMLElement,
    opciones: OpcionesMotor = {},
  ) {
    this.reducirMovimiento = opciones.reducirMovimiento ?? prefiereMenosMovimiento();
    this.renderer =
      opciones.renderer ??
      opciones.crearRenderer?.() ??
      (new WebGLRenderer({ antialias: true }) as unknown as RendererMotor);
    const pr = typeof devicePixelRatio === 'number' ? devicePixelRatio : 1;
    this.renderer.setPixelRatio(Math.min(pr, 2));
    this.renderer.setClearColor(FONDO_ESCENA, 1);
    if ('outputColorSpace' in this.renderer) {
      (this.renderer as unknown as WebGLRenderer).outputColorSpace = SRGBColorSpace;
    }
    this.escena.background = new Color(FONDO_ESCENA);

    const { ancho, alto } = this.tamano();
    this.camara = new PerspectiveCamera(42, ancho / alto, 1, 3000);
    this.renderer.setSize(ancho, alto);
    const canvas = this.renderer.domElement;
    if (canvas.style) canvas.style.display = 'block';
    contenedor.appendChild(canvas);
    if (typeof canvas.addEventListener === 'function') {
      canvas.addEventListener('webglcontextlost', this.alPerderContexto);
      canvas.addEventListener('webglcontextrestored', this.alRecuperarContexto);
    }

    this.controles = opciones.crearControles
      ? opciones.crearControles(this.camara, canvas)
      : (new OrbitControls(this.camara, canvas) as unknown as ControlesMotor);
    // Teclado: el lienzo recibe el foco y las flechas desplazan la vista (OrbitControls).
    const conTeclado = this.controles as Partial<{ listenToKeyEvents(elemento: HTMLElement): void }>;
    if (opciones.teclado !== false && typeof conTeclado.listenToKeyEvents === 'function') {
      canvas.tabIndex = 0;
      conTeclado.listenToKeyEvents(canvas);
    }
    this.controles.enableDamping = !this.reducirMovimiento;
    this.controles.minDistance = 20;
    this.controles.maxDistance = 600;
    this.controles.maxPolarAngle = 0.47 * Math.PI;
    this.camara.position.copy(CAMARA_INICIAL);
    this.controles.target.copy(OBJETIVO_INICIAL);
    this.camara.lookAt(OBJETIVO_INICIAL);
    this.controles.update();
    this.controles.saveState();

    this.crearLuces();
    this.crearMarYGrilla();

    if (typeof ResizeObserver === 'function') {
      this.observador = new ResizeObserver(() => this.ajustarTamano());
      this.observador.observe(contenedor);
    }
    const animar = opciones.animar ?? typeof requestAnimationFrame === 'function';
    if (animar) this.idCuadro = requestAnimationFrame((t) => this.cuadro(t));
  }

  private tamano(): { ancho: number; alto: number } {
    return { ancho: Math.max(1, this.contenedor.clientWidth || 1), alto: Math.max(1, this.contenedor.clientHeight || 1) };
  }

  /** Aplica el tamaño actual del contenedor a la cámara y al renderer (también lo hace el ResizeObserver). */
  ajustarTamano(): void {
    if (this.destruido) return;
    const { ancho, alto } = this.tamano();
    this.camara.aspect = ancho / alto;
    this.camara.updateProjectionMatrix();
    this.renderer.setSize(ancho, alto);
  }

  private crearLuces(): void {
    this.escena.add(new HemisphereLight(0xebf4fe, 0x170f49, 1.6));
    this.escena.add(new AmbientLight(0xffffff, 0.35));
    const sol = new DirectionalLight(0xffffff, 1.5);
    sol.position.set(-120, 260, 160);
    this.escena.add(sol);
  }

  private crearMarYGrilla(): void {
    const x0 = lonAX(GRILLA.lonO);
    const x1 = lonAX(GRILLA.lonE);
    const z0 = latAZ(GRILLA.latN);
    const z1 = latAZ(GRILLA.latS);

    // Plano del mar, translúcido: deja ver las líneas de profundidad por debajo.
    const geoMar = new PlaneGeometry(x1 - x0, z1 - z0);
    geoMar.rotateX(-Math.PI / 2);
    const matMar = new MeshBasicMaterial({ color: COLOR_MAR, transparent: true, opacity: 0.62, depthWrite: false });
    const mar = new Mesh(geoMar, matMar);
    mar.name = 'mar';
    mar.position.set((x0 + x1) / 2, -0.02, (z0 + z1) / 2);
    mar.renderOrder = 0;
    mar.raycast = () => {};
    this.escena.add(mar);
    this.propios.geometrias.push(geoMar);
    this.propios.materiales.push(matMar);

    // Grilla de coordenadas cada 5°.
    const vertices: number[] = [];
    for (let lon = GRILLA.lonO; lon <= GRILLA.lonE; lon += GRILLA.paso) {
      const x = lonAX(lon);
      vertices.push(x, 0, z0, x, 0, z1);
    }
    for (let lat = GRILLA.latS; lat <= GRILLA.latN; lat += GRILLA.paso) {
      const z = latAZ(lat);
      vertices.push(x0, 0, z, x1, 0, z);
    }
    const geoGrilla = new BufferGeometry();
    geoGrilla.setAttribute('position', new BufferAttribute(new Float32Array(vertices), 3));
    const matGrilla = new LineBasicMaterial({ color: COLOR_GRILLA, transparent: true, opacity: 0.9, depthWrite: false });
    const grilla = new LineSegments(geoGrilla, matGrilla);
    grilla.name = 'grilla';
    grilla.raycast = () => {};
    this.escena.add(grilla);
    this.propios.geometrias.push(geoGrilla);
    this.propios.materiales.push(matGrilla);

    // Rótulos en los bordes sur (longitudes) y oeste (latitudes). Solo si hay canvas.
    if (typeof document === 'undefined') return;
    for (let lon = GRILLA.lonO; lon <= GRILLA.lonE; lon += GRILLA.paso) {
      this.rotulo(etiquetaGrado(lon, 'lon'), lonAX(lon), z1 + 7);
    }
    for (let lat = GRILLA.latS; lat <= GRILLA.latN; lat += GRILLA.paso) {
      this.rotulo(etiquetaGrado(lat, 'lat'), x0 - 11, latAZ(lat));
    }
  }

  private rotulo(texto: string, x: number, z: number): void {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    canvas.width = 128;
    canvas.height = 48;
    ctx.font = '600 26px "Segoe UI Variable", "Segoe UI", system-ui, sans-serif';
    ctx.fillStyle = '#B9B4EA';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(texto, 64, 24);
    const textura = new CanvasTexture(canvas);
    textura.colorSpace = SRGBColorSpace;
    const material = new SpriteMaterial({ map: textura, transparent: true, depthWrite: false });
    const sprite = new Sprite(material);
    sprite.position.set(x, 0.5, z);
    sprite.scale.set(13, 4.9, 1);
    sprite.raycast = () => {};
    this.escena.add(sprite);
    this.propios.texturas.push(textura);
    this.propios.materiales.push(material);
  }

  private cuadro(t: number): void {
    if (this.destruido) return;
    const tiempo = t / 1000;
    const delta = this.anterior ? tiempo - this.anterior : 0;
    this.anterior = tiempo;
    if (!this.perdido) {
      this.controles.update(delta);
      for (const fn of this.funciones) fn(tiempo, delta);
      this.renderer.render(this.escena, this.camara);
    }
    this.idCuadro = requestAnimationFrame((s) => this.cuadro(s));
  }

  /** true mientras el navegador tiene retirado el contexto WebGL. */
  contextoPerdido(): boolean {
    return this.perdido;
  }

  /** Registra una función por cuadro. Devuelve la función para quitarla. */
  alCuadro(fn: FuncionCuadro): () => void {
    this.funciones.add(fn);
    return () => this.funciones.delete(fn);
  }

  /** Dibuja un cuadro fuera del bucle (útil sin animación). */
  renderizar(): void {
    if (!this.destruido && !this.perdido) this.renderer.render(this.escena, this.camara);
  }

  resetCamara(): void {
    this.controles.reset();
    this.camara.position.copy(CAMARA_INICIAL);
    this.controles.target.copy(OBJETIVO_INICIAL);
    this.camara.lookAt(OBJETIVO_INICIAL);
    this.controles.update();
  }

  /** Tamaño del lienzo en píxeles CSS. */
  tamanoLienzo(): { ancho: number; alto: number } {
    return this.tamano();
  }

  /** Libera todo: corta el bucle, los controles, los objetos propios y el renderer, y quita el canvas. */
  destroy(): void {
    if (this.destruido) return;
    this.destruido = true;
    if (this.idCuadro !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.idCuadro);
    this.idCuadro = null;
    this.funciones.clear();
    this.observador?.disconnect();
    this.observador = null;
    const lienzo = this.renderer.domElement;
    if (typeof lienzo.removeEventListener === 'function') {
      lienzo.removeEventListener('webglcontextlost', this.alPerderContexto);
      lienzo.removeEventListener('webglcontextrestored', this.alRecuperarContexto);
    }
    this.controles.dispose();
    for (const g of this.propios.geometrias) g.dispose();
    for (const m of this.propios.materiales) m.dispose();
    for (const t of this.propios.texturas) t.dispose();
    this.escena.clear();
    this.renderer.dispose();
    const r = this.renderer as unknown as { forceContextLoss?: () => void };
    r.forceContextLoss?.();
    this.renderer.domElement.remove();
  }
}
