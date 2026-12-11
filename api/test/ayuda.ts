import { exports } from "cloudflare:workers";

export const BASE = "https://api.prueba.example";

let contador = 0;

// Llama al Worker real. Cada llamada usa una IP distinta para que el límite de solicitudes
// de miniflare no interfiera entre pruebas (la prueba del 429 usa un enlace falso aparte).
export function pedir(ruta: string, init: RequestInit = {}): Promise<Response> {
  const cabeceras = new Headers(init.headers);
  if (!cabeceras.has("CF-Connecting-IP")) {
    contador += 1;
    cabeceras.set("CF-Connecting-IP", `198.51.${Math.floor(contador / 250) % 250}.${contador % 250}`);
  }
  return exports.default.fetch(new Request(BASE + ruta, { ...init, headers: cabeceras }));
}

export async function pedirJson<T = any>(ruta: string, init: RequestInit = {}): Promise<{ r: Response; cuerpo: T }> {
  const r = await pedir(ruta, init);
  const cuerpo = (await r.json()) as T;
  return { r, cuerpo };
}
