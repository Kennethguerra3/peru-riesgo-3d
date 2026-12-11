# Diccionario de datos (Fase 0)

Solo incluye campos vistos en respuestas reales del 11/12/2026. La columna "Nulos" dice lo que se observó:
- "Sí (n/N)": aparecieron nulos o vacíos en n de N registros.
- "No (0/N)": no apareció ninguno en N registros.
- "No verificado": no se revisó.

## S1: USGS FDSN (feature GeoJSON, 26 eventos)

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| id | evento_id | texto | — | No (0/26) |
| properties.mag | magnitud | decimal (llegó como float o int) | escala según tipo_magnitud | No (0/26) |
| properties.magType | tipo_magnitud | texto (`mb`, `mww`) | — | No (0/26) |
| properties.place | lugar | texto | — | No (0/26) |
| properties.time | fecha_hora_utc | timestamp UTC | epoch en ms | No (0/26) |
| properties.updated | actualizado_utc | timestamp UTC | epoch en ms | No (0/26) |
| properties.tz | (descartar) | null | — | Sí (26/26) |
| properties.url | url_evento | texto | — | No (0/26) |
| properties.detail | url_detalle | texto | — | No (0/26) |
| properties.felt | n_reportes_sentido | entero | — | Sí |
| properties.cdi | intensidad_cdi | decimal | — | Sí |
| properties.mmi | intensidad_mmi | decimal | — | Sí |
| properties.alert | alerta_pager | texto | — | Sí |
| properties.status | estado_revision | texto (`reviewed`) | — | No (0/26) |
| properties.tsunami | indicador_tsunami | entero 0/1 | — | No (0/26) |
| properties.sig | significancia | entero | — | No (0/26) |
| properties.net | red | texto | — | No (0/26) |
| properties.code | codigo_red | texto | — | No (0/26) |
| properties.ids | ids_asociados | texto (lista separada por comas) | — | No (0/26) |
| properties.sources | fuentes | texto (lista separada por comas) | — | No (0/26) |
| properties.types | tipos_producto | texto (lista separada por comas) | — | No (0/26) |
| properties.nst | n_estaciones | entero | — | No (0/26) |
| properties.dmin | distancia_min_estacion | decimal | grados | No (0/26) |
| properties.rms | rms_residual | decimal | s | No (0/26) |
| properties.gap | brecha_azimutal | entero | grados | No (0/26) |
| properties.type | tipo_evento | texto (`earthquake`) | — | No (0/26) |
| properties.title | titulo | texto | — | No (0/26) |
| geometry.coordinates[0] | longitud | decimal | grados | No (0/26) |
| geometry.coordinates[1] | latitud | decimal | grados | No (0/26) |
| geometry.coordinates[2] | profundidad_km | decimal | km | No (0/26) |
| count (endpoint count) | n_eventos | entero | — | No |
| maxAllowed (endpoint count) | max_permitido | entero | — | No |

## S2: IGP CENSIS

`/api/ultimo-sismo/ajaxb/{año}`: 858 registros.

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| codigo | codigo_igp | texto ("2026-0858") | — | No (0/858) |
| idlistasismos | id_lista | entero | — | No (0/858) |
| fecha_utc + hora_utc | fecha_hora_utc | timestamp UTC: fecha de `fecha_utc` + hora de `hora_utc` (llega con fecha 1970-01-01) | — | No (0/858) |
| fecha_local + hora_local | fecha_hora_lima | timestamp America/Lima: misma regla. La `Z` es engañosa | — | No (0/858) |
| latitud | latitud | decimal (llega como texto) | grados | No (0/858) |
| longitud | longitud | decimal (llega como texto) | grados | No (0/858) |
| magnitud | magnitud | decimal (llega como texto) | tipo no indicado | No (0/858) |
| profundidad | profundidad_km | entero | km (supuesto, no verificado) | No (0/858) |
| referencia | referencia | texto | — | No (0/858) |
| intensidad | intensidad_texto | texto ("II-III Junín") | — | Sí (129/858) |
| numero_reporte | numero_reporte | entero | — | No (0/858) |
| reporte_acelerometrico_pdf | url_reporte_acelerometrico | texto (URL) | — | No (0/858) |
| publicado | publicado | texto ("1") | — | No (0/858) |
| createdAt | creado_utc | timestamp UTC | — | No (0/858) |
| updatedAt | actualizado_utc | timestamp UTC | — | No (0/858) |
| id_pdf_tematico | id_pdf_tematico | entero (siempre 0) | — | No (0/858) |
| referencia2, referencia3 | (descartar) | null | — | Sí (858/858) |
| tipomagnitud, mapa, informe | (descartar) | texto vacío | — | Sí (858/858, vacío) |

