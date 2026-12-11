# Fase 1: ETL automático con GitHub Actions y Cloudflare D1

Fecha: 11/12/2026. Estado: listo para aprobación.

## Intención

El tablero público de Power BI debe mostrar a la población cómo avanza El Niño, los sismos que afectan al Perú y la situación del dengue, sin que nadie actualice nada a mano. La Fase 1 construye los programas que descargan los datos de las fuentes oficiales validadas en la Fase 0, los limpian y los guardan en una base de datos que se mantiene al día sola.

El PROMPT MAESTRO pedía Railway con PostgreSQL y PostGIS. La persona eligió una arquitectura gratuita: GitHub Actions corre el ETL en Python y guarda los datos en Cloudflare D1.

## Objetivos

- Descargar cada fuente con la frecuencia que su publicación justifica, sin intervención manual.
- Guardar los datos en D1 sin duplicados, con una clave natural por registro.
- Conservar el último dato válido cuando una fuente falla, y registrar la falla.
- Asignar a cada registro con coordenadas su departamento, provincia y distrito (ubigeo).
- Reutilizar los conectores de la Fase 0 en lugar de reescribirlos.

## Lo que no entra en esta fase

- La API o el Worker que entrega los datos a Power BI y a la escena 3D: es la Fase 2.
- El tablero de Power BI: es la Fase 3.
- La escena 3D: son las Fases 4 y 5.
- Alertas por correo o WhatsApp: es la Fase 6.

## Antiobjetivos (fallaría aunque funcione)

- Publicar un dato inventado o un relleno cuando una fuente no responde.
- Borrar datos buenos porque una corrida falló.
- Guardar o publicar datos de personas: filas individuales de defunciones por dengue o el usuario del funcionario de SENAMHI (`respons`).
- Saltar un control de acceso: el desafío de Cloudflare de ENFEN, el token interno de SIGRID o la clave de AppSync del IGP.
- Pasar los límites gratis de GitHub o de Cloudflare y generar cobros.
- Dejar una clave en el código, en un log, en un fixture o en un commit. El repositorio es público.

## Restricciones comprobadas

| Servicio | Límite | Fuente |
|---|---|---|
| GitHub Actions en repositorio público | Gratis y sin límite de minutos en runners estándar | docs.github.com, billing |
| GitHub Actions, evento `schedule` | Puede retrasarse en horas de carga, sobre todo al inicio de cada hora; con mucha carga algunas corridas se pierden | docs.github.com, events |
| GitHub Actions, repositorio público | Las tareas programadas se apagan tras 60 días sin actividad en el repositorio | docs.github.com, events |
| Cloudflare D1, plan gratis | 5 millones de filas leídas y 100 000 escritas por día, 500 MB por base, 10 bases | developers.cloudflare.com, D1 pricing y limits |
| Power BI Pro | Hasta 8 actualizaciones programadas por día | PROMPT MAESTRO |

Consecuencia del límite de escritura: una fila se escribe solo si es nueva o cambió. Reescribir lo mismo en cada corrida gastaría la cuota.

## Enfoques considerados

| Enfoque | A favor | En contra | Decisión |
|---|---|---|---|
| Railway con PostgreSQL y PostGIS (prompt original) | PostGIS hace el cruce con distritos; sirve directo a la API | Gasta crédito del plan de Railway cada mes | Descartado por costo |
| Cloudflare Workers con cron y D1 | Todo en Cloudflare | El plan gratis da 10 ms de CPU por ejecución: no alcanza para leer PDF ni la sala de dengue (19,8 MB). El plan pago cuesta mínimo 5 dólares al mes. Python en Workers no admite todas las librerías | Descartado |
| GitHub Actions con archivos CSV en el repositorio | Gratis y simple | Sin base de datos; habría que rehacer la Fase 2 | Descartado |
| **GitHub Actions con Cloudflare D1** | Gratis; reutiliza el Python de la Fase 0; D1 queda lista para la Fase 2 | Sin PostGIS: el cruce con distritos se hace en Python | **Elegido por la persona** |

## Arquitectura

```
GitHub Actions (repositorio público Kennethguerra3/peru-riesgo-3d)
  ├─ un workflow por grupo de frecuencia (cron en UTC, fuera del minuto 0)
  └─ etl/  (Python 3.12)
       sources/    un conector por fuente, a partir de fase0/conectores
       transform/  normalización, ubigeo, deduplicación
       load/       escritura en D1 por la API REST de Cloudflare
       common/     cliente HTTP con reintentos y espera exponencial, logs JSON, ocultar secretos
        │
        ▼
Cloudflare D1 (base "peru-riesgo", SQLite)
```

