# Perú riesgo 3D

Tablero público sobre sismos y El Niño en el Perú. Junta datos abiertos de sismos (USGS, IGP), del fenómeno El Niño (ICEN, NOAA, ENFEN, temperatura del mar de la DHN), de lluvia (SENAMHI, WeatherAPI, OpenWeather), de dengue y de escenarios de riesgo, y los muestra en una escena 3D en la web y en Power BI.

> **Información referencial.** No reemplaza las alertas oficiales del IGP ni de INDECI. Los colores de alerta por magnitud son referenciales, no oficiales del IGP. La zona de 200 millas es aproximada y no es el límite marítimo oficial. Ante un sismo o una emergencia, sigue a las fuentes oficiales.

## Arquitectura

```
Fuentes públicas ──► ETL en Python (GitHub Actions) ──┐
SENAMHI ─────────► ETL en la PC del proyecto ──────────┤
                                                      ▼
                                          Cloudflare D1 (base peru-riesgo)
                                                      │
                                                      ▼
                          Worker de Cloudflare: API de solo lectura + escena 3D
                                     │                          │
                                     ▼                          ▼
                         página web (Three.js)       Power BI (tablas CSV)
```

- **ETL** (`etl/`): Python 3.12. Corre en GitHub Actions con horarios distintos por grupo de fuentes y escribe en D1 por su API HTTP. Cada corrida queda en `etl_runs` y la salud de cada fuente en `source_health`. Detalle en [`etl/README.md`](etl/README.md).
- **SENAMHI en la PC**: el servidor de SENAMHI no responde a GitHub Actions, así que sus avisos los trae una tarea programada de Windows (`scripts/senamhi-pc.ps1`).
- **D1**: la base SQLite de Cloudflare. El esquema está en `etl/load/esquema.sql`.
- **Worker** (`api/`): API de solo lectura (`/api/v1/...`) con caché, CORS restringido y límite de solicitudes. Sirve también la escena 3D.
- **Escena 3D** (`web/`): Vite, TypeScript y Three.js. Su compilación queda en `api/public/`.
- **Power BI** (`powerbi/`): lee las tablas CSV de `/api/v1/tablas/{nombre}.csv`.
- **Visual de Power BI** (`pbiviz/`): visual personalizado que dibuja en 3D los sismos filtrados del informe con el núcleo de la escena web (`web/src/nucleo/`). No hace llamadas de red. Detalle en [`pbiviz/README.md`](pbiviz/README.md).
- **Operación**: alertas como issues de GitHub, respaldo diario de D1 y retención de 30 días. Todo en el [manual de operación](docs/RUNBOOK.md).

## Lista de comprobación de despliegue

1. Crear la base D1 `peru-riesgo` (`npx wrangler d1 create peru-riesgo`) y anotar su identificador en `api/wrangler.jsonc`.
2. Crear en Cloudflare un token con el permiso de cuenta «D1: Edit».
3. Guardar los secretos del repositorio en GitHub (tabla de abajo).
4. Lanzar "ETL carga única" con `esquema`, `ubigeo` y `catalogo`; al día siguiente, `dengue_hist` hasta que termine.
5. Comprobar que los workflows programados corren en verde (pestaña Actions) y lanzar `verificar`.
6. En la PC del proyecto: definir las variables de usuario de Windows y correr una vez `scripts/instalar-tarea-senamhi.ps1`.
7. Compilar la escena (`npm run build` en `web/`) y desplegar el Worker (`npx wrangler deploy` en `api/`).
8. Abrir `/api/v1/health` y la página pública y comprobar que responden.
9. Lanzar a mano "Respaldo diario de D1" y "Alertas" y comprobar que terminan en verde.
10. Fijar en 30 días la retención de registros y artefactos de Actions ([manual, sección 8](docs/RUNBOOK.md#8-retención-de-registros-y-artefactos-de-actions)).
11. Conectar Power BI a las tablas CSV y publicar el reporte.

## Variables de entorno y secretos

Solo se guardan los nombres; los valores nunca van al repositorio.

| Nombre | Dónde vive | Para qué |
| --- | --- | --- |
| `CLOUDFLARE_API_TOKEN` | secreto del repositorio en GitHub; variable de usuario de Windows en la PC | escribir y leer D1 (ETL, alertas, respaldo) |
| `CLOUDFLARE_ACCOUNT_ID` | secreto del repositorio; variable de usuario de Windows | cuenta de Cloudflare |
| `D1_DATABASE_ID` | secreto del repositorio; variable de usuario de Windows | base D1 que usa el ETL |
| `WEATHERAPI_KEY` | secreto del repositorio | pronóstico de WeatherAPI (S12) |
| `OPENWEATHER_KEY` | secreto del repositorio | pronóstico de OpenWeather (S14) |
| `GITHUB_TOKEN` | lo crea GitHub en cada corrida | crear, comentar y cerrar los issues de alerta |
| `ORIGENES_PERMITIDOS` | `vars` de `api/wrangler.jsonc` (no es secreto) | orígenes que pueden llamar a la API desde el navegador |
| `VITE_API_BASE` | al compilar `web/` (no es secreto) | URL de la API para la escena; vacía usa el mismo origen |

Para desplegar el Worker, Wrangler lee `CLOUDFLARE_API_TOKEN` y `CLOUDFLARE_ACCOUNT_ID` del entorno local de quien despliega; puede ser un token distinto del que usa el ETL y necesita permisos sobre Workers.

Cómo cambiar una credencial: [manual, sección 7](docs/RUNBOOK.md#7-cómo-rotar-las-credenciales).

## Pruebas

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest -q
```

Las pruebas no usan red ni la base real.
