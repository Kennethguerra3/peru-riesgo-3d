# Fase 6: operación y monitoreo

**Objetivo:** que el sistema avise solo cuando algo falla o entra un sismo fuerte, que la base tenga respaldo y que cualquiera pueda operarlo con un manual.

**Arquitectura:** todo en GitHub Actions y Python, reutilizando el cliente D1 del ETL (`etl/load/d1.py`: `D1Rest`, `D1Local`, `BaseD1.consultar`). Las alertas son *issues* de GitHub en el mismo repositorio: GitHub le manda un correo al dueño, sin servicios ni cuentas nuevas.

## Restricciones globales

- Repositorio público: ninguna clave, token, correo ni ruta local en archivos, issues o registros. Los mensajes de las alertas usan solo datos públicos (magnitud, lugar, hora, enlace oficial, nombre de la fuente, estado).
- Textos en español, con tildes. Horas en hora de Lima.
- Python 3.12, pruebas con `pytest` como el resto de `etl/` (`.venv/Scripts/python -m pytest -q` en Windows). TDD.
- Las lecturas de D1 no deben pasar de unas pocas miles de filas por corrida; las escrituras, de 100 por corrida.
- Autor de commits exacto, sin Co-Authored-By ni menciones a herramientas de IA: `git -c user.name="Kenneth Guerra" -c user.email="17958776+Kennethguerra3@users.noreply.github.com" commit -m "Fase 6: <qué>"`.
- No modificar `api/`, `web/`, `powerbi/` ni `fase0/`.

## 1. Alertas (`etl/alertas.py` y `.github/workflows/alertas.yml`)

- `revisar(d1: BaseD1, ahora: datetime) -> list[Alerta]` donde `Alerta` tiene `clave` (texto único y estable), `titulo` y `cuerpo` (Markdown).
  - **Fuente fallando:** una fuente cuyas últimas 3 filas en `etl_runs` (por `inicio_utc`) tienen `estado` distinto de `ok`. Clave `fuente-<fuente>`. Título `Fuente <fuente> falla desde <fecha Lima de la más antigua de las 3>`. Cuerpo con las 3 corridas (inicio, estado, error ya sin secretos) y el enlace a `etl/README.md`.
  - **Sismo rojo:** un sismo de `fact_sismos` con `zona_peru = 1`, `nivel_alerta = 'rojo'` y `fecha_utc` en las últimas 6 horas. Clave `sismo-<sismo_id>`. Título `Sismo de magnitud <mag> en <lugar> (<fecha Lima>)`. Cuerpo con magnitud, profundidad, lugar (de `dim_ubigeo`, o "en el mar, frente a ..." si `en_mar = 1`), hora de Lima, enlace oficial y el aviso "Información referencial. Consulta al IGP y a INDECI.".
- `main()`: lee la D1 con las variables `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` y `CLOUDFLARE_API_TOKEN` (como `etl/run.py`) y escribe las alertas como JSON en la ruta de `--salida`.
- `etl/publicar_alertas.py` (o un paso del workflow): para cada alerta, busca con `gh issue list --state all --search "<clave> in:body"` si ya existe un issue con esa clave (la clave va al final del cuerpo como `<!-- clave: ... -->`); si no existe, lo crea con `gh issue create --label alerta`. Una alerta de fuente que ya tiene un issue abierto no crea otro. Cuando una fuente vuelve a `ok`, se comenta y se cierra su issue abierto.
- `.github/workflows/alertas.yml`: se dispara con `workflow_run` al terminar (`completed`) cualquiera de los workflows ETL y con `workflow_dispatch`. Permisos `contents: read` e `issues: write`. Crea la etiqueta `alerta` si no existe. Usa los secretos existentes `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID` y `CLOUDFLARE_API_TOKEN`, y `GITHUB_TOKEN` para `gh`.
- Pruebas con `D1Local` y filas sintéticas: 3 fallos seguidos dan alerta y 2 no; un sismo rojo de hace 5 h da alerta y uno de hace 7 h no; un sismo rojo fuera de la zona no; claves estables; el cuerpo no contiene `token`, `Bearer` ni `cfat_`; la lógica de publicar no duplica (con `gh` simulado).

## 2. Respaldo diario (`etl/respaldo.py` y `.github/workflows/respaldo.yml`)

- Exporta la D1 con la API de exportación de Cloudflare (`POST /accounts/{account_id}/d1/database/{database_id}/export` con `output_format: "polling"`, sondeando hasta que dé la URL de descarga; comprobar el contrato exacto en la documentación de Cloudflare). Descarga el `.sql`, lo comprime en `.sql.gz` y lo deja en `respaldo/`.
- El workflow corre a diario a las `"23 6 * * *"` y a mano, y sube el archivo como artefacto con `retention-days: 30`. Nunca lo commitea.
- Si el token del ETL no tiene permiso de exportación, el workflow falla con un mensaje claro que diga qué permiso falta; el coordinador ajustará el token.
- Pruebas con un cliente HTTP simulado: sondeo hasta `complete`, error claro ante `error`, tope de 10 minutos.

## 3. Retención de registros

- `etl/run.py` ya escribe `etl_runs`. Agregar al grupo `diario` un paso que borre las filas de `etl_runs` con `inicio_utc` de más de 30 días (una sola sentencia `DELETE`, contada en escrituras).
- Documentar en el manual cómo fijar en 30 días la retención de registros y artefactos de Actions (`gh api -X PUT repos/{owner}/{repo}/actions/permissions/artifact-and-log-retention -f days=30`; comprobar la ruta en la documentación de GitHub).

## 4. Documentación

- `docs/RUNBOOK.md` (manual de operación, en lenguaje simple): qué hace cada workflow y la tarea de Windows de SENAMHI; cómo ver si algo falló (issues `alerta`, pestaña Actions, `estado/salud.json`); qué hacer si una fuente cambia de formato (correr el validador de la Fase 0 para esa fuente: `python -m fase0.validador --fuente <S#>` o el comando real que exista en `fase0/`, comprobarlo; ajustar el extractor en `etl/sources/`; correr las pruebas; volver a lanzar el workflow); cómo lanzar una carga única; cómo restaurar un respaldo (`wrangler d1 execute peru-riesgo --remote --file respaldo.sql`); cómo rotar las credenciales (nombres de variables y secretos, nunca valores).
- `README.md` en la raíz: qué es el proyecto, la arquitectura (ETL en GitHub Actions y en la PC para SENAMHI, D1, Worker con API y escena 3D, Power BI), lista de comprobación de despliegue y la tabla de variables de entorno y secretos (nombre, dónde vive, para qué), con los avisos de que la información es referencial.
