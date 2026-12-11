import {
  EdgesGeometry,
  ExtrudeGeometry,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshLambertMaterial,
  type Material,
} from 'three';
import { COLOR_BORDE_TIERRA, COLOR_RIESGO, COLOR_TIERRA } from '../colores';
import { geojsonAFormas } from '../geo';
import { ESCALA_RIESGO, alturaPorNivel, nivelMaximo, normalizarNivel, type ClaveRiesgo } from '../riesgo';
import type { FeatureCollection, NivelRiesgo, ResumenRiesgo } from '../tipos';

interface Departamento {
  dep: string;
  nombre: string;
  /** Nivel tomado del geojson (nivel_max), si lo trae. */
  nivelGeo: NivelRiesgo | null | undefined;
  nivel: NivelRiesgo | null;
  malla: Mesh;
  bordes: LineSegments;
}

/**
 * Departamentos extruidos desde riesgos.geojson. Las tapas toman el color del nivel máximo
 * de riesgo; los lados son tierra. Los materiales se crean una sola vez y se comparten.
 */
export class CapaDepartamentos {
  readonly grupo = new Group();
  private readonly matTapa = new Map<ClaveRiesgo, MeshLambertMaterial>();
  private readonly matLados = new MeshLambertMaterial({ color: COLOR_TIERRA });
  private readonly matBordes = new LineBasicMaterial({ color: COLOR_BORDE_TIERRA, transparent: true, opacity: 0.9 });
  private items: Departamento[] = [];
  private extrusion = true;

  constructor() {
    this.grupo.name = 'departamentos';
    for (const clave of ESCALA_RIESGO) {
      this.matTapa.set(clave, new MeshLambertMaterial({ color: COLOR_RIESGO[clave] }));
    }
  }

  /** Reemplaza la geometría. Libera las geometrías anteriores. */
  setGeo(geo: FeatureCollection, resumenes: readonly ResumenRiesgo[] = []): void {
    this.limpiar();
    for (const f of geo.features) {
      const formas = geojsonAFormas(f);
      if (formas.length === 0) continue;
      const extruida = new ExtrudeGeometry(formas, { depth: 1, bevelEnabled: false, steps: 1, curveSegments: 1 });
      const tieneConteos = typeof f.properties.total === 'number' || f.properties.nivel_max !== undefined;
      const nivelGeo = tieneConteos
        ? (normalizarNivel(f.properties.nivel_max ?? null) ?? nivelMaximo(f.properties))
        : undefined;
      const malla = new Mesh(extruida, [this.matLados, this.matLados]);
      malla.name = `departamento-${f.properties.dep}`;
      malla.rotation.x = -Math.PI / 2;
      const bordes = new LineSegments(new EdgesGeometry(extruida, 45), this.matBordes);
      bordes.raycast = () => {};
      malla.add(bordes);
      this.grupo.add(malla);
      this.items.push({
        dep: f.properties.dep,
        nombre: f.properties.departamento,
        nivelGeo,
        nivel: null,
        malla,
        bordes,
      });
    }
    this.setResumenes(resumenes);
  }

  /** Usa los conteos del snapshot para los departamentos cuyo geojson no trae nivel_max. */
  setResumenes(resumenes: readonly ResumenRiesgo[]): void {
    const porDep = new Map(resumenes.map((r) => [r.dep, r]));
    for (const d of this.items) {
      const r = porDep.get(d.dep);
      d.nivel = d.nivelGeo !== undefined ? d.nivelGeo : r ? nivelMaximo(r) : null;
      const tapa = this.matTapa.get(d.nivel ?? 'Sin dato')!;
      (d.malla.material as Material[])[0] = tapa;
    }
    this.aplicarAlturas();
  }

  setExtrusion(activa: boolean): void {
    this.extrusion = activa;
    this.aplicarAlturas();
  }

  private aplicarAlturas(): void {
    for (const d of this.items) d.malla.scale.z = alturaPorNivel(d.nivel, this.extrusion);
  }

  /** Altura de la tapa del departamento, o null si no está cargado. */
  alturaDe(dep: string | null): number | null {
    if (!dep) return null;
    const d = this.items.find((i) => i.dep === dep);
    return d ? alturaPorNivel(d.nivel, this.extrusion) : null;
  }

  nivelDe(dep: string | null): NivelRiesgo | null {
    if (!dep) return null;
    return this.items.find((i) => i.dep === dep)?.nivel ?? null;
  }

  /** Departamentos cargados (código y nombre), en el orden del geojson. */
  lista(): { dep: string; nombre: string; nivel: NivelRiesgo | null }[] {
    return this.items.map((d) => ({ dep: d.dep, nombre: d.nombre, nivel: d.nivel }));
  }

  private limpiar(): void {
    for (const d of this.items) {
      this.grupo.remove(d.malla);
      d.malla.geometry.dispose();
      d.bordes.geometry.dispose();
    }
    this.items = [];
  }

  dispose(): void {
    this.limpiar();
    this.grupo.removeFromParent();
    for (const m of this.matTapa.values()) m.dispose();
    this.matTapa.clear();
    this.matLados.dispose();
    this.matBordes.dispose();
  }
}