`/api/ultimo-sismo`: 1 registro observado. `fecha_hora` es hora LOCAL de Lima aunque lleve el sufijo `Z`.

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| id | id_evento_igp | entero | No (0/1) |
| codigo | codigo_igp | texto | No (0/1) |
| numero | numero_reporte | entero | No (0/1) |
| fecha_hora | fecha_hora_lima | timestamp (local con `Z` engañosa) | No (0/1) |
| magnitud | magnitud | decimal (llega como texto) | No (0/1) |
| referencia | referencia | texto | No (0/1) |
| superficie | (sin uso conocido) | null | Sí (1/1) |
| latitud | latitud | decimal (llega como texto) | No (0/1) |
| longitud | longitud | decimal (llega como texto) | No (0/1) |
| profundidad | profundidad_km | entero | No (0/1) |
| intensidades | intensidad_texto | texto | No (0/1) |
| tipo_evento | tipo_evento | texto ("P") | No (0/1) |
| created_at | creado_utc | timestamp UTC | No (0/1) |
| simulacro | es_simulacro | entero 0/1 | No (0/1) |
| mapa_sismico_url | url_mapa_sismico | texto | No (0/1) |
| mapa_acelerometrico_url | url_mapa_pga | texto | No (0/1) |

`/api/ultimo-sismo/inicio`:

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| numSismosPorMes | sismos_por_mes | lista de 12 enteros | No |
| numSismosTotal | total_sismos_anio | entero | No |
| anho | anio | texto | No |

## S3: Catálogo sísmico IGP (CSV `;`, UTF-8, 24 289 filas, sin celdas vacías)

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| ID | id_catalogo | entero | — | No (0/24289) |
| FECHA_UTC | fecha_utc | fecha AAAAMMDD | — | No |
| HORA_UTC | hora_utc | hora HHMMSS (1 a 6 dígitos: rellenar con ceros a la izquierda) | — | No |
| LATITUD | latitud | decimal | grados | No |
| LONGITUD | longitud | decimal | grados | No |
| PROFUNDIDAD | profundidad_km | entero | km (no verificado: no se leyó el diccionario XLSX) | No |
| MAGNITUD | magnitud | decimal | tipo no indicado | No |
| FECHA_CORTE | fecha_corte | texto. Valores: 20223006 (no es AAAAMMDD válida), 20231910, 20240101, 20260528 | — | No |

## S4: SIGRID ArcGIS (solo metadatos de capa; no se vieron datos de capas de riesgo)

| Campo origen (layer `?f=json`) | Campo destino | Tipo | Nulos |
|---|---|---|---|
| id | capa_id | entero | No verificado |
| name | capa_nombre | texto | No verificado |
| type | tipo_capa | texto | No verificado |
| geometryType | tipo_geometria | texto | No verificado |
| capabilities | capacidades | texto (lista separada por comas) | No verificado |
| maxRecordCount | max_registros | entero | No verificado |
| supportedQueryFormats | formatos_consulta | texto | No verificado |
| sourceSpatialReference.latestWkid | wkid | entero | No verificado |
| fields[].name / fields[].type | campos | lista | No verificado |
| error.code / error.message (499) | error_codigo / error_mensaje | entero / texto | — |

## S4b: FONDES, PDF de la biblioteca SIGRID, 1893 filas

Tabla de 7 columnas en las 32 páginas. El conector agrega `reparada`.

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| N° | n_fila | entero (numeración continua) | — | No (0/1893) |
| DEPARTAMENTO | departamento | texto en mayúsculas | — | No (0/1893) |
| PROVINCIA | provincia | texto en mayúsculas | — | No (0/1893) |
| DISTRITO | (no usar: tomar el nombre del INEI por ubigeo) | texto; en filas reparadas puede quedar sin espacios | — | No (0/1893) |
| UBIGEO | ubigeo | texto de 6 dígitos | — | No (0/1893), con 5 reparados |
| NIVEL DE PELIGRO Y/O RIESGO SIGRID | nivel_peligro_riesgo | texto: Muy Bajo, Bajo, Medio, Alto, Muy Alto | — | No (0/1893) |
| DOCUMENTO SUSTENTO | documento_sustento | texto (oficio de CENEPRED, documento de ANA, estudio u otro) | — | Sí (1/1893) |
| (calculado) | fila_reparada | booleano | — | No |
| "Actualizado al 05 de noviembre del 2026" (página 1) | fecha_actualizacion | fecha | — | No |

