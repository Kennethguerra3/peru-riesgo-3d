// Entrada del Worker y enrutador. Solo lectura: GET, HEAD y OPTIONS.

import { consultarSalud, consultarSismos, consultarSnapshot } from "./consultas";
import {
  ErrorApi, TIPO_JSON, claveCache, conCors, condicional, respuestaConEtag, respuestaError, respuestaJson,
  respuestaOpciones, sinCuerpoSiHead,
} from "./respuestas";
import type { Env, Indice, Snapshot } from "./tipos";
import { nombreDepartamento, validarSismos } from "./validar";

export const VERSION = "2.0.0";

/** Lo que una ruta de datos necesita: la clave de caché y cómo producir la respuesta 200. */
interface Plan {
  clave: Request;
  producir: () => Promise<Response>;
}

type Ruta = (url: URL, env: Env, ahora: Date) => Plan;

// ---------------------------------------------------------------- health

async function salud(env: Env): Promise<Response> {
  const ahora_utc = new Date().toISOString();
  try {
    await consultarSalud(env.DB);
    return respuestaJson({ estado: "ok", version: VERSION, ahora_utc, bd: "ok" }, 200, "no-store");
  } catch {
    return respuestaJson({ estado: "error", version: VERSION, ahora_utc, bd: "error" }, 503, "no-store");
  }
}

// ---------------------------------------------------------------- snapshot

const rutaSnapshot: Ruta = (url, env, ahora) => ({
  clave: claveCache(url, {}),
  producir: async () => {
    const d = await consultarSnapshot(env.DB, ahora);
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

const rutaSismos: Ruta = (url, env, ahora) => {
  const f = validarSismos(url, ahora);
  return {
    clave: claveCache(url, {
      desde: f.desde, hasta: f.hasta, mag_min: f.mag_min, departamento: f.dep, zona: f.zona, limite: f.limite,
    }),
    producir: async () => {
      const { total, sismos } = await consultarSismos(env.DB, f);
      return respuestaConEtag(JSON.stringify({ total, limite: f.limite, sismos }), TIPO_JSON, 60);
    },
  };
};

// ---------------------------------------------------------------- enrutador

function buscarRuta(ruta: string): Ruta | null {
  if (ruta === "/api/v1/snapshot") return rutaSnapshot;
  if (ruta === "/api/v1/sismos") return rutaSismos;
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
  if (url.pathname === "/api/v1/health") return salud(env);

  const ruta = buscarRuta(url.pathname);
  if (!ruta) {
    if (await limiteSuperado(request, env)) return DEMASIADAS();
    return respuestaError(404, "Ruta no encontrada");
  }

  const plan = ruta(url, env, new Date());
  const cache = caches.default;
  const guardada = await cache.match(plan.clave);
  if (guardada) return guardada;

  if (await limiteSuperado(request, env)) return DEMASIADAS();

  let nueva: Response;
  try {
    nueva = await plan.producir();
  } catch (e) {
    if (e instanceof ErrorApi) throw e;
    console.error("Error al consultar D1", e);
    return respuestaError(503, "La base de datos no respondió");
  }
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
} satisfies ExportedHandler<Env>;
