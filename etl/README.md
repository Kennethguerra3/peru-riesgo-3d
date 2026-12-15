# ETL de Perú riesgo 3D

Este paquete descarga datos públicos de sismos, El Niño, lluvia y dengue en Perú, los limpia y los guarda en una base PostgreSQL (`etl/load/pg.py`). El código de Cloudflare D1, la base con la que empezó el proyecto, sigue en `etl/load/d1.py`, pero esa base se borró el 11/12/2026: `DATABASE_URL` es obligatoria. Corre en GitHub Actions, en Python 3.12. Cada fuente se registra en `etl_runs` y su estado de salud en `source_health`.

Si una fuente no responde o cambia de formato, no se escribe nada de esa fuente y sus datos anteriores quedan intactos. Hay una excepción: el pronóstico de WeatherAPI (S12) no puede conservarse más de 24 horas por sus condiciones de uso, así que al empezar cada corrida borra las filas extraídas hace más de 24 horas, aunque la descarga falle o venga vacía.

Las descargas de S1, S2, S4b, S6, S7, S8, S12, S13, S14 y S16 pasan por `etl/common/descarga.py`: reintenta ante 429, 5xx y errores de red con esperas de 1, 2 y 4 segundos y corta cuerpos que superan el tope de tamaño de cada fuente. S3, S11 y S15 llaman a `pedir` (Fase 0) directamente: reintenta igual, pero sin ese tope salvo la sala de dengue. Si una descarga no se recupera, el resultado depende de la fuente: la mayoría queda en `fallo_fuente`; S8 usa el comunicado en PDF de SENAMHI; S13 conserva las zonas anteriores de cada aviso y avisa; S4b deja el lote vacío, con aviso, si el ZIP o el PDF supera el tamaño permitido; S12 y S14 y el WFS de S13 dejan de pedir tras el primer fallo de red para no pasarse del tiempo del job.

## Cómo correrlo en local

```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m pytest etl/tests fase0/tests -q
```

Las pruebas no usan red ni la base real: trabajan contra `D1Local`, una SQLite en memoria, y las de `PgBase` usan una conexión simulada.

Para correr un grupo contra la base hay que definir `DATABASE_URL` (ver la sección de secretos) y lanzar el módulo:

```
python -m etl.run --grupo sismos
python -m etl.cargas_unicas --carga esquema
python -m etl.salud --salida estado/salud.json
```

Los grupos válidos son `sismos`, `cada6h`, `diario`, `semanal` y `senamhi_pc`. Todos aplican primero el esquema de `etl/load/esquema.sql`, que solo crea lo que falte. Repetir una corrida con los mismos datos escribe 0 filas.

## Workflows

Los horarios de `cron` de GitHub están en UTC. Lima está cinco horas atrás.

| Workflow | Grupo | Cuándo corre (UTC) | Qué hace |
| --- | --- | --- | --- |
| `etl-sismos.yml` | `sismos` | minutos 7, 22, 37 y 52 de cada hora | USGS e IGP, y su consolidación en `fact_sismos` |
| `etl-cada6h.yml` | `cada6h` | minuto 17 cada 6 horas | pronóstico de lluvia (WeatherAPI y OpenWeather) |
| `etl-diario.yml` | `diario` | 14:43 | índices de El Niño (ICEN, NOAA), dengue diario y temperatura del mar de la DHN; al final, el paso `RETENCION` borra las filas de `etl_runs` de más de 30 días |
| `etl-semanal.yml` | `semanal` | lunes a las 15:53 | distritos del INEI y escenarios de riesgo de FONDES; después escribe `estado/salud.json` y lo sube si cambió |
| `etl-carga-unica.yml` | `carga_unica` | solo a mano | las cargas únicas y la verificación |
| `alertas.yml` | (no es un grupo) | al terminar cualquiera de los anteriores, y a mano | `python -m etl.alertas` y `python -m etl.publicar_alertas`: issues con la etiqueta `alerta` para fuentes con 3 corridas seguidas sin `ok` y sismos rojos de las últimas 6 horas |
| `respaldo.yml` | (no es un grupo) | 06:29 | `python -m etl.respaldo`: exporta la base con `pg_dump` a un `.sql.gz` y lo guarda 30 días como artefacto; si no hay `DATABASE_URL`, exporta D1 |

Los avisos de SENAMHI (S13) y el estado ENFEN (S8) forman el grupo `senamhi_pc` y no corren en GitHub: el servidor de SENAMHI no respondió a GitHub Actions en ninguna corrida del 2026-12-11 y sí responde desde una conexión en el Perú. Desde el comunicado N°18-2026 la API de ENFEN ya no trae el estado de alerta, que solo figura en el PDF que enlaza SENAMHI; desde la PC esa API responde 403 con Cloudflare y S8 toma el PDF. Hasta el 14/12/2026 S8 corría en GitHub (`etl-cada12h.yml`, ya retirado) y se quedaba en el N°17. Los trae una tarea programada de Windows en la PC del proyecto, cada 6 horas desde las 00:47 hora local, con `scripts/senamhi-pc.ps1`. Para crearla se corre una vez `scripts/instalar-tarea-senamhi.ps1`. El script lee la variable de usuario de Windows `PERU_RIESGO_PG_URL` y la pasa como `DATABASE_URL`; si no existe, usa `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` y `CLOUDFLARE_API_TOKEN` para escribir en D1. Deja su registro en `etl/_registros/`, que no se versiona. Si la PC está apagada, los avisos y el estado ENFEN no se actualizan, y la salud de S13 y S8 lo muestra como desactualizada.

