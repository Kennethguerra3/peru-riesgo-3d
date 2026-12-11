import type { FeatureCollection, Snapshot } from '../nucleo/tipos';

type Objeto = Record<string, unknown>;

function esObjeto(x: unknown): x is Objeto {
  return typeof x === 'object' && x !== null && !Array.isArray(x);
}

const esNumero = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x);
const numeroONulo = (x: unknown) => x === null || x === undefined || esNumero(x);
const textoONulo = (x: unknown) => x === null || x === undefined || typeof x === 'string';

function esSismo(x: unknown): boolean {
  return (
    esObjeto(x) &&
    typeof x.id === 'string' &&
    typeof x.fecha_utc === 'string' &&
    esNumero(x.lat) &&
    esNumero(x.lon) &&
    numeroONulo(x.mag) &&
    numeroONulo(x.prof_km) &&
    numeroONulo(x.en_mar) &&
    textoONulo(x.ubigeo) &&
    textoONulo(x.nivel_alerta) &&
    textoONulo(x.fecha_lima)
  );
}

function arregloDe(x: unknown, cada: (e: unknown) => boolean): boolean {
  return Array.isArray(x) && x.every(cada);
}

/** Forma mínima de /api/v1/snapshot para dibujar sin datos a medias. */
export function esSnapshot(x: unknown): x is Snapshot {
  return (
    esObjeto(x) &&
    arregloDe(x.sismos, esSismo) &&
    (x.ultimoSismo === null || esSismo(x.ultimoSismo)) &&
    esObjeto(x.enso) &&
    (x.enfen === null || esObjeto(x.enfen)) &&
    Array.isArray(x.avisos) &&
    arregloDe(x.riesgos, (r) => esObjeto(r) && typeof r.dep === 'string') &&
    arregloDe(x.nivelesAlerta, (n) => esObjeto(n) && typeof n.nivel === 'string') &&
    arregloDe(x.sourceHealth, (s) => esObjeto(s) && typeof s.fuente === 'string') &&
    textoONulo(x.lastUpdated)
  );
}

/** Forma mínima de /api/v1/riesgos.geojson. */
export function esColeccionDepartamentos(x: unknown): x is FeatureCollection {
  return (
    esObjeto(x) &&
    x.type === 'FeatureCollection' &&
    arregloDe(
      x.features,
      (f) => esObjeto(f) && esObjeto(f.properties) && typeof f.properties.dep === 'string' && (f.geometry === null || esObjeto(f.geometry)),
    )
  );
}
