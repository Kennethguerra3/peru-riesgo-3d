import { describe, expect, it } from "vitest";
import { pedir } from "./ayuda";

async function csv(nombre: string, consulta = ""): Promise<{ r: Response; texto: string; lineas: string[] }> {
  const r = await pedir(`/api/v1/tablas/${nombre}.csv${consulta}`);
  const texto = await r.text();
  return { r, texto, lineas: texto.split("\n") };
}

describe("GET /api/v1/tablas/{nombre}.csv", () => {
  it("sismos.csv: encabezado en el orden del esquema, filas y cabeceras de CSV", async () => {
    const { r, texto, lineas } = await csv("sismos");
    expect(r.status).toBe(200);
    expect(r.headers.get("Content-Type")).toBe("text/csv; charset=utf-8");
    expect(r.headers.get("Cache-Control")).toBe("public, max-age=300");
    expect(texto.charCodeAt(0)).not.toBe(0xfeff);
    expect(texto.endsWith("\n")).toBe(true);
    expect(texto).not.toContain("\r");
    expect(lineas[0]).toBe(
      "sismo_id,fecha_utc,fecha_lima,lat,lon,prof_km,mag,fuente_oficial,id_usgs,id_igp,id_catalogo,ubigeo," +
        "en_mar,zona_peru,nivel_alerta,url_fuente,actualizado_utc",
    );
    expect(lineas.filter((l) => l !== "")).toHaveLength(1 + 8);
    expect(lineas[1]!.startsWith("PRUEBA-2025A,2025-03-10T00:00:00Z,")).toBe(true);
  });

  it("escapa comas y comillas y deja los nulos vacíos", async () => {
    const { lineas } = await csv("sismos");
    const junin = lineas.find((l) => l.startsWith("PRUEBA-JUNIN,"))!;
    // id_usgs "us,0002", id_igp 'igp "0002"', id_catalogo nulo, url_fuente nula
    expect(junin).toContain(',USGS,"us,0002","igp ""0002""",,120101,0,1,Rojo,,');
  });

  it("neutraliza fórmulas en textos con una comilla simple y deja intactos los números negativos", async () => {
    const avisos = await csv("avisos_senamhi");
    const fila = avisos.lineas.find((l) => l.startsWith("2026,298,"))!;
    expect(fila).toContain(`,"'=HYPERLINK(""https://example.org/malicioso"",""clic"")",'-Rojo,`);
    expect(fila.endsWith(",'@https://example.org/aviso/298")).toBe(true);

    const sismos = await csv("sismos");
    expect(sismos.lineas[1]!.startsWith("PRUEBA-2025A,2025-03-10T00:00:00Z,2025-03-09T19:00:00-05:00,-12.5,-76.9,")).toBe(
      true,
    );
  });

  it("antepone la comilla también a tabulador y retorno de carro iniciales", async () => {
    const { aCsv } = await import("../src/respuestas");
    expect(aCsv([["a", "b", "c", "d"], ["\tx", "\rinicio", "+1", -3]])).toBe('a,b,c,d\n\'\tx,"\'\rinicio",\'+1,-3\n');
  });

  it("ignora la cadena de consulta", async () => {
    const a = await csv("nivel_riesgo");
    const b = await csv("nivel_riesgo", "?x=1&cualquier=cosa");
    expect(b.r.status).toBe(200);
    expect(b.texto).toBe(a.texto);
    expect(a.lineas.slice(0, 2)).toEqual(["nivel,orden,color", "Muy Bajo,1,#2e7d32"]);
  });

  it("avisos_ubigeo.csv expande el JSON de ubigeos", async () => {
    const { lineas } = await csv("avisos_ubigeo");
    expect(lineas).toEqual([
      "anio,nro_aviso,ubigeo",
      "2026,300,040101",
      "2026,301,120101",
      "2026,301,150101",
      "",
    ]);
  });

  it("avisos_senamhi.csv no incluye ubigeos_json", async () => {
    const { lineas } = await csv("avisos_senamhi");
    expect(lineas[0]).toBe("anio,nro_aviso,titulo,nivel,inicio_utc,fin_utc,url");
    expect(lineas.find((l) => l.startsWith("2026,302,"))).toContain('"Aviso sin fin, reciente"');
  });

  it("dengue_hist_departamento.csv agrupa por departamento", async () => {
    const { lineas } = await csv("dengue_hist_departamento");
    expect(lineas).toEqual(["anio,semana,dep,casos", "2024,10,12,2", "2024,10,15,7", "2024,11,15,1", ""]);
  });

  it("salud.csv une el nombre de la fuente y etl_runs.csv deja solo los últimos 30 días", async () => {
    const salud = await csv("salud");
    expect(salud.lineas[0]).toBe(
      "fuente,nombre,ultimo_intento_utc,ultimo_exito_utc,estado,fecha_ultimo_dato_utc,desactualizada",
    );
    expect(salud.lineas[1]).toContain("S1,Fuente de prueba uno,");
    const runs = await csv("etl_runs");
    expect(runs.lineas.filter((l) => l !== "")).toHaveLength(3);
    expect(runs.texto).toContain("run-prueba-reciente");
    expect(runs.texto).not.toContain("run-prueba-antigua");
  });

  it("etl_runs.csv oculta claves, tokens y credenciales del campo error", async () => {
    const { texto } = await csv("etl_runs");
    const fila = texto.split("\n").find((l) => l.startsWith("run-prueba-con-error,"))!;
    expect(fila).toContain("?lat=-12&APPID=***&Token=***");
    expect(fila).toContain("Bearer ***");
    expect(fila).not.toMatch(/falso123|falso456|falso\.789|cfat_PRUEBA/);
  });

  it("ocultarSecretos cubre todos los parámetros sin distinguir mayúsculas", async () => {
    const { ocultarSecretos } = await import("../src/respuestas");
    const entrada =
      "https://x.example/a?key=1&appid=2&ApiKey=3&api_key=4&token=5&access_token=6&PASSWORD=7&clave=8&usuario=9&lat=10";
    expect(ocultarSecretos(entrada)).toBe(
      "https://x.example/a?key=***&appid=***&ApiKey=***&api_key=***&token=***&access_token=***&PASSWORD=***" +
        "&clave=***&usuario=***&lat=10",
    );
    expect(ocultarSecretos("authorization: bearer abc.def-ghi")).toBe("authorization: bearer ***");
    expect(ocultarSecretos("token cfat_abc123XYZ fin")).toBe("token *** fin");
    expect(ocultarSecretos("monkey=1&tokens=2")).toBe("monkey=1&tokens=2");
  });

  it.each([
    "sismos", "ubigeo", "nivel_alerta", "nivel_riesgo", "fuente", "clima_enso", "estado_enfen", "avisos_senamhi",
    "avisos_ubigeo", "pronostico_lluvia", "dengue_diario", "dengue_hist_departamento", "escenarios_riesgo",
    "tsm_dhn", "salud", "etl_runs",
  ])("%s.csv responde 200", async (nombre) => {
    const { r, lineas } = await csv(nombre);
    expect(r.status).toBe(200);
    expect(lineas[0]!.length).toBeGreaterThan(0);
  });

  it("un nombre fuera de la lista da 404", async () => {
    const r = await pedir("/api/v1/tablas/usuarios.csv");
    expect(r.status).toBe(404);
    expect(((await r.json()) as { error: string }).error).toBeTruthy();
  });
});
