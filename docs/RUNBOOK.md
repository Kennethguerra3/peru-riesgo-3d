# Manual de operación

Este manual explica, en pocas palabras, qué corre solo, cómo saber si algo falló y qué hacer en cada caso. Los detalles del ETL están en [`etl/README.md`](../etl/README.md).

Todas las horas de `cron` de GitHub están en UTC. Lima está cinco horas atrás (las 14:43 UTC son las 09:43 en Lima).

## 1. Qué corre solo

| Dónde | Nombre | Cuándo (UTC) | Qué hace |
| --- | --- | --- | --- |
| GitHub Actions | `etl-sismos.yml` (ETL sismos) | minutos 7, 22, 37 y 52 de cada hora | trae los sismos de USGS (S1) y del IGP (S2) y los une en `fact_sismos` |
| GitHub Actions | `etl-cada6h.yml` (ETL cada 6 horas) | minuto 17 cada 6 horas | pronóstico de lluvia de WeatherAPI (S12) y OpenWeather (S14) |
| GitHub Actions | `etl-diario.yml` (ETL diario) | 14:43 | ICEN (S6), NOAA (S7), dengue diario (S15) y temperatura del mar de la DHN (S16); al final borra las filas de `etl_runs` de más de 30 días (paso `RETENCION`) |
| GitHub Actions | `etl-semanal.yml` (ETL semanal) | lunes 15:53 | distritos del INEI (S11) y escenarios de FONDES (S4b); después actualiza `estado/salud.json` |
| GitHub Actions | `etl-carga-unica.yml` (ETL carga única) | solo a mano | cargas grandes que se hacen una vez (ver la sección 5) |
| GitHub Actions | `alertas.yml` (Alertas) | al terminar cualquiera de los cinco anteriores, y a mano | abre o cierra los issues con la etiqueta `alerta` |
| GitHub Actions | `respaldo.yml` (Respaldo diario de la base) | 06:29 (01:29 en Lima) | exporta la base PostgreSQL con `pg_dump` y la guarda 30 días como artefacto del workflow |
| Railway | servicio `senamhi` | minuto 10 cada 3 horas (`10 */3 * * *`) | trae los avisos de SENAMHI (S13) y el estado del comunicado ENFEN (S8) con `python -m etl.run --grupo senamhi_pc` |

SENAMHI va aparte porque su servidor no respondió a GitHub Actions y sí responde a Railway. El servicio `senamhi` está en el mismo proyecto de Railway que la base, toma el código de `master` y se vuelve a construir cuando cambian `etl/`, `fase0/` o `requirements.txt`. Arranca, corre el grupo y termina. El grupo conserva el nombre `senamhi_pc` porque así figura en el historial de `etl_runs`.

Su variable `DATABASE_URL` se arma con referencias al servicio Postgres y va por la red privada. Usa la credencial de administrador de ese servicio, pero la sesión toma el rol `peru_riesgo_etl`. Para correrlo fuera de horario: panel de Railway, servicio `senamhi`, "Run now". Los registros de cada corrida están en ese mismo servicio.

Hasta el 14/12/2026 lo corría una tarea programada de Windows, que se borró. `scripts/senamhi-pc.ps1` y `scripts/instalar-tarea-senamhi.ps1` quedan solo como respaldo, por si SENAMHI deja de responder a Railway.

### Disparador desde Cloudflare

GitHub retrasa o se salta los `cron` de Actions: entre el 13 y el 14/12/2026 "ETL sismos" corrió 3 veces en unas 29 horas. Por eso el Worker tiene su propio `cron` (`*/15 * * * *` en `api/wrangler.jsonc`) y, cada 15 minutos, pide los flujos de la tabla anterior con `workflow_dispatch`, que GitHub atiende al momento (código en `api/src/disparador.ts`). Los `cron` de GitHub siguen activos como respaldo; si los dos disparan, la segunda corrida no cambia nada.

Las corridas que pidió el disparador aparecen en Actions con el evento `workflow_dispatch`. Para ver qué hizo el Worker en cada tramo:

