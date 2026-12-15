// Disparador de los flujos del ETL en GitHub Actions.
//
// GitHub retrasa o se salta las ejecuciones programadas: entre el 13 y el 14/12/2026 «ETL sismos», con un
// cron de cada 15 min, corrió 3 veces en unas 29 horas. El cron del Worker (`*/15 * * * *` en wrangler.jsonc)
// pide cada flujo con `workflow_dispatch`, que GitHub atiende al momento. Los cron de GitHub quedan como
// respaldo: si los dos disparan, la segunda corrida no cambia nada (el ETL escribe solo lo nuevo o cambiado,
// la emisión del pronóstico no se repite y la evaluación tiene clave única).
//
// El token es un secreto del Worker (`npx wrangler secret put GITHUB_DISPATCH_TOKEN`): un token de acceso
// personal de grano fino, solo para este repositorio y con el permiso «Actions: lectura y escritura».

export const REPOSITORIO = "Kennethguerra3/peru-riesgo-3d";
export const RAMA = "master";
const API_GITHUB = "https://api.github.com";
const AGENTE = "peru-riesgo-3d-disparador";

export interface Disparo {
  flujo: string;
  inputs?: Record<string, string>;
}

/**
 * Flujos que tocan en el tramo de 15 min que contiene `momento` (UTC). Replica los cron de
 * .github/workflows: el minuto de cada cron cae dentro del tramo (17 → tramo :15, 43 → :30, 53 → :45).
 */
export function flujosDelTramo(momento: Date): Disparo[] {
  const tramo = Math.floor(momento.getUTCMinutes() / 15) * 15;
  const hora = momento.getUTCHours();
  const dia = momento.getUTCDate();
  const diaSemana = momento.getUTCDay();
  const flujos: Disparo[] = [{ flujo: "etl-sismos.yml" }]; // 7,22,37,52 * * * *
  if (tramo === 15 && hora % 6 === 0) flujos.push({ flujo: "etl-cada6h.yml" }); // 17 */6 * * *
  if (tramo === 30 && hora === 14) flujos.push({ flujo: "etl-diario.yml" }); // 43 14 * * *
  if (tramo === 45 && hora === 15 && diaSemana === 1) flujos.push({ flujo: "etl-semanal.yml" }); // 53 15 * * 1
  if (tramo === 15 && hora === 6) flujos.push({ flujo: "respaldo.yml" }); // 29 6 * * *
  if (tramo === 15 && hora === 15 && dia === 25) {
    flujos.push({ flujo: "pronostico-mensual.yml", inputs: { paso: "emitir" } }); // 17 15 25 * *
  }
  if (tramo === 15 && hora === 15 && dia === 8) {
    flujos.push({ flujo: "pronostico-mensual.yml", inputs: { paso: "evaluar" } }); // 17 15 8 * *
  }
  return flujos;
}

type Pedir = (url: string, init: RequestInit) => Promise<Response>;

/** Pide un flujo por `workflow_dispatch`. Lanza un error con el flujo y el estado HTTP si GitHub no lo acepta. */
export async function dispararFlujo(disparo: Disparo, token: string, pedir: Pedir = fetch): Promise<void> {
  const url = `${API_GITHUB}/repos/${REPOSITORIO}/actions/workflows/${disparo.flujo}/dispatches`;
  const cuerpo: { ref: string; inputs?: Record<string, string> } = { ref: RAMA };
  if (disparo.inputs) cuerpo.inputs = disparo.inputs;
  const respuesta = await pedir(url, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      "User-Agent": AGENTE,
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify(cuerpo),
  });
  if (!respuesta.ok) {
    // Solo el estado: el cuerpo de GitHub no trae el token, pero no hace falta guardarlo en los registros.
    throw new Error(`GitHub rechazó ${disparo.flujo} con HTTP ${respuesta.status}`);
  }
}

/**
 * Pide todos los flujos del tramo. Sin token no hace nada (avisa en el registro). Si alguno falla, lanza un
 * error con todos los fallos, para que el evento quede como fallido en el historial del cron de Cloudflare.
 */
export async function dispararTramo(momento: Date, token: string | undefined, pedir: Pedir = fetch): Promise<string[]> {
  if (!token) {
    console.warn("Disparador: falta el secreto GITHUB_DISPATCH_TOKEN; no se pidió ningún flujo");
    return [];
  }
  const flujos = flujosDelTramo(momento);
  const resultados = await Promise.allSettled(flujos.map((d) => dispararFlujo(d, token, pedir)));
  const fallos = resultados.flatMap((r) => (r.status === "rejected" ? [String((r.reason as Error)?.message ?? r.reason)] : []));
  if (fallos.length > 0) throw new Error(`Disparador: ${fallos.join("; ")}`);
  return flujos.map((d) => (d.inputs?.paso ? `${d.flujo} (${d.inputs.paso})` : d.flujo));
}
