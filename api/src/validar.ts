// Validación de parámetros y nombres de departamento.

import departamentos from "./datos/departamentos.json";
import { ErrorApi } from "./respuestas";
import type { ClaveNivel, FiltroRiesgos, FiltroSismos } from "./tipos";

interface PropiedadesDepartamento {
  dep: string;
  departamento: string;
}

/** Quita tildes, pasa a mayúsculas y junta espacios: "Junín" -> "JUNIN". */
export function normalizarNombre(texto: string): string {
  return texto
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toUpperCase()
    .trim()
    .replace(/\s+/g, " ");
}

const CODIGO_POR_NOMBRE = new Map<string, string>();
const NOMBRE_POR_CODIGO = new Map<string, string>();
for (const f of departamentos.features) {
  const p = f.properties as PropiedadesDepartamento;
  CODIGO_POR_NOMBRE.set(normalizarNombre(p.departamento), p.dep);
  NOMBRE_POR_CODIGO.set(p.dep, p.departamento);
}

export function nombreDepartamento(dep: string): string | null {
  return NOMBRE_POR_CODIGO.get(dep) ?? null;
}

function invalido(parametro: string, detalle: string): ErrorApi {
  return new ErrorApi(400, `Parámetro inválido: ${parametro} (${detalle})`);
}

/** Lee la cadena de consulta: rechaza parámetros desconocidos o repetidos. */
function leerParametros(url: URL, permitidos: readonly string[]): Map<string, string> {
  const valores = new Map<string, string>();
  for (const [nombre, valor] of url.searchParams) {
    if (!permitidos.includes(nombre)) {
      throw new ErrorApi(400, `Parámetro desconocido: ${nombre}. Permitidos: ${permitidos.join(", ")}`);
    }
    if (valores.has(nombre)) throw invalido(nombre, "aparece más de una vez");
    valores.set(nombre, valor);
  }
  return valores;
}

/** Código de 2 dígitos ("15") o nombre sin distinguir mayúsculas ni tildes ("Lima", "JUNÍN"). */
export function resolverDepartamento(valor: string, parametro = "departamento"): string {
  const limpio = valor.trim();
  if (/^\d{2}$/.test(limpio)) {
    if (!NOMBRE_POR_CODIGO.has(limpio)) throw invalido(parametro, `código desconocido "${limpio}"`);
    return limpio;
  }
  const codigo = CODIGO_POR_NOMBRE.get(normalizarNombre(limpio));
  if (!codigo) throw invalido(parametro, `departamento desconocido "${limpio}"`);
  return codigo;
}

const ANIO_MIN = 1900;
const ANIO_MAX = 2100;

