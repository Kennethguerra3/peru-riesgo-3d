// Entrada del Worker y enrutador. Solo lectura: GET, HEAD y OPTIONS.

import { type BaseDatos, abrirBaseDatos } from "./bd";
import { cacheMemoria } from "./cache-memoria";
import { atenderClima } from "./clima";
import {
  type ConsultaTabla, TABLAS, consultarConteoRiesgos, consultarHistoriaSismos, consultarSalud, consultarSismos,
  consultarSnapshot, consultarTabla,
} from "./consultas";
import departamentos from "./datos/departamentos.json";
import { dispararTramo } from "./disparador";
import { DOCUMENTO_OPENAPI, VERSION } from "./openapi";
import { consultarEvaluacionesPronostico, consultarPronosticoVigente } from "./pronosticos";
import {
  ErrorApi, TIPO_CSV, TIPO_GEOJSON, TIPO_JSON, aCsv, claveCache, conCors, condicional, respuestaConEtag, respuestaError, respuestaJson,
  respuestaOpciones, sinCuerpoSiHead,
} from "./respuestas";
import type { ClaveNivel, Env, Indice, NivelRiesgo, Snapshot } from "./tipos";
import {
  CLAVES_NIVEL, nombreDepartamento, validarEvaluaciones, validarHistoria, validarRiesgos, validarSismos,
} from "./validar";


/** Lo que una ruta de datos necesita: la clave de caché y cómo producir la respuesta 200. */
interface Plan {
  clave: Request;
  producir: () => Promise<Response>;
}

type Ruta = (url: URL, bd: BaseDatos, ahora: Date) => Plan;

// ---------------------------------------------------------------- health

async function salud(bd: BaseDatos): Promise<Response> {
  const ahora_utc = new Date().toISOString();
  try {
    await consultarSalud(bd);
    return respuestaJson({ estado: "ok", version: VERSION, ahora_utc, bd: "ok" }, 200, "no-store");
  } catch {
    return respuestaJson({ estado: "error", version: VERSION, ahora_utc, bd: "error" }, 503, "no-store");
  }
}

// ---------------------------------------------------------------- snapshot

const rutaSnapshot: Ruta = (url, bd, ahora) => ({
  clave: claveCache(url, {}),
  producir: async () => {
    const d = await consultarSnapshot(bd, ahora);
    const indice = (nombre: string, posicion: number): Indice | null => {
      const fila = d.enso.filter((e) => e.indice === nombre)[posicion];
      return fila ? { anio: fila.anio, periodo: fila.periodo, mes: fila.mes, valor: fila.valor } : null;
    };
    const exitos = d.sourceHealth.map((h) => h.ultimo_exito_utc).filter((v): v is string => !!v).sort();
    const cuerpo: Snapshot = {
      sismos: d.sismos,
      ultimoSismo: d.ultimoSismo,
      enso: { icen: indice("ICEN", 0), icenAnterior: indice("ICEN", 1), roni: indice("RONI", 0), rnino34: indice("RNINO34", 0) },
      enfen: d.enfen,
      avisos: d.avisos,
      riesgos: d.riesgos.map((r) => ({
        dep: r.dep, departamento: nombreDepartamento(r.dep), muy_alto: r.muy_alto, alto: r.alto,
        medio: r.medio, bajo: r.bajo, muy_bajo: r.muy_bajo, total: r.total,
      })),
      dengue: d.dengue,
      nivelesAlerta: d.nivelesAlerta,
      lastUpdated: exitos.at(-1) ?? null,
      sourceHealth: d.sourceHealth,
      mock: false,
    };
    return respuestaConEtag(JSON.stringify(cuerpo), TIPO_JSON, 60);
  },
});

// ---------------------------------------------------------------- sismos

const rutaSismos: Ruta = (url, bd, ahora) => {
  const f = validarSismos(url, ahora);
  return {
    clave: claveCache(url, {
      desde: f.desde, hasta: f.hasta, mag_min: f.mag_min, departamento: f.dep, zona: f.zona, limite: f.limite,
    }),
    producir: async () => {
      const { total, sismos } = await consultarSismos(bd, f);
      return respuestaConEtag(JSON.stringify({ total, limite: f.limite, sismos }), TIPO_JSON, 60);
    },
  };
};

// ---------------------------------------------------------------- sismos/historia