Todos tienen permiso `contents: read`, salvo el semanal, que usa `contents: write` para subir `estado/salud.json`. El de alertas suma `issues: write` y usa el `GITHUB_TOKEN` que GitHub crea en cada corrida. Qué hacer ante una alerta, cómo restaurar un respaldo y cómo rotar credenciales está en el [manual de operación](../docs/RUNBOOK.md).

### Cargas únicas

Se lanzan desde GitHub con "Run workflow" y se elige la carga:

- `esquema`: crea las tablas y siembra las de referencia.
- `ubigeo`: carga `dim_ubigeo` desde los límites del INEI.
- `catalogo`: carga el catálogo sísmico revisado del IGP.
- `dengue_hist`: carga el histórico de dengue por año, semana y ubigeo.
- `igp_anio --anio AAAA`: pide al IGP los sismos reportados de ese año y los consolida en `fact_sismos` (sirve para un año que falte en el catálogo, como 2024). Los registros sin hora UTC la toman de la hora local de Perú + 5 h. Por ahora se corre a mano (`python -m etl.cargas_unicas --carga igp_anio --anio 2024`); el flujo de GitHub no la ofrece.
- `verificar`: no escribe nada; imprime el informe de `etl.verificar`.

Todas las cargas aplican primero el esquema, que solo crea lo que falte, salvo `verificar`: esa solo lee la base y no aplica el esquema (`etl.salud` tampoco).

Con PostgreSQL las cargas van completas en una corrida. Con D1, el plan gratis admite 100 000 filas escritas por día y cada índice cuenta como una escritura más; por eso, en D1, las cargas grandes respetan un cupo diario de 90 000 escrituras, lo que no entra queda para la siguiente corrida sin duplicar, y `dengue_hist` se repite hasta que su fila en `etl_runs` ya no tenga el aviso `parcial`.

### Verificación de salida

`verificar` corre `python -m etl.verificar` y lo imprime en el registro del workflow. Solo lee la base. El JSON trae:

- `pares_sismos_duplicados`: pares de `fact_sismos` de los últimos 30 días que cumplen la regla de unión (60 s y 50 km). Se espera 0.
- `claves_duplicadas`: por tabla, cuántas claves aparecen más de una vez. Se espera 0 en todas.
- `ultimas_corridas`: las últimas 3 corridas de cada fuente de cada grupo, de la más reciente a la más antigua, con `inicio_utc`, `estado`, `filas_leidas`, `filas_escritas` y `error`.

El código de salida es 0 si no hay duplicados y 1 si hay alguno o si la base no se pudo leer. El criterio de salida de la Fase 1 es: tres corridas seguidas de cada workflow en verde, 0 pares duplicados y 0 claves repetidas.

## Secretos

Se guardan como secretos del repositorio en GitHub (Settings, Secrets and variables, Actions) y llegan al código como variables de entorno con el mismo nombre. Nunca se escribe su valor en el repositorio, en el registro ni en `etl_runs`: todo texto que se registra pasa antes por un filtro que los reemplaza por `***`.

| Nombre | Para qué sirve | Quién lo usa |
| --- | --- | --- |
| `DATABASE_URL` | cadena de conexión de PostgreSQL con el rol de escritura. Si existe, el ETL escribe en PostgreSQL (`etl/load/pg.py`) y no pide las tres variables de Cloudflare | todos los workflows |
| `WEATHERAPI_KEY` | clave de WeatherAPI | `etl-cada6h.yml` |
| `OPENWEATHER_KEY` | clave de OpenWeather | `etl-cada6h.yml` |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` | eran para escribir en D1 | ya no se usan: la base D1 se borró |

No hay más variables que lea el código. Las fuentes sin clave (USGS, IGP, NOAA, INEI, entre otras) no necesitan ninguna.

## Cómo leer `etl_runs`

Cada paso de un grupo deja una fila en `etl_runs`, con estas columnas: `run_id`, `grupo`, `fuente`, `inicio_utc`, `fin_utc`, `filas_leidas`, `filas_escritas`, `estado`, `error` y `escrituras_d1`. Las fechas están en UTC.

| `estado` | Qué significa |
| --- | --- |
| `ok` | la fuente respondió y se procesó; la corrida queda en verde |
| `sin_datos` | la fuente respondió pero no trajo filas; no se tocó nada y la corrida queda en verde |
| `fallo_fuente` | la fuente no respondió o cambió de formato; no se escribió nada de ella y la corrida queda en verde |
| `descuadre` | los totales de la fuente no cuadran; la corrida termina en rojo |
| `error` | falló la escritura en la base u otro error no previsto; la corrida termina en rojo |

`filas_leidas` son las que entregó la fuente y `filas_escritas` las que de verdad cambiaron en la base: si el dato no cambió, es 0. `escrituras_d1` solo importa con D1: es lo que cobra D1 (cada fila más sus índices) y lo que se descuenta de su cupo diario. Si hay un aviso, por ejemplo una carga parcial, queda en `error` aunque el estado sea `ok`.

Consultas útiles, por ejemplo con `psql`:

```sql
-- Las últimas corridas de todos los grupos
SELECT grupo, fuente, inicio_utc, estado, filas_leidas, filas_escritas, error
FROM etl_runs ORDER BY inicio_utc DESC LIMIT 30;

-- Corridas que no terminaron bien
SELECT grupo, fuente, inicio_utc, estado, error
FROM etl_runs WHERE estado NOT IN ('ok', 'sin_datos') ORDER BY inicio_utc DESC;
```

`source_health` resume cada fuente: `ultimo_intento_utc`, `ultimo_exito_utc`, `estado`, `fecha_ultimo_dato_utc` y `desactualizada` (1 si lleva más días sin dato nuevo de los que admite esa fuente). Esa tabla es la que se publica cada semana en `estado/salud.json`, sin el texto de error.