```powershell
cd api
npx wrangler tail peru-riesgo-3d --format json
```

Cada evento `scheduled` escribe `Disparador: <flujos>`. Si GitHub rechaza un flujo, el evento termina como excepción con `GitHub rechazó <flujo> con HTTP <estado>`: un 401 o un 403 casi siempre es el token vencido o revocado (sección 7). Si falta el secreto, escribe `falta el secreto GITHUB_DISPATCH_TOKEN` y no pide nada.

## 2. Cómo saber si algo falló

1. **Issues con la etiqueta `alerta`.** El workflow de alertas abre un issue cuando:
   - una fuente lleva **3 corridas seguidas** sin terminar en `ok` (título `Fuente <fuente> falla desde <fecha>`), o
   - entra un **sismo rojo** en la zona del tablero en las últimas 6 horas (título `Sismo de magnitud <mag> en <lugar> (<fecha>)`).

   GitHub le manda un correo al dueño del repositorio por cada issue nuevo. El issue de una fuente se cierra solo, con un comentario, cuando la fuente vuelve a terminar en `ok`. Los issues de sismos son informativos: se cierran a mano cuando ya no hacen falta y no se vuelven a abrir.
2. **Pestaña Actions** del repositorio. Un workflow en rojo es un error que no se pudo manejar (por ejemplo, la base no respondió). Una fuente caída deja el workflow en verde con `fallo_fuente` en `etl_runs`; por eso existen las alertas.
3. **`estado/salud.json`**, que el ETL semanal actualiza cada lunes: el estado de cada fuente, su último éxito y si está desactualizada.
4. **`etl_runs` en la base**, con las consultas de [`etl/README.md`](../etl/README.md#cómo-leer-etl_runs). También sirve la carga `verificar` (sección 5).

## 3. Qué hacer con una alerta de fuente

1. Abre el issue: trae las 3 últimas corridas con su estado y su error.
2. Si el estado es `fallo_fuente` con un error de red o de tiempo de espera, lo más probable es que la fuente esté caída. Espera a la siguiente corrida; si se recupera, el issue se cierra solo.
3. Si el error dice que el formato cambió, o si el estado es `sin_datos` varias veces seguidas, sigue la sección 4.
4. Si el estado es `error` o `descuadre`, revisa el registro del workflow en la pestaña Actions: suele ser un problema de la base o de las credenciales (sección 7).

## 4. Si una fuente cambia de formato

1. Corre el validador de la Fase 0 solo para esa fuente, desde la carpeta del proyecto:

   ```powershell
   .venv\Scripts\python fase0\validate_sources.py --solo S7
   ```

   Usa el código de la fuente (`S1`, `S2`, `S6`, `S7`, `S8`, `S11`, `S12`, `S13`, `S14`, `S15`, `S16`, `S4b`…). Imprime el veredicto y deja el detalle en `fase0/source_validation_report.json`. Las fuentes con clave (S12 y S14) necesitan su variable de entorno.
2. Ajusta el conector de la Fase 0 en `fase0/conectores/` si lo que cambió es la lectura cruda, y el extractor del ETL en `etl/sources/` (por ejemplo `etl/sources/s7_noaa.py` para S7).
3. Corre todas las pruebas:

   ```powershell
   .venv\Scripts\python -m pytest -q
   ```

4. Sube el cambio y vuelve a lanzar el workflow de esa fuente desde la pestaña Actions ("Run workflow") o con `gh workflow run etl-diario.yml`. El issue de alerta se cierra solo cuando la fuente vuelve a `ok`.

## 5. Cómo lanzar una carga única

En la pestaña Actions, elige "ETL carga única", pulsa "Run workflow" y escoge la carga. Con la CLI de GitHub:

```powershell
gh workflow run etl-carga-unica.yml -f carga=verificar
```

| Carga | Qué hace |
| --- | --- |
| `esquema` | crea las tablas que falten y siembra las de referencia |
| `ubigeo` | carga los distritos del INEI en `dim_ubigeo` |
| `catalogo` | carga el catálogo sísmico revisado del IGP |
| `dengue_hist` | carga el histórico de dengue; se repite hasta que su fila en `etl_runs` ya no diga `parcial` |
| `verificar` | no escribe nada; imprime duplicados y las últimas corridas de cada fuente |

El orden para una base nueva es `esquema`, `ubigeo`, `catalogo` y `dengue_hist`. En PostgreSQL no hay límite diario de escrituras, así que todas pueden ir el mismo día.
## 6. Cómo restaurar un respaldo

Cada respaldo es un artefacto del workflow "Respaldo diario de la base", con nombre `respaldo-bd-<id de la corrida>`, y se guarda 30 días. Contiene un archivo `respaldo-pg-<fecha UTC>.sql.gz` con el SQL de `pg_dump` (sin dueños ni permisos).

Antes de restaurar, ten en cuenta que:

- la restauración reemplaza datos de la base de producción: el tablero y la API leen de ella;
- si la base de destino ya tiene las tablas, el archivo puede fallar por tablas repetidas; lo más seguro es probarlo primero en una base nueva;
- en un repositorio público, GitHub permite descargar los artefactos a quien tenga acceso de lectura, es decir, a cualquiera. El respaldo solo tiene datos públicos y los errores de `etl_runs`, que se guardan sin claves.

Pasos (necesitas `psql` del cliente de PostgreSQL 18 y la cadena de conexión del rol de escritura, que no se escribe en ningún archivo del repositorio):

```powershell
# 1. Busca la corrida y descarga su artefacto
gh run list --workflow respaldo.yml --limit 5
gh run download <id de la corrida> -n respaldo-bd-<id de la corrida>

# 2. Descomprime el .sql.gz (por ejemplo con 7-Zip o con Python)
.venv\Scripts\python -c "import gzip, shutil, sys; shutil.copyfileobj(gzip.open(sys.argv[1]), open('respaldo.sql', 'wb'))" respaldo-pg-<fecha>.sql.gz

# 3. Aplica el archivo en una base vacía y revisa los datos
psql "<cadena de conexión de la base vacía>" -v ON_ERROR_STOP=1 -f respaldo.sql
```

El archivo crea las tablas, así que sobre una base que ya las tiene falla. Para restaurar la base real, primero hay que dejarla vacía (o crearla de nuevo con el mismo nombre y dueño) y después aplicar el archivo. Si la base de destino cambia de nombre o de servidor, hay que actualizar `DATABASE_URL`, `PERU_RIESGO_PG_URL` y la configuración de Hyperdrive (sección 7).

## 7. Cómo rotar las credenciales

Nunca se escribe el valor de una credencial en el repositorio, en un issue ni en un registro. Aquí solo van los nombres.

| Variable | Dónde vive | Para qué |
| --- | --- | --- |
| `DATABASE_URL` | secreto del repositorio en GitHub | cadena de conexión de PostgreSQL con el rol de escritura `peru_riesgo_etl` (ETL, alertas y respaldo) |
| `DATABASE_URL` | variable del servicio `senamhi` en Railway | conexión para S13 y S8; se arma con referencias al servicio Postgres, sin la clave escrita |
| `PERU_RIESGO_PG_URL` | variable de usuario de Windows en la PC | la cadena del rol de escritura, para consultas a mano y los scripts de respaldo de SENAMHI; ninguna corrida programada la usa |
| Configuración de Hyperdrive | Cloudflare, enlazada en `api/wrangler.jsonc` (`HYPERDRIVE`) | conexión de la API con el rol de solo lectura `peru_riesgo_lector` |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` | secretos del repositorio | ya no se usan: la base D1 se borró |
| `WEATHERAPI_KEY` | secreto del repositorio | pronóstico de WeatherAPI (S12) |
| `OPENWEATHER_KEY` | secreto del repositorio | pronóstico de OpenWeather (S14) |
| `GITHUB_TOKEN` | lo crea GitHub en cada corrida; no se guarda | permite al workflow de alertas crear, comentar y cerrar issues |
| `GITHUB_DISPATCH_TOKEN` | secreto del Worker en Cloudflare | token de grano fino `peru-riesgo-3d-disparador`: solo este repositorio, "Actions: Read and write" (más "Metadata: Read-only", que GitHub exige). **Vence el 14/12/2027** |
| `PERU_RIESGO_GH_DISPATCH` | variable de usuario de Windows en la PC | copia del mismo token, para volver a cargarlo en el Worker |

Pasos para cambiar la clave del rol de escritura:

1. En PostgreSQL, cambia la clave del rol `peru_riesgo_etl` (`ALTER ROLE peru_riesgo_etl PASSWORD '...'`, desde una sesión que no deje historial).
2. Guarda la cadena nueva en GitHub con `gh secret set DATABASE_URL`, que pide el valor en la terminal (así no queda en el historial).
3. Si usas la PC para consultas a mano, actualiza la variable de usuario `PERU_RIESGO_PG_URL` (Configuración de Windows, "Editar las variables de entorno de esta cuenta"). El servicio `senamhi` de Railway no usa esta clave: solo hay que volver a desplegarlo si cambia la del administrador de Postgres.
4. Lanza a mano "ETL sismos" y "Respaldo diario de la base" y comprueba que terminan en verde.

Para el rol de solo lectura `peru_riesgo_lector`, cambia su clave y después la de la configuración de Hyperdrive en el panel de Cloudflare (o con `npx wrangler hyperdrive update`). Luego abre `/api/v1/health` y comprueba que responde `bd: ok`. Las claves de WeatherAPI y OpenWeather se cambian igual que `DATABASE_URL`, en el panel de cada servicio.

Pasos para renovar el token del disparador (antes del 14/12/2027, o si `wrangler tail` muestra un 401 o un 403):

1. En GitHub, Settings, Developer settings, Personal access tokens, Fine-grained tokens, crea un token con el nombre `peru-riesgo-3d-disparador`, "Only select repositories" con este repositorio y solo el permiso "Actions: Read and write". El vencimiento máximo es de un año.
2. Guárdalo en la variable de usuario sin que quede en el historial:

   ```powershell
   $s = Read-Host -AsSecureString 'Token'; [Environment]::SetEnvironmentVariable('PERU_RIESGO_GH_DISPATCH', [Net.NetworkCredential]::new('', $s).Password, 'User'); Remove-Variable s
   ```

3. Cárgalo en el Worker desde la carpeta `api` (con las credenciales de despliegue de Cloudflare en el entorno):

   ```powershell
   [Environment]::GetEnvironmentVariable('PERU_RIESGO_GH_DISPATCH', 'User') | npx wrangler secret put GITHUB_DISPATCH_TOKEN
   ```

4. Espera el siguiente tramo de 15 minutos y comprueba en Actions que "ETL sismos" tiene una corrida nueva con el evento `workflow_dispatch`. Después borra el token viejo en GitHub.

## 8. Retención de registros y artefactos de Actions

El ETL ya borra las filas de `etl_runs` de más de 30 días. Para que GitHub guarde también 30 días los registros de las corridas y los artefactos, se fija una vez la retención del repositorio con la CLI de GitHub (`<dueño>/<repositorio>` es el del proyecto):

```powershell
gh api -X PUT repos/<dueño>/<repositorio>/actions/permissions/artifact-and-log-retention -F days=30
gh api repos/<dueño>/<repositorio>/actions/permissions/artifact-and-log-retention
```

La primera responde vacío (HTTP 204) si todo salió bien; la segunda muestra `days` y el máximo permitido. Se usa `-F` y no `-f` porque la API espera un número entero. Lo mismo se puede hacer en Settings, Actions, General, "Artifact and log retention". El workflow de respaldo ya fija `retention-days: 30` en su artefacto.
