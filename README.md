<p align="center">
  <img src="docs/img/banner.jpeg" alt="Perú riesgo 3D: sismos y El Niño en el Perú, con datos abiertos de sismos, El Niño, lluvia y dengue" width="100%">
</p>

# Perú riesgo 3D

Tablero público sobre sismos y El Niño en el Perú. Reúne datos abiertos de sismos (USGS e IGP), del fenómeno El Niño (ICEN, NOAA, ENFEN y la temperatura del mar de la DHN), de lluvia (SENAMHI, WeatherAPI y OpenWeather), de dengue y de escenarios de riesgo. Todo se guarda en una base y se consulta por una API pública de solo lectura.

> **Información referencial.** No reemplaza las alertas oficiales del IGP ni de INDECI. Los colores de alerta por magnitud son referenciales, no oficiales del IGP. La zona de 200 millas es aproximada y no es el límite marítimo oficial. Ante un sismo o una emergencia, sigue a las fuentes oficiales.

## Cómo funciona

```
Fuentes públicas ──► ETL en Python (GitHub Actions) ─────┐
SENAMHI ───────────► ETL en la PC del proyecto ──────────┤
                                                         ▼
                                PostgreSQL 18 (base peru-riesgo-3d)
                                                         │
                                                         ▼  Hyperdrive
                                  Worker de Cloudflare: API de solo lectura
```

| Pieza | Qué hace | Dónde está |
| --- | --- | --- |
| ETL | Descarga cada fuente en su horario y escribe en PostgreSQL. Cada corrida queda en `etl_runs` y la salud de cada fuente en `source_health`. | [`etl/`](etl/README.md) |
| SENAMHI en la PC | El servidor de SENAMHI no responde a GitHub Actions, así que sus avisos los trae una tarea programada de Windows. | `scripts/senamhi-pc.ps1` |
| Base | PostgreSQL 18 en un proyecto propio de Railway (no comparte servidor con otras aplicaciones), con un rol de escritura para el ETL y uno de solo lectura para la API. La API llega a ella por Cloudflare Hyperdrive. | `etl/load/esquema.sql` |
| API | Solo lectura (`/api/v1/...`), con caché, CORS restringido y límite de solicitudes. | `api/` |
| Operación | Alertas como issues de GitHub, respaldo diario de la base con `pg_dump` y retención de 30 días. | [Manual de operación](docs/RUNBOOK.md) |

El proyecto empezó con Cloudflare D1. Esa base se borró el 11/12/2026 tras la migración. La API solo usa D1 en local para sus pruebas; el ETL conserva el código de D1, pero sin `DATABASE_URL` no tiene a dónde escribir.

La escena 3D y el tablero de Power BI no forman parte de este repositorio.

## Lista de comprobación de despliegue

1. Crear en el servidor PostgreSQL la base `peru-riesgo-3d`, con un rol de escritura (ETL) y uno de solo lectura (API).
2. Crear en Cloudflare una configuración de Hyperdrive con la cadena de conexión del rol de solo lectura y anotar su identificador en `api/wrangler.jsonc` (enlace `HYPERDRIVE`).
3. Guardar los secretos del repositorio en GitHub (tabla de abajo); `DATABASE_URL` lleva la cadena del rol de escritura.
4. Lanzar "ETL carga única" con `esquema`, `ubigeo` y `catalogo`. Al día siguiente, `dengue_hist` hasta que termine.
5. Comprobar que los workflows programados corren en verde (pestaña Actions) y lanzar `verificar`.
6. En la PC del proyecto: definir las variables de usuario de Windows y correr una vez `scripts/instalar-tarea-senamhi.ps1`.
7. Desplegar el Worker con `npx wrangler deploy` dentro de `api/`.
8. Abrir `/api/v1/health` y comprobar que responde.
9. Lanzar a mano "Respaldo diario de la base" y "Alertas" y comprobar que terminan en verde.
10. Fijar en 30 días la retención de registros y artefactos de Actions ([manual, sección 8](docs/RUNBOOK.md#8-retención-de-registros-y-artefactos-de-actions)).
11. Conectar Power BI a las tablas CSV de la API (`/api/v1/tablas/{nombre}.csv`).

## Variables de entorno y secretos

Solo se guardan los nombres; los valores nunca van al repositorio.

| Nombre | Dónde vive | Para qué |
| --- | --- | --- |
| `DATABASE_URL` | secreto del repositorio en GitHub | cadena de conexión de PostgreSQL con el rol de escritura (ETL, alertas y respaldo) |
| `PERU_RIESGO_PG_URL` | variable de usuario de Windows en la PC | la misma cadena, para la tarea de SENAMHI |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` | secretos del repositorio | ya no se usan: la base D1 se borró |
| `WEATHERAPI_KEY` | secreto del repositorio | pronóstico de WeatherAPI (S12) |
| `OPENWEATHER_KEY` | secreto del repositorio | pronóstico de OpenWeather (S14) |
| `GITHUB_TOKEN` | lo crea GitHub en cada corrida | crear, comentar y cerrar los issues de alerta |
| `ORIGENES_PERMITIDOS` | `vars` de `api/wrangler.jsonc` (no es secreto) | orígenes que pueden llamar a la API desde el navegador |

Para desplegar el Worker, Wrangler lee `CLOUDFLARE_API_TOKEN` y `CLOUDFLARE_ACCOUNT_ID` del entorno local de quien despliega. Puede ser un token distinto del que usa el ETL, y necesita permisos sobre Workers.

Cómo cambiar una credencial: [manual, sección 7](docs/RUNBOOK.md#7-cómo-rotar-las-credenciales).

## Pruebas

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest -q
```

Las pruebas no usan red ni la base real.
