# API de solo lectura (Fase 2)

Worker de Cloudflare en TypeScript que lee la base PostgreSQL `peru-riesgo-3d` por Hyperdrive (la que llena el ETL de la Fase 1) y entrega:

- JSON para la escena 3D (`/api/v1/snapshot`, `/api/v1/sismos`, `/api/v1/sismos/historia`, `/api/v1/riesgos.geojson`).
- CSV para Power BI (`/api/v1/tablas/{nombre}.csv`).

Solo hace consultas `SELECT` con parámetros enlazados; una prueba revisa que ningún archivo de `src/` tenga palabras SQL de escritura. El mismo Worker sirve los archivos estáticos de `public/` (en la Fase 4 ahí va la escena 3D); las rutas `/api/*` pasan primero por el Worker.

## Rutas

| Ruta | Qué entrega | Caché |
|---|---|---|
| `GET /api/v1/health` | Estado de la API y de la base (`SELECT 1`). 503 si la base no responde. No pasa por el límite de solicitudes. | `no-store` |
| `GET /api/v1/snapshot` | Todo lo que necesita la escena 3D en una sola llamada: sismos de los últimos 30 días, último sismo, índices de El Niño, comunicado ENFEN, avisos de SENAMHI, resumen de riesgo por departamento, dengue, niveles de alerta y salud de las fuentes. | 60 s |
| `GET /api/v1/sismos` | Sismos filtrados por `desde`, `hasta`, `mag_min`, `departamento`, `zona` y `limite`. | 60 s |
| `GET /api/v1/sismos/historia` | Todos los sismos de `fact_sismos` (1960 a hoy, sin filtro de zona) en forma compacta por columnas para el modo "por año" de la línea de tiempo: `campos`, `filas`, `total` y `anios` (total y magnitud máxima de cada año con datos). Solo acepta `mag_min`. Unos 1,4 MB sin comprimir. | 1 h |
| `GET /api/v1/riesgos.geojson` | Los 25 departamentos con el conteo de escenarios de riesgo por nivel y `nivel_max`. Filtros `departamento` y `nivel`. | 1 h |
| `GET /api/v1/tablas/{nombre}.csv` | Tablas para Power BI: `sismos`, `ubigeo`, `nivel_alerta`, `nivel_riesgo`, `fuente`, `clima_enso`, `estado_enfen`, `avisos_senamhi`, `avisos_ubigeo`, `pronostico_lluvia`, `dengue_diario`, `dengue_hist_departamento`, `escenarios_riesgo`, `tsm_dhn`, `salud`, `etl_runs`. | 5 min a 24 h |
| `GET /api/v1/clima` | Tiempo actual de [Open-Meteo](https://open-meteo.com) (CC BY 4.0) para `lat` y `lon` separados por coma: hasta 100 puntos dentro del Perú, redondeados a 0,01°. Devuelve la respuesta de Open-Meteo tal cual. No usa la base. | 15 min |
| `GET /api/v1/openapi.json` | Documento OpenAPI 3.1 con todas las rutas, parámetros y esquemas. | 1 h |

`/api/v1/clima` existe para que los visitantes compartan el mismo pedido a Open-Meteo en vez de gastar cada uno su cupo. Guarda cada respuesta 15 minutos en la memoria del isolate y, si existe el enlace `CLIMA` (Workers KV), también en KV, que comparten todos los servidores de Cloudflare. Para activarlo: `npx wrangler kv namespace create CLIMA` y agregar en `wrangler.jsonc` `"kv_namespaces": [{ "binding": "CLIMA", "id": "<id>" }]`. Un error de Open-Meteo sale como 502, o 503 con `Retry-After` si llegó a su límite, y no se guarda; la página entonces pide el dato a Open-Meteo directamente.

Cada sismo trae `nivel_riesgo`: el nivel del distrito según los escenarios de riesgo (`Muy Alto`, `Alto`, `Medio`, `Bajo`, `Muy Bajo`); si el distrito tiene varios documentos se toma el más alto, y `null` si no tiene ninguno.

Comportamiento común:

- Errores en JSON `{"error": "<mensaje>"}`: 400 para parámetros inválidos o desconocidos, 404 para rutas o tablas que no existen, 405 para métodos distintos de `GET`, `HEAD` y `OPTIONS`, 429 al pasar el límite y 503 si la base no responde.
- `ETag` débil con los primeros 16 caracteres hexadecimales del SHA-256 del cuerpo; con `If-None-Match` igual se responde 304 sin cuerpo.
- CORS solo para los orígenes de `ORIGENES_PERMITIDOS` (en `wrangler.jsonc`) y el propio dominio del Worker. Toda respuesta cacheable lleva `Vary: Origin`.
- Caché en dos niveles, con una clave que solo tiene la ruta y los parámetros conocidos, ordenados:
  1. Memoria del isolate (`src/cache-memoria.ts`): guarda cuerpo, encabezados y `ETag` de las respuestas 200 durante el `max-age` de la ruta, con un tope de 64 entradas y unos 8 MB (expulsa la más vieja). Es la que funciona en `*.workers.dev`, donde la Cache API no guarda nada.
  2. `caches.default`: solo tiene efecto con un dominio propio.

  Las dos se consultan antes del límite de solicitudes, así que una respuesta en caché no gasta cupo. Los errores 4xx y 5xx no se guardan.
- Los CSV anteponen una comilla simple a los textos que empiezan con `=`, `+`, `-`, `@`, tabulador o retorno de carro, para que Excel o Power BI no los tomen como fórmulas. Los números quedan intactos.
- `etl_runs.csv` oculta en el campo `error` los valores de parámetros como `key`, `token` o `password`, los `Bearer ...` y los tokens `cfat_...`.
- `desde` y `hasta` aceptan años de 1900 a 2100.
- Límite de 120 solicitudes por minuto por IP (`CF-Connecting-IP`) en todas las rutas `/api/` salvo `health`.

## Pruebas

Requiere Node 22 o más nuevo.

```bash
cd api
npm ci
npm test            # Vitest con @cloudflare/vitest-plugin: el Worker real en workerd con una D1 local
npm run typecheck   # tsc sin emitir archivos
```

Antes de cada archivo de pruebas se aplican `../etl/load/esquema.sql` y `test/semilla.sql`. La semilla tiene solo datos sintéticos inventados para las pruebas; las fechas recientes se calculan con `now` para que los filtros de "últimos 30 días" no caduquen. Las pruebas no se conectan a Cloudflare.

El flujo `.github/workflows/api-pruebas.yml` corre las pruebas y la revisión de tipos en cada `push` o `pull_request` que toque `api/`.

## Desarrollo local y despliegue

```bash
npm run dev         # wrangler dev contra PostgreSQL por Hyperdrive (ver abajo)
```

`wrangler dev` no usa la D1 de las pruebas: lee PostgreSQL por el enlace `HYPERDRIVE`, que en local toma la cadena de la variable de entorno `CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE`. Esa cadena debe ser la del rol de solo lectura y vive solo en el entorno de quien desarrolla, nunca en el repositorio.

Para desplegar se necesitan `CLOUDFLARE_API_TOKEN` y `CLOUDFLARE_ACCOUNT_ID` en el entorno (nunca en el repositorio):

```bash
npx wrangler deploy
```

### PostgreSQL

La API lee PostgreSQL desde una de estas dos fuentes; la D1 local solo existe en las pruebas (`src/bd.ts`):

1. El enlace `HYPERDRIVE` de `wrangler.jsonc`. Es el camino de producción: la configuración de Hyperdrive guarda la URL del rol de solo lectura y se conecta a Railway por su proxy TCP público.
2. El secreto `DATABASE_URL`, con el rol de solo lectura: `npx wrangler secret put DATABASE_URL`. La conexión es TCP directa desde el Worker con TLS obligatorio (se ignora `sslmode` en la cadena). Con Railway esa conexión directa se corta en el saludo TLS, por eso producción usa Hyperdrive.

Se abre un cliente de `pg` por petición, solo si la respuesta no salió de la caché, y se cierra al terminar la petición. Las pruebas usan D1 local con el entorno `pruebas` de `wrangler.jsonc`, que no tiene Hyperdrive; si cambian los enlaces de producción, hay que repetirlos en ese entorno.

## Por qué no hay clave de API

El plan original pedía una clave por cabecera para Power BI. No se pone porque todos los datos son públicos, el reporte se publica con "Publicar en la web" y guardar la clave en un repositorio público la dejaría expuesta. El cupo de lectura de D1 se protege con la caché de borde (las tablas ignoran la cadena de consulta, así que no se puede saltar la caché variando parámetros) y con el límite de 120 solicitudes por minuto por IP. Si algún día hace falta, se agrega un `X-API-Key` como secreto del Worker.
