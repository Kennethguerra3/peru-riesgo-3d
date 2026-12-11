import { consultarSalud } from "./consultas";
import { respuestaJson } from "./respuestas";
import type { Env } from "./tipos";

export const VERSION = "2.0.0";

async function salud(env: Env): Promise<Response> {
  const ahora_utc = new Date().toISOString();
  try {
    await consultarSalud(env.DB);
    return respuestaJson({ estado: "ok", version: VERSION, ahora_utc, bd: "ok" }, 200, "no-store");
  } catch {
    return respuestaJson({ estado: "error", version: VERSION, ahora_utc, bd: "error" }, 503, "no-store");
  }
}

export default {
  async fetch(request: Request, env: Env, _ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/api/v1/health") return salud(env);
    return new Response("Pendiente", { status: 501 });
  },
} satisfies ExportedHandler<Env>;
