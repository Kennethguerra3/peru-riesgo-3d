import { describe, expect, it } from "vitest";
import { RAMA, REPOSITORIO, dispararFlujo, dispararTramo, flujosDelTramo } from "../src/disparador";
import worker from "../src/index";

// Sin red: `pedir` es un doble que guarda cada solicitud y responde con el estado indicado.
function pedidoFalso(estado = 204, estadoPorFlujo: Record<string, number> = {}) {
  const pedidos: { url: string; init: RequestInit }[] = [];
  const pedir = async (url: string, init: RequestInit) => {
    pedidos.push({ url, init });
    const flujo = Object.keys(estadoPorFlujo).find((f) => url.includes(`/${f}/`));
    return new Response(null, { status: flujo ? estadoPorFlujo[flujo] : estado });
  };
  return { pedidos, pedir };
}

const nombres = (momento: string) =>
  flujosDelTramo(new Date(momento)).map((d) => (d.inputs ? `${d.flujo}:${d.inputs.paso}` : d.flujo));

describe("flujosDelTramo replica los cron de .github/workflows", () => {
  it("cada tramo pide ETL sismos", () => {
    expect(nombres("2026-12-14T00:00:00Z")).toEqual(["etl-sismos.yml"]);
    expect(nombres("2026-12-14T03:45:00Z")).toEqual(["etl-sismos.yml"]);
  });

  it("cada 6 h a las :15 de 0, 6, 12 y 18 UTC (cron 17 */6)", () => {
    expect(nombres("2026-12-14T00:15:00Z")).toEqual(["etl-sismos.yml", "etl-cada6h.yml"]);
    expect(nombres("2026-12-14T12:15:00Z")).toEqual(["etl-sismos.yml", "etl-cada6h.yml"]);
    expect(nombres("2026-12-14T18:29:59Z")).toEqual(["etl-sismos.yml", "etl-cada6h.yml"]);
    expect(nombres("2026-12-14T18:30:00Z")).toEqual(["etl-sismos.yml"]);
  });

  it("ya no lanza etl-cada12h: S8 corre en la PC con SENAMHI", () => {
    expect(nombres("2026-12-14T02:15:00Z")).toEqual(["etl-sismos.yml"]);
    expect(nombres("2026-12-14T14:15:00Z")).toEqual(["etl-sismos.yml"]);
  });

  it("diario a las 14:30 UTC (cron 43 14) y respaldo a las 6:15 UTC (cron 29 6)", () => {
    expect(nombres("2026-12-14T14:30:00Z")).toEqual(["etl-sismos.yml", "etl-diario.yml"]);
    expect(nombres("2026-12-14T06:15:00Z")).toEqual(["etl-sismos.yml", "etl-cada6h.yml", "respaldo.yml"]);
  });

  it("semanal solo el lunes a las 15:45 UTC (cron 53 15 * * 1)", () => {
    // El 14/12/2026 es lunes; el 15/12 es martes.
    expect(nombres("2026-12-14T15:45:00Z")).toEqual(["etl-sismos.yml", "etl-semanal.yml"]);
    expect(nombres("2026-12-15T15:45:00Z")).toEqual(["etl-sismos.yml"]);
  });

  it("pronóstico: emite el 25 y evalúa el 8 a las 15:15 UTC", () => {
    expect(nombres("2026-12-25T15:15:00Z")).toEqual(["etl-sismos.yml", "pronostico-mensual.yml:emitir"]);
    expect(nombres("2027-01-08T15:15:00Z")).toEqual(["etl-sismos.yml", "pronostico-mensual.yml:evaluar"]);
    expect(nombres("2026-12-24T15:15:00Z")).toEqual(["etl-sismos.yml"]);
  });

  it("en un día completo cada flujo sale las veces de su cron", () => {
    const cuenta: Record<string, number> = {};
    for (let i = 0; i < 96; i++) {
      const momento = new Date(Date.UTC(2026, 11, 14, 0, i * 15));
      for (const d of flujosDelTramo(momento)) cuenta[d.flujo] = (cuenta[d.flujo] ?? 0) + 1;
    }
    expect(cuenta).toEqual({
      "etl-sismos.yml": 96, "etl-cada6h.yml": 4, "etl-diario.yml": 1,
      "etl-semanal.yml": 1, "respaldo.yml": 1,
    });
  });
});

