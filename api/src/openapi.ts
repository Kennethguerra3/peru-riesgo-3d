// Documento OpenAPI 3.1 de la API (descripciones en español).

import { TABLAS } from "./consultas";
import { VENTANAS_POR_OMISION } from "./pronosticos";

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
    "/api/v1/sismos/pronosticos/vigente": {
      get: {
        summary: "Pronóstico mensual vigente de sismos (registro congelado)",
        description:
          "Modelo mostrado: el campeón o, si no hay, el de referencia más reciente. Emisión: la mensual de ese modelo " +
          "cuya ventana contiene el instante actual (null si no hay). Probabilidades de al menos un sismo de magnitud " +
          "mag_min o más en la ventana, para el país y los 25 departamentos; sin celdas. Sin modelo registrado, " +
          "modelo, emision y ultima_emision_utc van en null y las listas vacías. Es una probabilidad para todo " +
          "el mes, no un aviso de cuándo ni dónde ocurrirá un sismo. Se ignora la cadena de consulta. Caché de una hora.",
        responses: {
          "200": {
            description: "Pronóstico vigente",
            content: { "application/json": { schema: ref("PronosticoVigente") } },
          },
          ...r304,
          ...errores,
        },
      },
    },
    "/api/v1/sismos/pronosticos/evaluaciones": {
      get: {
        summary: "Ventanas mensuales ya evaluadas contra los sismos reales y su resumen",
        description:
          "Una entrada por emisión mensual evaluada, de la más reciente a la más antigua, con la evaluación que " +
          "cuenta (revisión o definitiva antes que preliminar). rango_95: cuantiles 2,5 % y 97,5 % del número de " +
          "sismos según la distribución usada (binomial negativa si hay sus deltas; si no, Poisson). " +
          "dentro_del_rango: ambas colas de la prueba N con al menos 0,025. departamentos.n_observado se cuenta " +
          "con los sismos observados de la fila de departamento. resumen: solo evaluaciones definitivas o en " +
          "revisión de las ventanas devueltas; confiabilidad agrupa los pares departamento-ventana por décimas de " +
          "probabilidad (solo clases con casos). Caché de una hora.",
        parameters: [
          {
            name: "desde", in: "query", required: false, schema: { type: "string", pattern: "^\\d{4}-\\d{2}$" },
            description:
              "Mes AAAA-MM: ventanas que empiezan desde el inicio de ese mes en Lima (AAAA-MM-01T05:00:00Z). " +
              `Por omisión, las últimas ${VENTANAS_POR_OMISION}.`,
          },
        ],
        responses: {
          "200": {
            description: "Ventanas evaluadas",
            content: { "application/json": { schema: ref("EvaluacionesPronostico") } },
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
      PronosticoVigente: {
        type: "object",
        required: ["modelo", "emision", "pais", "departamentos", "ultima_emision_utc", "aviso"],
        properties: {
          modelo: {
            oneOf: [
              {
                type: "object",
                properties: {
                  modelo: texto, version: texto,
                  rol: { type: "string", enum: ["campeon", "referencia"] },
                  hash_parametros: { ...texto, description: "SHA-256 de los parámetros del modelo" },
                  registrado_utc: texto,
                },
              },
              { type: "null" },
            ],
          },
          emision: {
            oneOf: [
              {
                type: "object",
                properties: {
                  emision_id: texto, emitido_utc: texto, ventana_inicio_utc: texto,
                  ventana_fin_utc: { ...texto, description: "Exclusivo" },
                  plazo: { type: "string", const: "mes" },
                  hash_contenido: { ...texto, description: "SHA-256 de las filas emitidas" },
                  catalogo_hasta_utc: { ...texto, description: "Último sismo del catálogo usado para emitir" },
                },
              },
              { type: "null" },
            ],
          },
          pais: { type: "array", items: ref("ProbabilidadPronostico") },
          departamentos: {
            type: "array",
            items: {
              allOf: [
                ref("ProbabilidadPronostico"),
                { type: "object", properties: { unidad: { ...texto, description: "Código de 2 dígitos" }, nombre: textoNulo } },
              ],
            },
          },
          ultima_emision_utc: { ...textoNulo, description: "Última emisión mensual del modelo, aunque su ventana no haya empezado" },
          aviso: texto,
        },
      },
      ProbabilidadPronostico: {
        type: "object",
        properties: {
          mag_min: numeroNulo,
          tasa_esperada: { ...numeroNulo, description: "Sismos esperados en la ventana" },
          probabilidad: { ...numeroNulo, description: "Probabilidad de al menos uno, de 0 a 1" },
        },
      },
      EvaluacionesPronostico: {
        type: "object",
        required: ["ventanas", "resumen"],
        properties: {
          ventanas: {
            type: "array",
            items: {
              type: "object",
              properties: {
                emision_id: texto, modelo: texto, version: texto, ventana_inicio_utc: texto, ventana_fin_utc: texto,
                tipo: {
                  type: "string", enum: ["preliminar", "definitiva", "revision"],
                  description: "La menos firme de las evaluaciones vigentes de la ventana",
                },
                evaluado_utc: textoNulo,
                magnitudes: { type: "array", items: ref("MagnitudEvaluada") },
              },
            },
          },
          resumen: {
            type: "object",
            properties: {
              ventanas_definitivas: { type: "integer" },
              por_magnitud: {
                type: "array",
                items: {
                  type: "object",
                  properties: { mag_min: { type: "number" }, ventanas: { type: "integer" }, dentro_del_rango: { type: "integer" } },
                },
              },
              confiabilidad: {
                type: "array",
                items: {
                  type: "object",
                  properties: {
                    mag_min: { type: "number" },
                    clases: {
                      type: "array",
                      items: {
                        type: "object",
                        properties: {
                          desde: { type: "number" }, hasta: { type: "number" },
                          casos: { type: "integer" }, ocurrio: { type: "integer" },
                        },
                      },
                    },
                  },
                },
              },
            },
          },
        },
      },
      MagnitudEvaluada: {
        type: "object",
        properties: {
          mag_min: { type: "number" },
          n_observado: enteroNulo,
          n_esperado: numeroNulo,
          distribucion: { type: "string", enum: ["poisson", "binomial_negativa"] },
          rango_95: {
            oneOf: [{ type: "array", items: { type: "integer" }, minItems: 2, maxItems: 2 }, { type: "null" }],
          },
          dentro_del_rango: { type: ["boolean", "null"] },
          n_delta1: numeroNulo, n_delta2: numeroNulo, nb_delta1: numeroNulo, nb_delta2: numeroNulo,
          nb_dispersion: numeroNulo, probabilidad_pais: numeroNulo, brier_departamentos: numeroNulo,
          l_cuantil_departamentos: numeroNulo, l_cuantil_celdas: numeroNulo, s_cuantil: numeroNulo, m_cuantil: numeroNulo,
          departamentos: {
            type: "array",
            items: {
              type: "object",
              properties: {
                unidad: texto, nombre: textoNulo, probabilidad: numeroNulo, tasa_esperada: numeroNulo,
                n_observado: enteroNulo,
              },
            },
          },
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
