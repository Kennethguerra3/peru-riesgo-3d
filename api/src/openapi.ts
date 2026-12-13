// Documento OpenAPI 3.1 de la API (descripciones en español).

import { TABLAS } from "./consultas";

/** Versión del contrato de la API. */
export const VERSION = "2.0.0";

const texto = { type: "string" };
const textoNulo = { type: ["string", "null"] };
const numeroNulo = { type: ["number", "null"] };
const enteroNulo = { type: ["integer", "null"] };
const NIVELES_RIESGO = ["Muy Alto", "Alto", "Medio", "Bajo", "Muy Bajo"];

const ref = (nombre: string) => ({ $ref: `#/components/schemas/${nombre}` });
const refNulo = (nombre: string) => ({ oneOf: [ref(nombre), { type: "null" }] });

const errores = {
  "400": { description: "Parámetro inválido o desconocido", content: { "application/json": { schema: ref("Error") } } },
  "429": {
    description: "Demasiadas solicitudes; reintente en 60 segundos (cabecera Retry-After)",
    content: { "application/json": { schema: ref("Error") } },
  },
  "503": { description: "La base de datos no respondió", content: { "application/json": { schema: ref("Error") } } },
};

const r304 = { "304": { description: "No modificado: el ETag coincide con If-None-Match" } };

const parametroDepartamento = {
  name: "departamento",
  in: "query",
  required: false,
  description: "Código de 2 dígitos (15) o nombre sin distinguir mayúsculas ni tildes (Lima, JUNÍN).",
  schema: texto,
};