function fechaValida(valor: string, parametro: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(valor);
  if (!m) throw invalido(parametro, "use el formato AAAA-MM-DD");
  const anio = Number(m[1]);
  if (anio < ANIO_MIN || anio > ANIO_MAX) throw invalido(parametro, `el año debe estar entre ${ANIO_MIN} y ${ANIO_MAX}`);
  const d = new Date(`${valor}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== valor) {
    throw invalido(parametro, `la fecha ${valor} no existe`);
  }
  return valor;
}

/** Magnitud mínima opcional: un número de 0 a 10 (misma regla en /sismos y /sismos/historia). */
function leerMagMin(p: Map<string, string>): number | null {
  const magTexto = p.get("mag_min");
  if (magTexto === undefined) return null;
  if (!/^\d+(\.\d+)?$/.test(magTexto)) throw invalido("mag_min", "debe ser un número entre 0 y 10");
  const mag = Number(magTexto);
  if (mag < 0 || mag > 10) throw invalido("mag_min", "debe ser un número entre 0 y 10");
  return mag;
}

const PARAMETROS_SISMOS = ["desde", "hasta", "mag_min", "departamento", "zona", "limite"] as const;

export function validarSismos(url: URL, ahora: Date): FiltroSismos {
  const p = leerParametros(url, PARAMETROS_SISMOS);

  const desdeTexto = p.get("desde");
  const desde = desdeTexto !== undefined
    ? fechaValida(desdeTexto, "desde")
    : new Date(ahora.getTime() - 30 * 86_400_000).toISOString().slice(0, 10);

  const hastaTexto = p.get("hasta");
  const hasta = hastaTexto !== undefined ? fechaValida(hastaTexto, "hasta") : null;
  if (hasta !== null && hasta < desde) throw invalido("hasta", "no puede ser anterior a desde");

  const mag_min = leerMagMin(p);

  const depTexto = p.get("departamento");
  const dep = depTexto !== undefined ? resolverDepartamento(depTexto) : null;

  const zonaTexto = p.get("zona") ?? "peru";
  if (zonaTexto !== "peru" && zonaTexto !== "todas") throw invalido("zona", 'use "peru" o "todas"');

  let limite = 1000;
  const limiteTexto = p.get("limite");
  if (limiteTexto !== undefined) {
    if (!/^\d{1,4}$/.test(limiteTexto)) throw invalido("limite", "debe ser un entero de 1 a 5000");
    limite = Number(limiteTexto);
    if (limite < 1 || limite > 5000) throw invalido("limite", "debe ser un entero de 1 a 5000");
  }

  return { desde, hasta, mag_min, dep, zona: zonaTexto, limite };
}

const PARAMETROS_HISTORIA = ["mag_min"] as const;

/**
 * /sismos/historia: solo `mag_min`; cualquier otro parámetro da 400. La magnitud se redondea a un
 * decimal (la de las filas también va a uno) antes de la clave de caché y de la consulta, así 4.5,
 * 4.50 y 4.51 comparten una sola entrada en vez de llenar la caché con variantes del mismo pedido.
 */
export function validarHistoria(url: URL): { mag_min: number | null } {
  const mag = leerMagMin(leerParametros(url, PARAMETROS_HISTORIA));
  return { mag_min: mag === null ? null : Math.round(mag * 10) / 10 };
}

const PARAMETROS_EVALUACIONES = ["desde"] as const;

/** /sismos/pronosticos/evaluaciones: solo `desde`, un mes AAAA-MM; cualquier otro parámetro da 400. */
export function validarEvaluaciones(url: URL): { desde: string | null } {
  const desde = leerParametros(url, PARAMETROS_EVALUACIONES).get("desde");
  if (desde === undefined) return { desde: null };
  const m = /^(\d{4})-(\d{2})$/.exec(desde);
  if (!m) throw invalido("desde", "use el formato AAAA-MM");
  const anio = Number(m[1]);
  if (anio < ANIO_MIN || anio > ANIO_MAX) throw invalido("desde", `el año debe estar entre ${ANIO_MIN} y ${ANIO_MAX}`);
  const mes = Number(m[2]);
  if (mes < 1 || mes > 12) throw invalido("desde", "el mes debe estar entre 01 y 12");
  return { desde };
}

export const CLAVES_NIVEL: readonly ClaveNivel[] = ["muy_alto", "alto", "medio", "bajo", "muy_bajo"];

const PARAMETROS_RIESGOS = ["departamento", "nivel"] as const;

export function validarRiesgos(url: URL): FiltroRiesgos {
  const p = leerParametros(url, PARAMETROS_RIESGOS);
  const depTexto = p.get("departamento");
  const dep = depTexto !== undefined ? resolverDepartamento(depTexto) : null;
  const nivelTexto = p.get("nivel");
  let nivel: ClaveNivel | null = null;
  if (nivelTexto !== undefined) {
    if (!(CLAVES_NIVEL as readonly string[]).includes(nivelTexto)) {
      throw invalido("nivel", `use ${CLAVES_NIVEL.join(", ")}`);
    }
    nivel = nivelTexto as ClaveNivel;
  }
  return { dep, nivel };
}