## S5: SIGRID documento 21520

Sin campos de datos; es un PDF. Metadatos que se guardan:

| Campo origen | Campo destino |
|---|---|
| URL final | url_archivo |
| Content-Type | tipo_contenido |
| Content-Length | tamano_bytes |
| Last-Modified | fecha_modificacion |

## S6: ICEN (texto plano; comentarios con `%`; 921 filas)

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| yy | anio | entero | — | No (0/921) |
| mm | mes | entero 1-12 | — | No (0/921) |
| ICEN | icen | decimal | no indicada en el archivo | No (0/921) |

## S7: NOAA CPC

RONI: 922 filas, encabezado `SEAS YR ANOM`. Rnino34: 924 filas, encabezado `YR MTH ANOM`.

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| SEAS (RONI) | temporada | texto: trimestre móvil (DJF…NDJ) | — | No |
| YR | anio | entero | — | No |
| MTH (Rnino34) | mes | entero 1-12 | — | No |
| ANOM | anomalia | decimal | no indicada en el archivo | No |

## S8: ENFEN (campos derivados del PDF del comunicado)

| Origen (texto del PDF o enlace) | Campo destino | Tipo | Nulos |
|---|---|---|---|
| "COMUNICADO OFICIAL ENFEN N°21-2026" | numero_comunicado, anio_comunicado | entero | No |
| "30 noviembre 2026" | fecha_comunicado | fecha | No |
| "Alerta de El Niño Costero" | estado_alerta | texto (catálogo de 5 estados) | No |
| línea literal | frase_literal | texto | No |
| href del enlace | url_pdf | texto | No |

## S8 (respaldo): API de WordPress de ENFEN

Hoy no disponible desde el ETL por el desafío de Cloudflare. Campos vistos con curl el 11/12/2026 en `/wp-json/wp/v2/posts` (3 entradas del fixture):

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| title.rendered ("COMUNICADO OFICIAL ENFEN N°20- 2026") | numero_comunicado, anio_comunicado | entero | No (0/3) |
| date | fecha_publicacion | fecha y hora (sin zona) | No (0/3) |
| link | url_comunicado | texto | No (0/3) |
| content.rendered | estado_alerta (mismo detector que el PDF) | HTML a texto | No (0/3) |

## S11: Límites (DBF del IGN, WGS 84) y ubigeo del INEI

DEPARTAMENTOS.dbf: 25 registros.

| Campo origen | Campo destino | Tipo (DBF) | Nulos |
|---|---|---|---|
| OBJECTID | objectid | N(10) | No verificado |
| CODDEP | cod_departamento | C(2) | No verificado |
| DEPARTAMEN | departamento | C(50) | No verificado |
| CAPITAL | capital | C(50) | No verificado |
| FUENTE | fuente | C(50) | No verificado |

DISTRITOS.dbf: 1891 registros.

| Campo origen | Campo destino | Tipo (DBF) | Nulos |
|---|---|---|---|
| OBJECTID_1 | objectid | N(10) | No verificado |
| UBIGEO | ubigeo | C(6) | No verificado |
| CODDEP | cod_departamento | C(2) | No verificado |
| DEPARTAMEN | departamento | C(50) | No verificado |
| CODPROV | cod_provincia | C(2) | No verificado |
| PROVINCIA | provincia | C(50) | No verificado |
| CODDIST | cod_distrito | C(2) | No verificado |
| DISTRITO | distrito | C(50) | No verificado |
| CAPITAL | capital | C(50) | No verificado |
| FUENTE | fuente | C(50) | No verificado |

UBIGEOS_2022_1891_distritos.csv (Latin-1, separador `;`, 1891 filas con código y 16 notas al pie sin código, que se descartan):

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| IDDIST | ubigeo | texto de 6 caracteres | Sí, en las 16 filas de notas |
| NOMBDEP | departamento | texto | Sí, en las 16 filas de notas |
| NOMBPROV | provincia | texto | Sí, en las 16 filas de notas |
| NOMBDIST | distrito | texto | Sí, en las 16 filas de notas |
| NOM_CAPITAL (LEGAL) | capital_legal | texto | Sí, en las 16 filas de notas |
| COD_ REG_NAT | cod_region_natural | texto o entero | Sí, en las 16 filas de notas |
| REGION NATURAL | region_natural | texto | Sí, en las 16 filas de notas |

## S12: WeatherAPI, `forecast.json?days=3&alerts=yes`

