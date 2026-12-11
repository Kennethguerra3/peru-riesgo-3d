/** Los 25 departamentos (código INEI de 2 dígitos) con su nombre con tildes. */
export const DEPARTAMENTOS: readonly { dep: string; nombre: string }[] = [
  { dep: '01', nombre: 'Amazonas' },
  { dep: '02', nombre: 'Áncash' },
  { dep: '03', nombre: 'Apurímac' },
  { dep: '04', nombre: 'Arequipa' },
  { dep: '05', nombre: 'Ayacucho' },
  { dep: '06', nombre: 'Cajamarca' },
  { dep: '07', nombre: 'Callao' },
  { dep: '08', nombre: 'Cusco' },
  { dep: '09', nombre: 'Huancavelica' },
  { dep: '10', nombre: 'Huánuco' },
  { dep: '11', nombre: 'Ica' },
  { dep: '12', nombre: 'Junín' },
  { dep: '13', nombre: 'La Libertad' },
  { dep: '14', nombre: 'Lambayeque' },
  { dep: '15', nombre: 'Lima' },
  { dep: '16', nombre: 'Loreto' },
  { dep: '17', nombre: 'Madre de Dios' },
  { dep: '18', nombre: 'Moquegua' },
  { dep: '19', nombre: 'Pasco' },
  { dep: '20', nombre: 'Piura' },
  { dep: '21', nombre: 'Puno' },
  { dep: '22', nombre: 'San Martín' },
  { dep: '23', nombre: 'Tacna' },
  { dep: '24', nombre: 'Tumbes' },
  { dep: '25', nombre: 'Ucayali' },
];

const POR_CODIGO = new Map(DEPARTAMENTOS.map((d) => [d.dep, d.nombre]));

export function nombreDepartamento(dep: string | null | undefined): string | null {
  return dep ? (POR_CODIGO.get(dep) ?? null) : null;
}

/**
 * Enlaces públicos de cada fuente (los mismos de dim_fuente en el ETL).
 * `sourceHealth` trae el nombre pero no el enlace.
 */
export const ENLACES_FUENTES: Readonly<Record<string, string>> = {
  S1: 'https://earthquake.usgs.gov/fdsnws/event/1',
  S2: 'https://ultimosismo.igp.gob.pe/ultimo-sismo/sismos-reportados',
  S4b: 'https://sigrid.cenepred.gob.pe/sigridv3/documento/biblioteca',
  S5: 'https://sigrid.cenepred.gob.pe/sigridv3/documento/21520/descargar',
  S6: 'http://met.igp.gob.pe/datos/ICEN.txt',
  S7: 'https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt',
  S8: 'https://www.senamhi.gob.pe/?p=fenomeno-el-nino',
  S12: 'https://www.weatherapi.com/',
  S13: 'https://www.senamhi.gob.pe/?p=aviso-meteorologico',
  S14: 'https://openweathermap.org',
  S15: 'https://app7.dge.gob.pe/maps2/sala_diaria_dengue.html',
  S16: 'https://www.naylamp.dhn.mil.pe/monitoreo/',
};

/** Nombres legibles de las entradas internas de `source_health` que no tienen ficha en dim_fuente. */
const NOMBRES_INTERNOS: Readonly<Record<string, string>> = {
  SISMOS: 'Sismos unificados (USGS + IGP)',
  ESQUEMA: 'Esquema de la base',
  dengue_hist: 'Dengue histórico',
};

/** Nombre que se muestra de una fuente: el de dim_fuente, el interno o, si no hay, su código. */
export function nombreFuente(f: { fuente: string; nombre?: string | null }): string {
  return f.nombre ?? NOMBRES_INTERNOS[f.fuente] ?? f.fuente;
}