/** Todo el catálogo por columnas para el modo "por año"; cambia poco, se guarda una hora. */
const rutaHistoria: Ruta = (url, bd) => {
  const f = validarHistoria(url);
  return {
    clave: claveCache(url, { mag_min: f.mag_min }),
    producir: async () => {
      const historia = await consultarHistoriaSismos(bd, f.mag_min);
      return respuestaConEtag(JSON.stringify(historia), TIPO_JSON, 3600);
    },
  };
};

// ---------------------------------------------------------------- sismos/pronosticos

/**
 * Pronóstico mensual vigente del modelo mostrado (campeón o, si no hay, referencia). Como el snapshot, se ignora
 * la cadena de consulta. La emisión vigente depende de la hora: al cambiar de mes puede tardar hasta una hora.
 */
const rutaPronosticoVigente: Ruta = (url, bd, ahora) => ({
  clave: claveCache(url, {}),
  producir: async () => {
    const vigente = await consultarPronosticoVigente(bd, ahora);
    return respuestaConEtag(JSON.stringify(vigente), TIPO_JSON, 3600);
  },
});

/** Ventanas ya evaluadas y su resumen; cambian una vez al mes, se guardan una hora. */
const rutaEvaluacionesPronostico: Ruta = (url, bd) => {
  const f = validarEvaluaciones(url);
  return {
    clave: claveCache(url, { desde: f.desde }),
    producir: async () => {
      const evaluaciones = await consultarEvaluacionesPronostico(bd, f.desde);
      return respuestaConEtag(JSON.stringify(evaluaciones), TIPO_JSON, 3600);
    },
  };
};

// ---------------------------------------------------------------- riesgos.geojson

const ETIQUETA_NIVEL: Record<ClaveNivel, NivelRiesgo> = {
  muy_alto: "Muy Alto", alto: "Alto", medio: "Medio", bajo: "Bajo", muy_bajo: "Muy Bajo",
};

const rutaRiesgos: Ruta = (url, bd) => {
  const f = validarRiesgos(url);
  return {
    clave: claveCache(url, { departamento: f.dep, nivel: f.nivel }),
    producir: async () => {
      const conteos = new Map((await consultarConteoRiesgos(bd)).map((c) => [c.dep, c]));
      const features = departamentos.features
        .map((feature) => {
          const { dep, departamento } = feature.properties as { dep: string; departamento: string };
          const c = conteos.get(dep);
          const n = (clave: ClaveNivel): number => Number(c?.[clave] ?? 0);
          const nivelMax = CLAVES_NIVEL.find((clave) => n(clave) > 0);
          return {
            type: "Feature" as const,
            properties: {
              dep, departamento, muy_alto: n("muy_alto"), alto: n("alto"), medio: n("medio"), bajo: n("bajo"),
              muy_bajo: n("muy_bajo"), total: Number(c?.total ?? 0),
              nivel_max: nivelMax ? ETIQUETA_NIVEL[nivelMax] : null,
            },
            geometry: feature.geometry,
          };
        })
        .filter((x) => f.dep === null || x.properties.dep === f.dep)
        .filter((x) => f.nivel === null || x.properties[f.nivel] > 0);
      return respuestaConEtag(JSON.stringify({ type: "FeatureCollection", features }), TIPO_GEOJSON, 3600);
    },
  };
};

// ---------------------------------------------------------------- tablas CSV

function rutaTabla(consulta: ConsultaTabla): Ruta {
  // Se ignora la cadena de consulta: la clave de caché es solo la ruta.
  return (url, bd, ahora) => ({
    clave: claveCache(url, {}),
    producir: async () => {
      const filas = await consultarTabla(bd, consulta, ahora);
      return respuestaConEtag(aCsv(filas), TIPO_CSV, consulta.maxAge);
    },
  });
}

// ---------------------------------------------------------------- enrutador

const RUTA_TABLA = /^\/api\/v1\/tablas\/([a-z0-9_]+)\.csv$/;

const rutaOpenapi: Ruta = (url) => ({
  clave: claveCache(url, {}),
  producir: () => respuestaConEtag(JSON.stringify(DOCUMENTO_OPENAPI), TIPO_JSON, 3600),
});