describe("dispararFlujo", () => {
  it("hace POST a workflow_dispatch con la rama, los inputs y las cabeceras de GitHub", async () => {
    const { pedidos, pedir } = pedidoFalso(204);
    await dispararFlujo({ flujo: "pronostico-mensual.yml", inputs: { paso: "emitir" } }, "tok-prueba", pedir);
    expect(pedidos).toHaveLength(1);
    const { url, init } = pedidos[0]!;
    expect(url).toBe(`https://api.github.com/repos/${REPOSITORIO}/actions/workflows/pronostico-mensual.yml/dispatches`);
    expect(init.method).toBe("POST");
    const cabeceras = new Headers(init.headers);
    expect(cabeceras.get("Authorization")).toBe("Bearer tok-prueba");
    expect(cabeceras.get("Accept")).toBe("application/vnd.github+json");
    expect(cabeceras.get("X-GitHub-Api-Version")).toBe("2022-11-28");
    expect(cabeceras.get("User-Agent")).toBe("peru-riesgo-3d-disparador");
    expect(JSON.parse(String(init.body))).toEqual({ ref: RAMA, inputs: { paso: "emitir" } });
  });

  it("sin inputs manda solo la rama; acepta 200 además de 204", async () => {
    const { pedidos, pedir } = pedidoFalso(200);
    await dispararFlujo({ flujo: "etl-sismos.yml" }, "tok-prueba", pedir);
    expect(JSON.parse(String(pedidos[0]!.init.body))).toEqual({ ref: RAMA });
  });

  it("un rechazo de GitHub lanza un error con el flujo y el estado, sin el token", async () => {
    const { pedir } = pedidoFalso(403);
    const error = await dispararFlujo({ flujo: "etl-diario.yml" }, "tok-secreto", pedir).catch((e: Error) => e);
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toBe("GitHub rechazó etl-diario.yml con HTTP 403");
    expect((error as Error).message).not.toContain("tok-secreto");
  });
});

describe("dispararTramo", () => {
  it("sin token no pide nada", async () => {
    const { pedidos, pedir } = pedidoFalso();
    expect(await dispararTramo(new Date("2026-12-14T00:15:00Z"), undefined, pedir)).toEqual([]);
    expect(await dispararTramo(new Date("2026-12-14T00:15:00Z"), "", pedir)).toEqual([]);
    expect(pedidos).toHaveLength(0);
  });

  it("pide todos los flujos del tramo y devuelve sus nombres", async () => {
    const { pedidos, pedir } = pedidoFalso();
    const flujos = await dispararTramo(new Date("2026-12-25T15:15:00Z"), "tok", pedir);
    expect(flujos).toEqual(["etl-sismos.yml", "pronostico-mensual.yml (emitir)"]);
    expect(pedidos).toHaveLength(2);
  });

  it("si un flujo falla, los demás se piden igual y el tramo termina con error", async () => {
    const { pedidos, pedir } = pedidoFalso(204, { "etl-cada6h.yml": 500 });
    const error = await dispararTramo(new Date("2026-12-14T06:15:00Z"), "tok", pedir).catch((e: Error) => e);
    expect(pedidos).toHaveLength(3);
    expect((error as Error).message).toBe("Disparador: GitHub rechazó etl-cada6h.yml con HTTP 500");
  });
});

describe("manejador scheduled del Worker", () => {
  it("existe y sin token termina sin pedir nada", async () => {
    const pendientes: Promise<unknown>[] = [];
    const ctx = { waitUntil: (p: Promise<unknown>) => pendientes.push(p), passThroughOnException() {} } as unknown as ExecutionContext;
    const controlador = { cron: "*/15 * * * *", scheduledTime: Date.UTC(2026, 11, 14, 0, 15), type: "scheduled", noRetry() {} } as unknown as ScheduledController;
    expect(typeof worker.scheduled).toBe("function");
    await worker.scheduled!(controlador, {}, ctx);
    expect(pendientes).toHaveLength(1);
    await expect(pendientes[0]).resolves.toBeUndefined();
  });
});