Se guardan solo los campos que usa el tablero. La respuesta trae más (por ejemplo, unidades en grados Fahrenheit y millas), que se descartan. El validador comprobó que cada campo existe en los 4 puntos, pero no contó valores nulos: por eso la columna dice "Presente".

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| location.name, location.region, location.country | localidad, region, pais | texto | — | Presente |
| location.lat, location.lon | latitud, longitud | decimal | grados | Presente |
| location.localtime | hora_local_consulta | texto AAAA-MM-DD HH:MM (America/Lima) | — | Presente |
| forecastday[].date | fecha | fecha | — | Presente |
| day.totalprecip_mm | lluvia_dia_mm | decimal | mm | Presente |
| day.daily_chance_of_rain | prob_lluvia_dia | entero | % | Presente |
| day.maxtemp_c, day.mintemp_c | temp_max_c, temp_min_c | decimal | °C | Presente |
| day.maxwind_kph | viento_max_kph | decimal | km/h | Presente |
| hour[].time_epoch | fecha_hora_utc | timestamp | epoch en s | Presente |
| hour[].precip_mm | lluvia_hora_mm | decimal | mm | Presente |
| hour[].chance_of_rain | prob_lluvia_hora | entero | % | Presente |
| hour[].temp_c, hour[].wind_kph | temp_c, viento_kph | decimal | °C, km/h | Presente |
| alerts.alert[] | (sin uso: vino vacía en los 4 puntos) | lista | — | Sí (4/4 vacías) |

## S13: avisos SENAMHI

Lista `AVMET_FILAS` de la página (981 filas). Cada fila es una lista de 10 posiciones, sin nombres:

| Posición | Campo destino | Tipo | Ejemplo real | Nulos |
|---|---|---|---|---|
| 0 | estado_aviso | texto: `v` vigente (4), `e` (3, significado no documentado) o vacío (histórico) | `e` | Sí (974/981): vacío = histórico |
| 1 | id_aviso | texto | `29443` | No (0/981) |
| 2 | anio | entero | 2026 | No (0/981) |
| 3 | titulo | texto | "INCREMENTO DE VIENTO EN LA COSTA" | No (0/981) |
| 4 | numero_aviso | entero | 512 | No (0/981) |
| 5 | fecha_emision | fecha | 2026-12-10 | No (0/981) |
| 6 | fecha_inicio | fecha | 2026-12-12 | No (0/981) |
| 7 | fecha_fin | fecha | 2026-12-14 | No (0/981) |
| 8 | duracion_horas | entero o texto | 72 | No (0/981) |
| 9 | nivel | entero: 1 NIVEL 1, 2 AMARILLO, 3 NARANJA, 4 ROJO (según `AVMET_NIVELES`) | 3 | No (0/981) |

El conector exige el número de posiciones y el tipo de cada una en todas las filas. Si una no cumple, el formato se da por cambiado.

Zonas del WFS (`g_aviso:view_aviso`, MultiPolygon en EPSG:4326). Propiedades de la zona guardada en el fixture:

| Campo origen | Campo destino | Tipo | Ejemplo real |
|---|---|---|---|
| nro_aviso, nro_mapa | numero_aviso, numero_mapa | entero | 512, 1 |
| nivel | nivel_zona | texto ("Nivel 2") | "Nivel 2" |
| fecha_emi | fecha_emision | texto con `Z` | "2026-12-10Z" |
| fech_ini, fech_fin | vigencia_inicio_utc, vigencia_fin_utc | timestamp UTC | "2026-12-12T05:00:00Z" |
| cod_fen, cod_even | cod_fenomeno, cod_evento | texto | "10", "03" |
| gid, cod_sede, pub, cap | (descartar) | entero o texto | — |
| respons | (descartar: nombre de usuario de un funcionario) | texto | — |

## S14: OpenWeatherMap, `/data/2.5/forecast?units=metric`

40 pasos de 3 horas por punto. Campos del fixture de Piura (4 pasos):

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| city.name, city.country | localidad, pais | texto | — | No |
| city.coord.lat, city.coord.lon | latitud, longitud | decimal | grados | No |
| list[].dt | fecha_hora_utc | timestamp | epoch en s | No (0/4) |
| list[].pop | prob_lluvia | decimal 0 a 1 | fracción | No (0/4) |
| list[].rain.3h | lluvia_3h_mm | decimal | mm | Sí (3/4): falta cuando no llueve, se toma como 0 |
| list[].main.temp | temp_c | decimal | °C | No (0/4) |
| list[].main.humidity | humedad | entero | % | No (0/4) |
| list[].wind.speed | viento_ms | decimal | m/s | No (0/4) |
| list[].weather[0].description | descripcion | texto en inglés | — | No (0/4) |