Los secretos viven en GitHub Secrets: `CLOUDFLARE_API_TOKEN` (con permiso solo de edición de D1), `CLOUDFLARE_ACCOUNT_ID`, `D1_DATABASE_ID`, `WEATHERAPI_KEY` y `OPENWEATHER_KEY`. Las credenciales de SIGRID no se usan.

## Fuentes, frecuencia y clave natural

| Fuente | Qué se guarda | Frecuencia | Clave natural |
|---|---|---|---|
| S1 USGS | Sismos del recuadro del Perú | Cada 15 min | `event_id` |
| S2 IGP CENSIS | Sismos reportados por el IGP | Cada 15 min | código del reporte IGP |
| S3 Catálogo IGP 1960-2025 (la Fase 0 comprobó que llega a 2025) | Histórico de sismos | Una vez (carga inicial) | código del catálogo |
| S4b FONDES | Intervenciones por ubigeo | Semanal | código de la intervención |
| S6 ICEN | Índice costero mensual | Diaria (el dato es mensual) | `anio + mes` |
| S7 NOAA RONI y Rnino34 | Índices ENSO | Diaria (el dato es mensual o trimestral) | `indice + anio + periodo` |
| S8 ENFEN | Estado de alerta y número de comunicado | Cada 12 h | `numero + anio` del comunicado |
| S11 INEI | Límites de departamento, provincia y distrito | Una vez | ubigeo |
| S12 WeatherAPI y S14 OpenWeather | Pronóstico de lluvia por punto | Cada 6 h | `punto + fecha_hora_pronostico + fuente` |
| S13 SENAMHI | Avisos meteorológicos y su nivel | Cada 6 h | `nro_aviso + anio` |
| S15 Dengue, sala diaria | Casos y fallecidos por departamento y distrito, forma clínica, defunciones agregadas | Diaria, después del corte de las 08:00 de Lima | `fecha_corte + ubigeo` |
| S15 Dengue, histórico 2000-2025 | Casos por semana epidemiológica y distrito | Una vez, ya agregado | `anio + semana + ubigeo` |
| S16 DHN | TSM y su anomalía en Niño 1+2 y 3.4 | Diaria | `region + fecha` |

S5 (microzonificación de Lima y Callao) es un mapa en PDF: queda como carga manual fuera del ETL.

## Reglas de transformación

- **Coordenadas:** todo en WGS84 (EPSG:4326).
- **Ubigeo:** cruce punto en polígono en Python con los límites del INEI (S11). Si un punto cae en el mar, se guarda el distrito más cercano y una marca `en_mar`.
- **Deduplicación S1 y S2:** dos sismos son el mismo si están a 60 s o menos y a 50 km o menos. El registro del IGP queda como oficial cuando existe, y se guardan `fuente` y `url_fuente`.
- **Escritura mínima:** `INSERT ... ON CONFLICT DO UPDATE ... WHERE` alguna columna cambió.
- **Dengue:** los nombres de departamento llegan con asteriscos ("TACNA****"); se limpian antes del cruce. Los totales se comparan contra la fila TOTAL y un descuadre detiene la carga de esa fuente.
- **Semáforo sísmico:** los umbrales van en una tabla configurable (`dim_nivel_alerta`), no en el código. No hay confirmación de que sean un criterio oficial del IGP.

## Resiliencia y registro

- Si una fuente falla, sus datos en D1 no se tocan.
- Cada corrida escribe una fila en `etl_runs` (fuente, inicio, fin, filas leídas, filas escritas, estado y error sin secretos).
- `source_health` guarda el último éxito por fuente; la usarán el tablero y la Fase 6.
- Contra el apagado a los 60 días, un workflow semanal guarda `estado/salud.json` en el repositorio con el resumen de `source_health`.

## Criterio de salida (del PROMPT MAESTRO)

Tres corridas seguidas de cada workflow sin error, cero duplicados en D1 y pruebas unitarias de las transformaciones en verde.

## Tablas en D1

Nombres tomados del modelo estrella del PROMPT MAESTRO (Fase 2), más las tablas de las fuentes que se sumaron en la Fase 0.