export const DOCUMENTO_OPENAPI = {
  openapi: "3.1.0",
  info: {
    title: "API de riesgo del Perú: sismos y El Niño",
    version: VERSION,
    description:
      "API pública de solo lectura del tablero de sismos y El Niño en el Perú. Entrega JSON a la escena 3D y CSV " +
      "a Power BI. Las respuestas llevan caché HTTP y ETag; hay un límite de 120 solicitudes por minuto por IP. " +
      "Fechas: *_utc en ISO 8601 con Z y fecha_lima con -05:00, tal como están en la base.",
  },
  servers: [{ url: "/" }],
  paths: {
    "/api/v1/health": {
      get: {
        summary: "Estado de la API y de la base de datos",
        description: "No pasa por la caché ni por el límite de solicitudes.",
        responses: {
          "200": { description: "La API y la base responden", content: { "application/json": { schema: ref("Salud") } } },
          "503": { description: "La base no respondió", content: { "application/json": { schema: ref("Salud") } } },
        },
      },
    },
    "/api/v1/snapshot": {
      get: {
        summary: "Todo lo que necesita la escena 3D en una sola llamada",
        description: "Caché de 60 segundos.",
        responses: {
          "200": { description: "Resumen actual", content: { "application/json": { schema: ref("Snapshot") } } },
          ...r304,
          ...errores,
        },
      },
    },
    "/api/v1/sismos": {
      get: {
        summary: "Sismos filtrados",
        description: "Ordenados por fecha_utc descendente. Caché de 60 segundos.",
        parameters: [
          {
            name: "desde", in: "query", required: false, schema: { type: "string", format: "date" },
            description: "Fecha UTC AAAA-MM-DD. Por omisión, hoy menos 30 días.",
          },
          {
            name: "hasta", in: "query", required: false, schema: { type: "string", format: "date" },
            description: "Fecha UTC AAAA-MM-DD; incluye todo ese día. Por omisión, sin límite.",
          },
          {
            name: "mag_min", in: "query", required: false, schema: { type: "number", minimum: 0, maximum: 10 },
            description: "Magnitud mínima.",
          },
          parametroDepartamento,
          {
            name: "zona", in: "query", required: false, schema: { type: "string", enum: ["peru", "todas"], default: "peru" },
            description: "peru: solo sismos en la zona del Perú; todas: sin ese filtro.",
          },
          {
            name: "limite", in: "query", required: false,
            schema: { type: "integer", minimum: 1, maximum: 5000, default: 1000 },
            description: "Máximo de sismos en la respuesta.",
          },
        ],
        responses: {
          "200": {
            description: "Sismos que cumplen el filtro",
            content: {
              "application/json": {
                schema: {
                  type: "object",
                  required: ["total", "limite", "sismos"],
                  properties: {
                    total: { type: "integer", description: "Filas que cumplen el filtro, sin aplicar el límite" },
                    limite: { type: "integer" },
                    sismos: { type: "array", items: ref("Sismo") },
                  },
                },
              },
            },
          },
          ...r304,
          ...errores,
        },
      },
    },
    "/api/v1/sismos/historia": {
      get: {
        summary: "Todos los sismos del catálogo, por columnas, para recorrerlos año por año",
        description:
          "Todas las filas de fact_sismos con fecha y posición (sin filtro de zona), de la más antigua a la más " +
          "reciente, en forma compacta: cada fila sigue el orden de `campos`. lat y lon con 3 decimales, mag con 1 " +
          "y prof_km sin decimales; fecha_lima es la hora de Lima (UTC-5) sin el sufijo -05:00. `anios` resume " +
          "solo los años de Lima que tienen algún sismo. Caché de una hora.",
        parameters: [
          {
            name: "mag_min", in: "query", required: false, schema: { type: "number", minimum: 0, maximum: 10 },
            description: "Magnitud mínima, redondeada a un decimal (4.51 se trata como 4.5). Cualquier otro parámetro da 400.",
          },
        ],
        responses: {
          "200": {
            description: "Catálogo completo",
            content: {
              "application/json": {
                schema: {
                  type: "object",
                  required: ["campos", "filas", "total", "anios"],
                  properties: {
                    campos: {
                      type: "array", items: texto,
                      description: "fecha_lima, lat, lon, prof_km, mag, ubigeo, en_mar",
                    },
                    filas: {
                      type: "array",
                      items: { type: "array", items: { type: ["string", "number", "null"] }, minItems: 7, maxItems: 7 },
                    },
                    total: { type: "integer", description: "Número de filas" },
                    anios: {
                      type: "array",
                      items: {
                        type: "object",
                        required: ["anio", "total", "mag_max"],
                        properties: { anio: { type: "integer" }, total: { type: "integer" }, mag_max: numeroNulo },
                      },
                    },
                  },
                },
              },
            },
          },
          ...r304,
          ...errores,
        },
      },
    },
    "/api/v1/riesgos.geojson": {
      get: {
        summary: "Departamentos con el conteo de escenarios de riesgo por nivel",
        description: "FeatureCollection de los 25 departamentos. Caché de una hora.",
        parameters: [
          { ...parametroDepartamento, description: `${parametroDepartamento.description} Deja un solo departamento.` },
          {
            name: "nivel", in: "query", required: false,
            schema: { type: "string", enum: ["muy_alto", "alto", "medio", "bajo", "muy_bajo"] },
            description: "Deja solo los departamentos con conteo mayor que 0 en ese nivel.",
          },
        ],
        responses: {
          "200": {
            description: "Departamentos con sus conteos",
            content: { "application/geo+json": { schema: ref("RiesgosGeoJson") } },
          },
          ...r304,
          ...errores,
        },
      },
    },
    "/api/v1/tablas/{nombre}.csv": {
      get: {
        summary: "Tabla en CSV para Power BI",
        description:
          "CSV UTF-8 sin BOM, separador coma, primera fila con los nombres de columna, comillas solo cuando hace " +
          "falta (RFC 4180), nulos como campo vacío y fin de línea \\n. Se ignora la cadena de consulta.",
        parameters: [
          {
            name: "nombre", in: "path", required: true, schema: { type: "string", enum: Object.keys(TABLAS) },
            description: "Nombre de la tabla.",
          },
        ],
        responses: {
          "200": { description: "Tabla completa", content: { "text/csv": { schema: { type: "string" } } } },
          ...r304,
          "404": { description: "Tabla no encontrada", content: { "application/json": { schema: ref("Error") } } },
          "429": errores["429"],
          "503": errores["503"],
        },
      },
    },
    "/api/v1/clima": {
      get: {
        summary: "Tiempo actual de Open-Meteo, guardado 15 minutos en el servidor",
        description:
          "Misma respuesta JSON de Open-Meteo (https://open-meteo.com, CC BY 4.0): un objeto para un punto o un " +
          "arreglo en el orden pedido, con current, hourly y daily, hora de Lima. Hasta 100 puntos dentro del Perú, " +
          "redondeados a 0,01°. Es un modelo meteorológico, no una estación de medición.",
        parameters: [
          { name: "lat", in: "query", required: true, schema: texto, description: "Latitudes separadas por coma." },
          { name: "lon", in: "query", required: true, schema: texto, description: "Longitudes separadas por coma, en el mismo orden." },
        ],
        responses: {
          "200": { description: "Tiempo de cada punto", content: { "application/json": {} } },
          "400": errores["400"],
          "429": errores["429"],
          "502": { description: "Open-Meteo no respondió bien", content: { "application/json": { schema: ref("Error") } } },
          "503": { description: "Open-Meteo alcanzó su límite (cabecera Retry-After)", content: { "application/json": { schema: ref("Error") } } },
        },
      },
    },
    "/api/v1/openapi.json": {
      get: {
        summary: "Este documento",
        responses: { "200": { description: "Documento OpenAPI 3.1", content: { "application/json": {} } }, ...r304 },
      },
    },
  },
  components: {
    schemas: {
      Error: {
        type: "object",
        required: ["error"],
        properties: { error: { type: "string", description: "Mensaje en español" } },
      },
      Salud: {
        type: "object",
        required: ["estado", "version", "ahora_utc", "bd"],
        properties: {
          estado: { type: "string", enum: ["ok", "error"] },
          version: texto,
          ahora_utc: { type: "string", format: "date-time" },
          bd: { type: "string", enum: ["ok", "error"] },
        },
      },
      Sismo: {
        type: "object",
        properties: {
          id: texto,
          fecha_utc: textoNulo,
          fecha_lima: textoNulo,
          lat: numeroNulo,
          lon: numeroNulo,
          prof_km: numeroNulo,
          mag: numeroNulo,
          nivel_alerta: textoNulo,
          ubigeo: textoNulo,
          departamento: { ...textoNulo, description: "De dim_ubigeo; null si no hay cruce" },
          provincia: textoNulo,
          distrito: textoNulo,
          en_mar: { ...enteroNulo, description: "1 si el epicentro está en el mar" },
          fuente: { ...textoNulo, description: "Fuente oficial del sismo" },
          url: textoNulo,
          nivel_riesgo: {
            type: ["string", "null"],
            enum: [...NIVELES_RIESGO, null],
            description:
              "Nivel de riesgo del distrito según los escenarios de riesgo; si hay varios documentos, el más alto. " +
              "null si el distrito no tiene escenarios.",
          },
        },
      },
      Indice: {
        type: "object",
        properties: { anio: { type: "integer" }, periodo: texto, mes: enteroNulo, valor: numeroNulo },
      },
      Enfen: {
        type: "object",
        properties: {
          anio: { type: "integer" }, numero: { type: "integer" }, fecha: textoNulo, estado: textoNulo,
          frase_literal: textoNulo, url: textoNulo,
        },
      },
      Aviso: {
        type: "object",
        properties: {
          anio: { type: "integer" }, nro_aviso: { type: "integer" }, titulo: textoNulo, nivel: textoNulo,
          inicio_utc: textoNulo, fin_utc: textoNulo, ubigeos: { type: "array", items: texto }, url: textoNulo,
        },
      },
      ResumenRiesgo: {
        type: "object",
        properties: {
          dep: texto, departamento: textoNulo, muy_alto: { type: "integer" }, alto: { type: "integer" },
          medio: { type: "integer" }, bajo: { type: "integer" }, muy_bajo: { type: "integer" },
          total: { type: "integer", description: "Todas las filas del departamento" },
        },
      },
      Snapshot: {
        type: "object",
        required: [
          "sismos", "ultimoSismo", "enso", "enfen", "avisos", "riesgos", "dengue", "nivelesAlerta", "lastUpdated",
          "sourceHealth", "mock",
        ],
        properties: {
          sismos: {
            type: "array", items: ref("Sismo"),
            description: "Zona Perú, últimos 30 días, más recientes primero, máximo 2000",
          },
          ultimoSismo: refNulo("Sismo"),
          enso: {
            type: "object",
            properties: {
              icen: refNulo("Indice"), icenAnterior: refNulo("Indice"), roni: refNulo("Indice"),
              rnino34: refNulo("Indice"),
            },
          },
          enfen: refNulo("Enfen"),
          avisos: { type: "array", items: ref("Aviso"), description: "Vigentes o sin fin iniciados en los últimos 3 días" },
          riesgos: { type: "array", items: ref("ResumenRiesgo") },
          dengue: {
            oneOf: [
              {
                type: "object",
                properties: { fecha_corte: texto, total_casos: enteroNulo, fallecidos: enteroNulo },
              },
              { type: "null" },
            ],
          },
          nivelesAlerta: {
            type: "array",
            items: {
              type: "object",
              properties: { nivel: texto, mag_min: numeroNulo, mag_max: numeroNulo, color: textoNulo, nota: textoNulo },
            },
          },
          lastUpdated: { ...textoNulo, description: "Último éxito de cualquier fuente" },
          sourceHealth: {
            type: "array",
            items: {
              type: "object",
              properties: {
                fuente: texto, nombre: textoNulo, estado: textoNulo, ultimo_intento_utc: textoNulo,
                ultimo_exito_utc: textoNulo, fecha_ultimo_dato_utc: textoNulo, desactualizada: enteroNulo,
              },
            },
          },
          mock: { type: "boolean", const: false },
        },
      },
      RiesgosGeoJson: {
        type: "object",
        properties: {
          type: { const: "FeatureCollection" },
          features: {
            type: "array",
            items: {
              type: "object",
              properties: {
                type: { const: "Feature" },
                geometry: { type: "object" },
                properties: {
                  type: "object",
                  properties: {
                    dep: texto, departamento: texto, muy_alto: { type: "integer" }, alto: { type: "integer" },
                    medio: { type: "integer" }, bajo: { type: "integer" }, muy_bajo: { type: "integer" },
                    total: { type: "integer" },
                    nivel_max: { type: ["string", "null"], enum: [...NIVELES_RIESGO, null] },
                  },
                },
              },
            },
          },
        },
      },
    },
  },
};
