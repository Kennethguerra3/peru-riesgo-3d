// Tablas de PRUEBA con la forma del DataView de Power BI (mapeo de tabla). No son datos reales.
import type { Rol, VistaDatos } from '../src/datos';

export type FilaPrueba = Partial<Record<Rol, unknown>>;

const TODOS: Rol[] = ['id', 'fecha', 'latitud', 'longitud', 'magnitud', 'profundidad', 'lugar', 'departamento'];

/** Tabla con una columna por rol, en el orden pedido. Sin `departamento` salvo que alguna fila lo traiga. */
export function tabla(filas: FilaPrueba[], roles?: Rol[]): VistaDatos & { table: { rows: unknown[][] } } {
  const columnas =
    roles ?? TODOS.filter((r) => r !== 'departamento' || filas.some((f) => f.departamento !== undefined));
  return {
    table: {
      columns: columnas.map((r) => ({ displayName: r, roles: { [r]: true } })),
      rows: filas.map((f) => columnas.map((r) => f[r] ?? null)),
    },
  };
}

/** Sismos de prueba repartidos en una grilla sobre el Perú, con magnitudes de 3 a 7. */
export function filasSinteticas(cantidad: number, semilla = 1): FilaPrueba[] {
  return Array.from({ length: cantidad }, (_, i) => {
    const k = i + semilla * 7919;
    return {
      id: `prueba-${semilla}-${i}`,
      fecha: `2026-12-${String(1 + (k % 10)).padStart(2, '0')}T${String(k % 24).padStart(2, '0')}:00:00Z`,
      latitud: -3.5 - ((k * 37) % 1500) / 100,
      longitud: -81 + ((k * 53) % 1200) / 100,
      magnitud: 3 + ((k * 13) % 41) / 10,
      profundidad: (k * 17) % 300,
      lugar: `Lugar de prueba ${i}`,
    };
  });
}
