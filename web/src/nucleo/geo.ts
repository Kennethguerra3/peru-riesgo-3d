import { Path, Shape, Vector2, Vector3 } from 'three';
import type { Anillo, FeatureDepartamento, GeometriaMultiPoligono, GeometriaPoligono } from './tipos';

/** Centro de la proyección: el centro aproximado del Perú. */
export const CENTRO_LAT = -9.19;
export const CENTRO_LON = -75.015;

const KM_POR_GRADO_LON = Math.cos((CENTRO_LAT * Math.PI) / 180) * 111.32;
const KM_POR_GRADO_LAT = 110.57;
/** 1 unidad de la escena = 10 km. */
const KM_POR_UNIDAD = 10;
/** Exageración vertical de la profundidad. */
const EXAGERACION_PROFUNDIDAD = 0.5;

export function lonAX(lon: number): number {
  return ((lon - CENTRO_LON) * KM_POR_GRADO_LON) / KM_POR_UNIDAD;
}

export function latAZ(lat: number): number {
  return -((lat - CENTRO_LAT) * KM_POR_GRADO_LAT) / KM_POR_UNIDAD;
}

/**
 * Proyección equirectangular centrada en (-9.19, -75.015) sobre el plano XZ.
 * Norte hacia −Z, este hacia +X, `y = alt`.
 */
export function latLonToVector3(lat: number, lon: number, alt = 0, destino = new Vector3()): Vector3 {
  return destino.set(lonAX(lon), alt, latAZ(lat));
}

/** Profundidad en km a coordenada y (negativa). */
export function profundidadAY(profKm: number): number {
  return (-profKm / KM_POR_UNIDAD) * EXAGERACION_PROFUNDIDAD;
}

/**
 * Punto de un anillo en las coordenadas 2D de una forma: (x, −z).
 * Al extruir sobre +Z local y rotar la malla −90° en X, la forma queda en el plano XZ.
 */
function puntosDeAnillo(anillo: Anillo): Vector2[] {
  const puntos: Vector2[] = [];
  for (const p of anillo) {
    const lon = p[0];
    const lat = p[1];
    if (lon === undefined || lat === undefined) continue;
    puntos.push(new Vector2(lonAX(lon), -latAZ(lat)));
  }
  // Sin puntos repetidos seguidos; GeoJSON cierra el anillo repitiendo el primero y Shape no lo necesita.
  const limpios: Vector2[] = [];
  for (const p of puntos) {
    const previo = limpios[limpios.length - 1];
    if (!previo || !previo.equals(p)) limpios.push(p);
  }
  const primero = limpios[0];
  const ultimo = limpios[limpios.length - 1];
  if (limpios.length > 1 && primero && ultimo && primero.equals(ultimo)) limpios.pop();
  return limpios;
}

function areaAbsoluta(puntos: Vector2[]): number {
  let a = 0;
  for (let i = 0; i < puntos.length; i++) {
    const p = puntos[i]!;
    const q = puntos[(i + 1) % puntos.length]!;
    a += p.x * q.y - q.x * p.y;
  }
  return Math.abs(a / 2);
}

/** Un anillo útil tiene al menos 3 puntos distintos y área (la simplificación deja anillos planos). */
function anilloValido(puntos: Vector2[]): boolean {
  return puntos.length >= 3 && areaAbsoluta(puntos) > 1e-6;
}

function formaDePoligono(anillos: Anillo[]): Shape | null {
  const [exterior, ...huecos] = anillos;
  if (!exterior) return null;
  const puntos = puntosDeAnillo(exterior);
  if (!anilloValido(puntos)) return null;
  const forma = new Shape(puntos);
  for (const h of huecos) {
    const ph = puntosDeAnillo(h);
    if (anilloValido(ph)) forma.holes.push(new Path(ph));
  }
  return forma;
}

/** Una forma por polígono (Polygon o MultiPolygon), con sus huecos. */
export function geojsonAFormas(
  entrada: FeatureDepartamento | GeometriaPoligono | GeometriaMultiPoligono | null,
): Shape[] {
  const geometria = entrada && 'geometry' in entrada ? entrada.geometry : entrada;
  if (!geometria) return [];
  const poligonos = geometria.type === 'Polygon' ? [geometria.coordinates] : geometria.coordinates;
  const formas: Shape[] = [];
  for (const p of poligonos) {
    const f = formaDePoligono(p);
    if (f) formas.push(f);
  }
  return formas;
}
