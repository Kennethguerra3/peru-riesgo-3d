import {
  Color,
  EdgesGeometry,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  PlaneGeometry,
  SRGBColorSpace,
  ShaderMaterial,
} from 'three';
import { colorIcen } from '../colores';
import { latAZ, lonAX } from '../geo';

/** Región Niño 1+2: 0° a 10° S, 90° a 80° O. */
export const REGION_NINO_12 = { latN: 0, latS: -10, lonO: -90, lonE: -80 } as const;

const VERTICE = /* glsl */ `
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

// Color uniforme según el ICEN, con bandas suaves que avanzan hacia la costa (+X, este).
const FRAGMENTO = /* glsl */ `
uniform vec3 uColor;
uniform float uTiempo;
varying vec2 vUv;
void main() {
  float ondula = sin(vUv.y * 7.0 + vUv.x * 2.5) * 0.9;
  float bandas = sin(vUv.x * 16.0 - uTiempo * 0.5 + ondula) * 0.5 + 0.5;
  float borde = smoothstep(0.0, 0.03, vUv.x) * smoothstep(0.0, 0.03, 1.0 - vUv.x)
              * smoothstep(0.0, 0.03, vUv.y) * smoothstep(0.0, 0.03, 1.0 - vUv.y);
  float alfa = (0.26 + bandas * 0.12) * borde;
  gl_FragColor = vec4(uColor, alfa);
  #include <colorspace_fragment>
}
`;

/** Plano de la región Niño 1+2 coloreado por el último ICEN. Sin ICEN, se oculta. */
export class CapaNino {
  readonly grupo = new Group();
  private readonly geo: PlaneGeometry;
  private readonly mat: ShaderMaterial;
  private readonly geoBorde: EdgesGeometry;
  private readonly matBorde = new LineBasicMaterial({ color: 0x93a9b8, transparent: true, opacity: 0.45 });
  private icen: number | null = null;
  private activa = true;

  constructor(private readonly reducirMovimiento: boolean) {
    this.grupo.name = 'nino-12';
    const x0 = lonAX(REGION_NINO_12.lonO);
    const x1 = lonAX(REGION_NINO_12.lonE);
    const z0 = latAZ(REGION_NINO_12.latN);
    const z1 = latAZ(REGION_NINO_12.latS);
    this.geo = new PlaneGeometry(x1 - x0, z1 - z0);
    this.geo.rotateX(-Math.PI / 2);
    this.mat = new ShaderMaterial({
      uniforms: { uColor: { value: new Color(1, 1, 1) }, uTiempo: { value: 0 } },
      vertexShader: VERTICE,
      fragmentShader: FRAGMENTO,
      transparent: true,
      depthWrite: false,
    });
    const plano = new Mesh(this.geo, this.mat);
    plano.position.set((x0 + x1) / 2, 0.05, (z0 + z1) / 2);
    plano.renderOrder = 1;
    plano.raycast = () => {};
    this.geoBorde = new EdgesGeometry(this.geo);
    const borde = new LineSegments(this.geoBorde, this.matBorde);
    borde.position.copy(plano.position);
    borde.raycast = () => {};
    this.grupo.add(plano, borde);
    this.grupo.visible = false;
  }

  /** Último ICEN; null oculta la capa. */
  setIcen(valor: number | null): void {
    this.icen = valor !== null && Number.isFinite(valor) ? valor : null;
    if (this.icen !== null) {
      const [r, g, b] = colorIcen(this.icen);
      (this.mat.uniforms.uColor!.value as Color).setRGB(r, g, b, SRGBColorSpace);
    }
    this.actualizarVisibilidad();
  }

  setActiva(activa: boolean): void {
    this.activa = activa;
    this.actualizarVisibilidad();
  }

  /** Hay ICEN y la capa se está mostrando. */
  visible(): boolean {
    return this.grupo.visible;
  }

  private actualizarVisibilidad(): void {
    this.grupo.visible = this.activa && this.icen !== null;
  }

  actualizar(tiempo: number): void {
    if (!this.reducirMovimiento) this.mat.uniforms.uTiempo!.value = tiempo;
  }

  dispose(): void {
    this.grupo.removeFromParent();
    this.geo.dispose();
    this.mat.dispose();
    this.geoBorde.dispose();
    this.matBorde.dispose();
  }
}