| Tipo | Tablas |
|---|---|
| Hechos del prompt | `fact_sismos`, `fact_clima_enso` (ICEN, RONI, Rnino34), `fact_estado_enfen`, `fact_escenarios_riesgo` (aquí con FONDES, porque SIGRID por mapa quedó descartado) |
| Hechos nuevos | `fact_avisos_senamhi`, `fact_pronostico_lluvia`, `fact_dengue_diario`, `fact_dengue_semanal_hist`, `fact_tsm_dhn` |
| Dimensiones | `dim_ubigeo` (sin geometría), `dim_tiempo` (zona America/Lima), `dim_nivel_riesgo`, `dim_nivel_alerta`, `dim_fuente` |
| Control | `etl_runs`, `source_health` |

## Respuestas a la revisión del diseño

- **Qué cuenta como error.** Una fuente caída o con formato cambiado no pone el workflow en rojo: queda en `etl_runs` y `source_health`, y sus datos anteriores se conservan. El workflow falla solo ante una excepción no controlada, una escritura en D1 que no se completa o un descuadre de totales. "Tres corridas sin error" se mide con esa regla.
- **Respaldos.** Se usan los que definió la Fase 0: S1 cubre a S2, el PDF de SENAMHI cubre a la API de ENFEN y S14 cubre a S12. S6 y S7 son índices distintos y no se reemplazan entre sí.
- **S16 DHN.** Entra al ETL; `source_health` la marca como desactualizada mientras la DHN no publique datos nuevos. OSTIA (Copernicus) queda fuera de esta fase porque pide una cuenta nueva.
- **Geometrías.** No van en D1. Los límites del INEI se guardan como GeoJSON simplificado en el repositorio y el ETL los usa para el cruce de ubigeo. Las zonas de los avisos de SENAMHI se guardan solo como lista de ubigeos afectados. Cómo se entregan las geometrías a la escena 3D se decide en la Fase 2.
- **Defunciones por dengue.** Solo se usan los conteos que el MINSA ya publica agregados (por departamento y por distrito). No se cruzan sexo, edad y distrito entre sí.
- **Sismos repetidos entre fuentes.** Cada fuente guarda su fila en una tabla propia (`stg_sismos_usgs`, `stg_sismos_igp`, `stg_sismos_catalogo`) y `fact_sismos` tiene una sola fila por sismo real, con el registro oficial y los enlaces a las otras fuentes. Si el IGP publica después que USGS, la fila de `fact_sismos` pasa a usar los datos del IGP. El catálogo S3 entra al mismo cruce. "Cero duplicados" se mide en `fact_sismos`.
- **Qué sismos muestra el tablero (decidido por la persona: opción A).** Se muestran los sismos en territorio peruano y en su mar hasta 200 millas náuticas (unos 370 km de la costa). En D1 se guardan todos los del recuadro de descarga, con una marca `zona_peru` (1 si entra, 0 si no) que el tablero usa como filtro. Se calcula en Python: el punto está dentro de los límites del INEI o a 370 km o menos de ellos, medido en una proyección métrica, sin contar la tierra de los países vecinos (se resta la tierra de Natural Earth, de dominio público). Es una aproximación de la zona de 200 millas, no el límite marítimo oficial, y así debe decirlo la nota del tablero.
- **Umbrales de `dim_nivel_alerta`.** Arranca por magnitud con los valores del prompt (verde menor que 4,5; amarillo de 4,5 a 5,9; rojo mayor que 5,9) y la marca "referencial, no oficial del IGP", que el tablero debe mostrar.
- **Pronósticos de WeatherAPI y OpenWeather.** Antes de construir se revisan sus términos de uso sobre guardar datos. Mientras tanto, solo se guarda el pronóstico vigente de cada punto y se reemplaza en cada corrida; no se acumula historial.

## Decisiones que quedan al constructor

- Cómo escribir en D1: la API REST de consultas o `wrangler d1 execute`, respetando los límites de tamaño de sentencia y de parámetros de D1.
- Las columnas exactas de cada tabla.
- Cómo agrupar las fuentes en workflows y en qué minuto corre cada uno.

## Decisiones tomadas sin consultar (por Claude)

- **Puntos de pronóstico:** se mantienen los cuatro de la Fase 0 (Tumbes, Piura, Lima y Cusco) mientras no se pida otra cosa.
- **Frecuencias:** las de la tabla anterior, ajustadas a cada cuánto publica cada fuente.
- **Histórico de dengue:** agregado por semana epidemiológica y distrito, por el límite de 100 000 escrituras al día y para no publicar casos individuales.
- **ENFEN desde GitHub:** si la API de ENFEN también pide el desafío de Cloudflare desde los servidores de GitHub, se usa el PDF de SENAMHI, como en la Fase 0.