## S15: dengue, CDC MINSA

Excel incrustados en la sala del 10/12/2026. Ninguno trae ubigeo: el cruce es por nombre con la tabla del INEI. No hubo celdas vacías en ninguna tabla.

`indicadores_dengue_diario.xlsx` (29 departamentos o ámbitos más la fila TOTAL):

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| N° | (descartar) | entero | — | No (0/30) |
| Departamento | departamento | texto; puede traer asteriscos de nota ("TACNA****") | — | No (0/30) |
| Confirmados | casos_confirmados | entero | casos | No (0/30) |
| Probables | casos_probables | entero | casos | No (0/30) |
| Total de casos | casos_total | entero | casos | No (0/30) |
| % | pct_del_total | decimal | % | No (0/30) |
| Incidencia x 100 mil | incidencia | decimal | casos por 100 000 hab. | No (0/30) |
| En investigación | fallecidos_en_investigacion | entero | personas | No (0/30) |
| Relacionados a dengue | fallecidos_relacionados | entero | personas | No (0/30) |
| Total de fallecidos | fallecidos_total | entero | personas | No (0/30) |
| % de fallecidos | pct_fallecidos | decimal | % | No (0/30) |
| Letalidad (%) | letalidad | decimal | % | No (0/30) |

`indicadores_dengue_diario_distrito.xlsx` (599 distritos):

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| Departamento, Provincia, Distrito | departamento, provincia, distrito | texto | — | No (0/599) |
| Casos* | casos_total | entero | casos | No (0/599) |
| Incidencia* x100mil | incidencia | decimal | casos por 100 000 hab. | No (0/599) |
| Fallecidos* | fallecidos_total | entero | personas | No (0/599) |

`casos_dengue_forma_clinica.xlsx` (599 distritos):

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| Departamento, Provincia, Distrito | departamento, provincia, distrito | texto | No (0/599) |
| Con signos de alarma | casos_con_alarma | entero | No (0/599) |
| Sin signos de alarma | casos_sin_alarma | entero | No (0/599) |
| Grave | casos_graves | entero | No (0/599) |
| Total | casos_total | entero | No (0/599) |

`defunciones_dengue.xlsx` (236 fallecidos, una fila por persona). Para un tablero público se publica solo agregado, nunca la fila individual:

| Campo origen | Campo destino | Tipo | Nulos |
|---|---|---|---|
| edad | (solo para agregar por grupo) | entero | No (0/236) |
| sexo | sexo | texto F/M | No (0/236) |
| grupo_edad | grupo_edad | texto ("Joven (18 - 29 años)") | No (0/236) |
| departamento, provincia, distrito | departamento, provincia, distrito | texto | No (0/236) |
| tipo_dx | tipo_diagnostico | texto: C confirmado, P probable | No (0/236) |
| diagnostic | codigo_cie10 | texto ("A97.2") | No (0/236) |
| fecha_def | fecha_defuncion | número de serie de Excel (46346 = 19/11/2026) | No (0/236) |
| "Acumulado al 10-12-2026 Hora de corte: 08:00" (texto de la página) | fecha_corte, hora_corte | fecha y hora de Lima | No |

Histórico de datos abiertos (`datos_abiertos_vigilancia_dengue_2000_2025_0.csv`, una fila por caso). Columnas leídas en las primeras filas: departamento, provincia, distrito, localidad, enfermedad, ano, semana, diagnostic, tipo_dx, diresa, ubigeo, localcod, edad, tipo_edad y sexo. Nulos: no verificado, porque no se descargó el archivo completo.

## S16: DHN FEN-SAT, `data/kpis_oceano.json`

Una entrada por región (`nino12` y `nino34`), con 119 días en cada serie.

| Campo origen | Campo destino | Tipo | Unidad | Nulos |
|---|---|---|---|---|
| generado | generado_utc | timestamp UTC | — | No |
| fuente | fuente | texto ("Copernicus Marine - OSTIA L4 NRT ...") | — | No |
| regiones.{region}.tsm[].fecha, .valor | fecha, tsm | fecha, decimal | °C | No (0/119) |
| regiones.{region}.atsm[].fecha, .valor | fecha, anomalia_tsm | fecha, decimal | °C | No (0/119) |
| regiones.{region}.tsm_actual, atsm_actual | (redundante con el último día de la serie) | decimal | °C | No |
| regiones.{region}.atsm_mensual | (descartar: promedio de los días del mes en curso) | objeto | — | No |