function buscarRuta(ruta: string): Ruta | null {
  if (ruta === "/api/v1/openapi.json") return rutaOpenapi;
  if (ruta === "/api/v1/snapshot") return rutaSnapshot;
  if (ruta === "/api/v1/sismos") return rutaSismos;
  if (ruta === "/api/v1/sismos/historia") return rutaHistoria;
  if (ruta === "/api/v1/sismos/pronosticos/vigente") return rutaPronosticoVigente;
  if (ruta === "/api/v1/sismos/pronosticos/evaluaciones") return rutaEvaluacionesPronostico;
  if (ruta === "/api/v1/riesgos.geojson") return rutaRiesgos;
  const tabla = RUTA_TABLA.exec(ruta)?.[1];
  if (tabla !== undefined && Object.hasOwn(TABLAS, tabla)) return rutaTabla(TABLAS[tabla]!);
  return null;
}

async function limiteSuperado(request: Request, env: Env): Promise<boolean> {
  if (!env.LIMITE) return false;
  const key = request.headers.get("CF-Connecting-IP") ?? "anonimo";
  const { success } = await env.LIMITE.limit({ key });
  return !success;
}

const DEMASIADAS = () =>
  respuestaError(429, "Demasiadas solicitudes; espera un minuto", { "Retry-After": "60" });

async function atenderApi(request: Request, env: Env, ctx: ExecutionContext, url: URL): Promise<Response> {
  // La base no se conecta hasta la primera consulta: un acierto de caché no abre conexión.
  // Al terminar la petición se cierra (con PostgreSQL, un cliente por petición; en D1 no hace nada).
  const bd = abrirBaseDatos(env);
  try {
    return await atenderConBase(request, env, ctx, url, bd);
  } finally {
    ctx.waitUntil(bd.cerrar());
  }
}

async function atenderConBase(
  request: Request, env: Env, ctx: ExecutionContext, url: URL, bd: BaseDatos,
): Promise<Response> {
  if (url.pathname === "/api/v1/health") return salud(bd);
  // El clima no usa la base: viene de Open-Meteo y se guarda 15 min (memoria y KV).
  if (url.pathname === "/api/v1/clima") {
    return atenderClima(url, env, ctx, { fetch: (u, i) => fetch(u, i), limiteSuperado: () => limiteSuperado(request, env) });
  }

  const ruta = buscarRuta(url.pathname);
  if (!ruta) {
    if (await limiteSuperado(request, env)) return DEMASIADAS();
    return respuestaError(404, "Ruta no encontrada");
  }

  const plan = ruta(url, bd, new Date());

  // Primer nivel: memoria del isolate (funciona también en *.workers.dev). Un acierto no gasta cupo.
  const enMemoria = cacheMemoria.obtener(plan.clave.url);
  if (enMemoria) return enMemoria;

  // Segundo nivel: caches.default (solo guarda con un dominio propio). Tampoco gasta cupo.
  const cache = caches.default;
  const guardada = await cache.match(plan.clave);
  if (guardada) return guardada;

  if (await limiteSuperado(request, env)) return DEMASIADAS();

  let nueva: Response;
  try {
    nueva = await plan.producir();
  } catch (e) {
    if (e instanceof ErrorApi) throw e;
    console.error("Error al consultar la base", e);
    return respuestaError(503, "La base de datos no respondió");
  }
  await cacheMemoria.guardar(plan.clave.url, nueva.clone());
  ctx.waitUntil(cache.put(plan.clave, nueva.clone()));
  return nueva;
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/")) {
      if (env.ASSETS) return env.ASSETS.fetch(request);
      return respuestaError(404, "Ruta no encontrada");
    }

    if (request.method === "OPTIONS") return respuestaOpciones(request, env);
    if (request.method !== "GET" && request.method !== "HEAD") {
      return conCors(request, env, respuestaError(405, "Método no permitido; use GET", { Allow: "GET, HEAD, OPTIONS" }));
    }

    let respuesta: Response;
    try {
      respuesta = await atenderApi(request, env, ctx, url);
    } catch (e) {
      if (e instanceof ErrorApi) {
        respuesta = respuestaError(e.estado, e.message, e.cabeceras);
      } else {
        console.error("Error inesperado", e);
        respuesta = respuestaError(500, "Error interno");
      }
    }
    return sinCuerpoSiHead(request, conCors(request, env, condicional(request, respuesta)));
  },

  // Cron del Worker: pide a GitHub los flujos del ETL que tocan en este tramo de 15 min (src/disparador.ts).
  async scheduled(controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(
      dispararTramo(new Date(controller.scheduledTime), env.GITHUB_DISPATCH_TOKEN).then((flujos) => {
        if (flujos.length > 0) console.log(`Disparador: ${flujos.join(", ")}`);
      }),
    );
  },
} satisfies ExportedHandler<Env>;
