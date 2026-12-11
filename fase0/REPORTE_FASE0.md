# Reporte de la Fase 0: validación de fuentes públicas

Proyecto: dashboard público de gestión del riesgo de desastres en Perú (sismos, El Niño, lluvias y dengue).
Ejecución: 11/12/2026, 08:31 (hora de Lima), 13:31 UTC. Duró 119,5 s.
Evidencia completa: `fase0/source_validation_report.json` (cada petición con status, latencia, SSL, Content-Type y tamaño) y `fase0/salidas/ejecucion_validador.log`.

## Resultado

**El criterio de salida se cumple.** La regla es que S1 y S7 queden en APTA, que S4b quede en APTA o APTA CON FALLBACK y que haya una decisión documentada para S2, S6 y S8. En esta ejecución S1 y S7 quedaron en APTA y S4b en APTA CON FALLBACK. Las decisiones para S2, S6 y S8 están más abajo.

S4b (PDF FONDES de la biblioteca SIGRID) reemplaza a S4 (SIGRID ArcGIS REST) como fuente del riesgo por distrito, porque S4 pide token para todas sus capas.

Tabla 1. Veredicto por fuente

| Fuente | Veredicto | HTTP | Latencia | SSL | Content-Type | Tamaño | Registros | Registro más reciente | Motivo |
|---|---|---|---|---|---|---|---|---|---|
| S1 USGS FDSN | **APTA** | 200 | 393 ms | Válido | application/json | 18 839 B | 26 eventos | 10/12/2026 13:16 UTC (08:16 Lima) | GeoJSON validado contra el modelo; `count` = 26 coincide con `query`. |
| S2 IGP CENSIS | **APTA CON FALLBACK** | 200 | 96 ms | Válido | application/json | 596 871 B | 858 sismos (2026) | 10/12/2026 23:49 UTC (18:49 Lima) | API interna hallada en los bundles JS; 858 de 858 registros válidos. No está documentada. Fallback: S1. |
| S3 Catálogo sísmico IGP | **APTA** | 200 | 675 ms | Válido | application/octet-stream | 1 318 883 B | 24 289 filas | 31/12/2025 | CSV histórico 1960-2025 descargado y leído. `package_search` no existe (404). |
| S4 SIGRID ArcGIS REST | **DESCARTADA** | 200 | 78 ms | Válido | application/json | 193 B | 3 capas de ejemplo | — | Carpetas temáticas vacías para el acceso anónimo; los 7 servicios de SIGRID responden `499 Token Required`. La reemplaza S4b. |
| S4b FONDES (SIGRID) | **APTA CON FALLBACK** | 200 | 101 ms | Válido | application/x-zip-compressed | 485 446 B | 1893 distritos | Actualizado al 05/11/2026 | PDF de 32 páginas con el nivel de peligro o riesgo por distrito; 25 departamentos y 5 filas reparadas. |
| S5 SIGRID doc. 21520 | **MANUAL** | 200 | 8079 ms | Válido | application/pdf | 14 444 140 B | 1 PDF | Last-Modified 24/11/2025 | Descarga directa. Es un mapa en PDF sin geometrías que se puedan consultar. |
| S6 ICEN (IGP) | **APTA CON FALLBACK** | 200 (HTTP) | 43 ms | Sin TLS | text/plain | 15 870 B | 921 meses | 2026-09 (ICEN = 4,50) | HTTP responde; HTTPS da `ConnectTimeout` tras 4 intentos. Fallback: S7 y carga manual. |
| S7 NOAA CPC | **APTA** | 200 | 1014 ms | Válido | text/plain | 14 768 B (RONI) | 922 (RONI) + 924 (Rnino34) | RONI SON-2026 = 2,15; Rnino34 2026-11 = 2,09 | Formatos `SEAS YR ANOM` y `YR MTH ANOM` detectados y leídos. |
| S8 ENFEN | **APTA CON FALLBACK** | 200 | 791 ms | Válido | application/pdf | 612 444 B | 1 comunicado | 30/11/2026 | Comunicado Oficial N° 21-2026: "Alerta de El Niño Costero". Depende de leer el HTML y el PDF de SENAMHI. |
| S11 Límites y ubigeo | **APTA** | 200 | 258 ms | Válido | application/json | 282 896 B (petición principal) | 25 departamentos, 1891 distritos | — | Shapefiles del IGN descargados y abiertos (WGS 84). Ubigeo del INEI verificado. |
| S12 WeatherAPI | **APTA** | 200 | 363 ms | Válido | application/json | 57 849 B | 4 puntos × 3 días | 11/12/2026 08:15 (Lima) | Lluvia en mm y probabilidad, día por día y hora por hora, en Tumbes, Piura, Lima y Cusco. |
| S13 Avisos SENAMHI | **APTA CON FALLBACK** | 200 | 411 ms | Válido | text/html | 184 555 B | 981 avisos | 10/12/2026 | Lista en una variable JavaScript de la página y zonas en un WFS público (EPSG:4326). |
| S14 OpenWeatherMap | **APTA** | 200 | 500 ms | Válido | application/json | 17 035 B | 160 pasos de 3 h | 11/12/2026 15:00 UTC | Pronóstico de 5 días en los mismos 4 puntos. Respaldo de S12. |
| S15 Dengue (CDC MINSA) | **APTA CON FALLBACK** | 200 | 71 330 ms | Válido | text/html | 19 758 377 B | 1464 filas en 4 tablas | 10/12/2026 08:00 | Sala situacional diaria con 4 Excel incrustados en el HTML; el histórico 2000-2025 está en datos abiertos. |
| S16 DHN FEN-SAT | **MANUAL** | 200 | 120 ms | Válido | application/json | 41 048 B | 476 valores diarios | 01/10/2026 | Responde, pero el último dato tiene 71 días: el archivo dejó de actualizarse. |

En S6, "Sin TLS" quiere decir que solo funcionó la URL `http://`. Las latencias son de la petición principal de cada fuente. La de S15 es alta porque la página pesa 19,8 MB.

## Decisiones

### S2 (IGP CENSIS): APTA CON FALLBACK

- El validador descargó el HTML de la SPA (Nuxt). Ahí leyó la configuración pública `PATH_BACKEND: "/api"` y revisó 48 bundles JS. En ellos encontró cinco rutas de API:
  - `/ultimo-sismo`: 200, JSON con el último sismo.
  - `/ultimo-sismo/inicio`: 200, JSON con el conteo por mes del año.
  - `/ultimo-sismo/ajaxb/{año}`: 200, JSON con los 858 sismos reportados en 2026.
  - `/ultimo-sismo/sismo/{id}`: 404 con el `id` 2690 del último sismo. No se averiguó qué identificador espera.
  - `/ultimo-sismo/descargar-datos`: no se probó. Pide parámetros (`tipoCatalogo` y otros) cuyos valores válidos no se pudieron determinar. Según el bundle, devuelve un XLSX.
- Todas las URL anteriores tienen como base `https://ultimosismo.igp.gob.pe/api`.
- Se clasifica APTA porque `https://ultimosismo.igp.gob.pe/api/ultimo-sismo/ajaxb/2026` devolvió JSON con sismos en esta ejecución, y lleva "CON FALLBACK" porque es una API interna sin documentar que puede cambiar sin aviso. El fallback es S1 (USGS).
- **Zona horaria:** en `/ultimo-sismo`, `fecha_hora` es la hora local de Lima aunque lleve el sufijo `Z`. Para el sismo 2026-0858, `fecha_hora` = 18:49:55Z, mientras que en `ajaxb` `fecha_utc` + `hora_utc` = 23:49:55Z. La diferencia es −5 h. Para el ETL, usar `fecha_utc` + `hora_utc` de `ajaxb`.
- La configuración pública también trae una URL de AWS AppSync con una clave de API. **No se usó**, porque la Fase 0 prohíbe credenciales.
- **Si la API deja de responder, hay que buscar las rutas a mano en la pestaña Network del navegador:**
  1. Abrir `https://ultimosismo.igp.gob.pe/ultimo-sismo/sismos-reportados` en Chrome o Edge.
  2. Abrir F12, ir a Network, marcar el filtro Fetch/XHR y recargar con Ctrl+F5.
  3. Ubicar las peticiones a `/api/...`. Hoy son `ajaxb/<año>`, `inicio` y `ultimo-sismo`.
  4. En cada una, revisar Headers (URL y método), Response (JSON) y Preview.
  5. Copiar la URL, probarla con el validador y actualizar `conectores/s2_igp_censis.py` si cambió.

### S4b (FONDES): APTA CON FALLBACK

- El enlace al ZIP está en el HTML estático de `https://sigrid.cenepred.gob.pe/sigridv3/documento/biblioteca`. Hoy es `.../sigridv3/storage/fondes/FONDES_relacion_distritos_nov26.zip`. El nombre cambia en cada actualización, así que el conector lo busca con una expresión regular y no lo deja fijo.
- El ZIP trae un solo PDF de 32 páginas, "Actualizado al 05 de noviembre del 2026". Sus columnas son N°, departamento, provincia, distrito, ubigeo, nivel de peligro y/o riesgo SIGRID y documento sustento.
- Resultado: 1893 filas, 25 departamentos y numeración continua. Niveles: Alto 839, Muy Bajo 504, Muy Alto 295, Bajo 134 y Medio 121. Documento sustento: CENEPRED 1722, ANA 139, estudio 31 y otro 1.
- En 5 filas el final del nombre del distrito se mezcló letra por letra con el ubigeo (por ejemplo, "GAR0A5Y0116"). La regla de reparación toma los dígitos cuando son exactamente 6 y devuelve las letras al nombre. Así se recuperaron los ubigeos 050116, 120807, 140204, 190108 y 230110.
- El nombre reparado puede quedar sin espacio ("ALBARRACINLANCHIPA"). Por eso el ETL toma el nombre del distrito de la tabla de ubigeo del INEI y del PDF solo el ubigeo y el nivel.
- La columna mezcla peligro y riesgo en un solo valor. El tablero debe decirlo así y no presentarlo como riesgo puro.
- Lleva "CON FALLBACK" porque depende de leer un PDF. Si cambia el formato (menos de 1800 ubigeos, otro número de departamentos, filas sin ubigeo, niveles desconocidos o sin fecha), el validador devuelve MANUAL.

### S6 (ICEN): APTA CON FALLBACK

- `http://met.igp.gob.pe/datos/ICEN.txt` devolvió 200 (UTF-8, comentarios con `%` y columnas `yy mm ICEN`), con 921 registros de 1950-01 a 2026-09. El último valor es **2026-09 = 4,50**.
- `https://met.igp.gob.pe/datos/ICEN.txt` falló cuatro veces con `ConnectTimeout` (WinError 10060). El host no acepta conexiones en el puerto 443.
- Decisión: leer el ICEN por HTTP y validar el formato en cada carga. Si falla, usar S7 (RONI y Rnino34) como indicador del Pacífico central y cargar a mano el ICEN que cite el comunicado ENFEN. El ICEN va unos 3 meses atrasado (último mes 2026-09 al 11/12/2026). Es un promedio móvil, así que ese atraso es normal y no es un error.

### S8 (ENFEN): APTA CON FALLBACK

- La página `https://www.senamhi.gob.pe/?p=fenomeno-el-nino` lista los comunicados bajo el título "ENFEN - Comunicado Oficial". Los enlaces son relativos (`../../load/file/02204SENA-NNN.pdf`).
- El más reciente es `https://www.senamhi.gob.pe/load/file/02204SENA-227.pdf` (3 páginas, 612 444 B).
- Con pdfplumber se obtuvo:
  - Número: "COMUNICADO OFICIAL ENFEN N°21-2026".
  - Fecha: "30 noviembre 2026".
  - Estado: "Alerta de El Niño costero". La frase literal es `Alerta de El Niño Costero1`; el "1" final es la llamada de una nota al pie.
- Decisión: automatizar con revisión. Si ningún patrón coincide (por ejemplo, porque cambió la redacción), el validador devuelve MANUAL y el estado se carga a mano.
- **Respaldo con el sitio oficial de ENFEN.** El sitio `https://enfen.imarpe.gob.pe` publica sus comunicados en la API pública de WordPress (`/wp-json/wp/v2/posts`). Con curl respondió 200 y el último comunicado fue el N° 20-2026 del 13/11/2026; el N° 21 solo estaba como descarga. Desde Python, en cambio, Cloudflare responde 403 con su página de desafío ("Just a moment..."). El conector reconoce ese bloqueo y lo anota en el informe, sin intentar saltarlo. Por eso el respaldo existe en el código, pero hoy no está disponible desde el ETL.

### S12 y S14 (clima): APTA

- **S12 WeatherAPI** (plan gratis de 100 000 llamadas al mes) da 3 días de pronóstico, con lluvia en mm, probabilidad de lluvia y datos por hora. También da el día anterior. Ejemplo en Piura: 16,19 mm con 86 % de probabilidad el 11/12/2026, y 41,18 mm el 10/12/2026. La validación usó 5 llamadas.
- **S14 OpenWeatherMap** da 5 días cada 3 horas. En Piura: 40 pasos, 15 con lluvia y 8,11 mm en total. One Call 3.0 respondió 401, porque es una suscripción aparte que no se usa.
- Ninguna de las dos trae alertas para Perú. Las alertas oficiales salen de S13 (SENAMHI).
- Condiciones de uso comprobadas en sus términos: WeatherAPI exige atribución visible en el plan gratis y limita la caché (condiciones actuales hasta 60 minutos, pronóstico hasta 24 horas). OpenWeatherMap usa la licencia ODbL y exige atribución con enlace.
- Las claves se leen del entorno o del registro de Windows (`WEATHERAPI_KEY`, `OPENWEATHER_KEY`). Solo las usa el ETL. En los registros y en el informe aparecen como `***`. Se buscaron en 11 445 archivos del proyecto y de la carpeta temporal y no apareció ninguna.

### S13 (avisos SENAMHI): APTA CON FALLBACK

- `https://www.senamhi.gob.pe/?p=aviso-meteorologico` trae la lista completa en la variable JavaScript `AVMET_FILAS` y los niveles en `AVMET_NIVELES` (1 "NIVEL 1", 2 amarillo, 3 naranja y 4 rojo).
- Resultado: 981 avisos, del 02/01/2025 al 10/12/2026, con 4 vigentes.
- Las zonas de cada aviso salen de un WFS público de IDESEP (`g_aviso:view_aviso`, con `viewparams=qry:<nro>_<mapa>_<año>`). El aviso 512-2026 trajo 2 zonas MultiPolygon en EPSG:4326.
- El WFS no envía cabeceras CORS, así que los datos los trae el ETL y no el navegador. La página marca el producto como "experimental". Si cambia el formato de la lista, el validador devuelve MANUAL. Si falla el WFS, el tablero muestra los avisos sin polígono.

### S15 (dengue, CDC MINSA): APTA CON FALLBACK

- La sala situacional diaria (`https://app7.dge.gob.pe/maps2/sala_diaria_dengue.html`) no tiene API. Es un tablero de R con los datos dentro del HTML. Sus botones de descarga llevan 4 Excel en base64, que el conector extrae y lee sin dependencias externas:
  - `indicadores_dengue_diario.xlsx`: por departamento, con confirmados, probables, incidencia, fallecidos y letalidad.
  - `indicadores_dengue_diario_distrito.xlsx`: 599 distritos con casos, incidencia y fallecidos.
  - `casos_dengue_forma_clinica.xlsx`: casos con y sin signos de alarma y graves, por distrito.
  - `defunciones_dengue.xlsx`: una fila por fallecido, con edad, sexo, distrito, tipo de diagnóstico y fecha (número de serie de Excel).
- La fecha de corte solo está en el texto: "Acumulado al 10-12-2026 Hora de corte: 08:00".
- Totales al 10/12/2026: 154 415 casos (104 291 confirmados y 50 124 probables) y 236 fallecidos. La suma por departamento coincide con la fila TOTAL que publica la sala. Si no coincidiera, el validador devolvería MANUAL.
- Ninguna tabla trae ubigeo. El ETL debe cruzar por departamento, provincia y distrito con la tabla del INEI.
- El histórico está en datos abiertos: `datos_abiertos_vigilancia_dengue_2000_2025_0.csv` (117 866 478 B, una fila por caso, con ubigeo y semana), con licencia ODC-BY. Llega hasta 2025, así que sirve para comparar años y no para el dato actual.
- Lleva "CON FALLBACK" porque depende de raspar el HTML. Si faltan archivos, columnas o la fecha de corte, el validador devuelve MANUAL.

### S16 (DHN FEN-SAT): MANUAL

- El tablero `https://www.naylamp.dhn.mil.pe/monitoreo/monitoreonino.php` carga dos JSON propios: `data/kpis_oceano.json`, con la temperatura del mar y su anomalía diarias en Niño 1+2 y Niño 3.4 (calculadas con Copernicus Marine OSTIA), y `data/enfen_comunicados.json`.
- Los dos responden, pero su Last-Modified es del 02/10/2026 y el último dato diario es del 01/10/2026. Su copia de comunicados llega solo al N° 17-2026.
- Decisión: el validador exige que el dato diario tenga 7 días como máximo. Por eso S16 queda en MANUAL y el tablero usa el ICEN (S6) para el Niño costero. Para tener la temperatura del mar al día habría que leer OSTIA directamente, lo que requiere una cuenta gratuita de Copernicus Marine. Queda como opción.

### Fuentes revisadas y no incorporadas

- **Google Weather API:** su tabla de cobertura no tiene alertas para Perú, prohíbe guardar o redistribuir los datos y exige facturación.
- **Observatorio fen.onacional.app:** reúne datos de SENAMHI, ANA, INGEMMET, PVN, SUTRAN, DICAPI y CDC MINSA. Su API responde sin autenticación, pero es de un tercero, no es oficial y no publica términos de uso. Se usó como referencia para ubicar las fuentes primarias, sin consumir su API.
- **Tablero "Vigía ENOS" (artículo en dev.to):** usa el ICEN del IGP y el RONI de NOAA, que ya cubren S6 y S7.

## Hallazgos de S4 (SIGRID)

- `GET /arcgis/rest/services?f=json` lista 11 carpetas: BID, FEN, FONDES, INDECI, MEF, MIDIS, MINJUS, sectores, sigrid, Utilities y VIVIENDA. Para el acceso anónimo todas están vacías, salvo `Utilities/RasterUtilities (GPServer)`. Fuera de las carpetas solo aparece `SampleWorldCities (MapServer)`, la capa de ejemplo de Esri.
- `GET /arcgis/rest/info?f=json` indica `isTokenBasedSecurity: true`, con tokens de 60 minutos.
- El visor público (`/sigridv3/js/config/viewer.js`) carga siete servicios: `sigrid/Cartografia_Peligros`, `sigrid/Cartografia_Riesgos`, `sigrid/Elementos_Expuestos`, `sigrid/Informacion_CENEPRED`, `sigrid/Informacion_Complementaria`, `sigrid/prevaed` y `sigrid/sigrid_collect`. Pedidos sin token, los siete devolvieron `{"error":{"code":499,"message":"Token Required"}}`. Otros cinco servicios que cita el visor devolvieron `500 Service ... not found`.
- El inventario completo está en `fase0/salidas/sigrid_inventario_capas.{json,csv}`. Tiene 16 filas: 3 capas anónimas (SampleWorldCities, con Query y geoJSON, WKID 4326 y `maxRecordCount` 1000), 7 servicios protegidos, 5 no encontrados y 1 GPServer. La consulta mínima y el `returnCountOnly` solo se pudieron hacer en las capas de SampleWorldCities.
- **Departamentos y gobiernos regionales con capas de riesgo o peligro: no se pueden determinar.** Ninguna capa de riesgo es accesible sin token y los nombres de los servicios protegidos no mencionan departamentos. No hay base para decir qué departamentos tienen capas y cuáles no.
- El visor obtiene un token temporal propio del servidor, que la página del mapa inyecta en el HTML. **No se usó ni se guardó.** Usarlo sería emplear una credencial, algo que esta fase prohíbe. Además, sería un acceso que CENEPRED no ofrece como API pública.
- Con el inicio de sesión de SIGRID se probó dos veces una cuenta propia y ambas veces respondió 401 ("Invalid credentials"). No se volvió a intentar, para no bloquear la cuenta.
- La decisión fue usar S4b, el documento estático FONDES de la misma biblioteca, en lugar de las capas REST.

## Otros hallazgos relevantes para el ETL

- **S1:** la caja de búsqueda (lat −18,5 a 0, lon −82 a −68) incluye partes de Ecuador, Colombia, Brasil, Bolivia y Chile. Por ejemplo, el evento más reciente fue "110 km E of Gualaquiza, Ecuador". En el ETL hay que filtrar con el polígono de S11. Además, USGS devuelve 13 campos que no estaban en el modelo esperado (`tz`, `felt`, `cdi`, `mmi`, `alert`, `sig`, `sources`, `types`, `nst`, `dmin`, `rms`, `gap` y `title`); los esperados llegaron todos. La magnitud va de 4,1 a 6,7 (tipos `mb` y `mww`).
- **S3:** el título real del dataset dice "desde 1960", y el recurso CSV cubre **1960-2025**, no 1960-2021.
  - Separador `;`, codificación UTF-8 y columnas `ID;FECHA_UTC;HORA_UTC;LATITUD;LONGITUD;PROFUNDIDAD;MAGNITUD;FECHA_CORTE`.
  - `HORA_UTC` tiene entre 1 y 6 dígitos: hay que rellenarla con ceros a la izquierda (por ejemplo, `93024` se convierte en `093024`).
  - `FECHA_CORTE` tiene cuatro valores, y uno de ellos (`20223006`) no es una fecha AAAAMMDD válida.
  - Un recurso del dataset ("Dataset Catálogo Sísmico desde 1960 al 2025 (actualizado)") tiene la URL vacía.
  - El servidor responde con `Content-Type: application/octet-stream`.
- **S5:**
  - Archivo final: `21520_mapa-de-microzonificacion-sismica-de-la-ciudad-de-lima-actualizado-al-ano-2025.pdf`, después de una redirección a `/sigridv3/storage/biblioteca/`.
  - No envía cabecera `Content-Disposition`.
  - Es un PDF de 1 página de 1684 × 2384 pt con 120 imágenes incrustadas.
- **S11:**
  - El dataset `limites-departamentales` es del grupo "Instituto Geográfico Nacional - IGN". Tiene dos shapefiles:
    - `DEPARTAMENTOS_LIMITES.zip`: 25 registros.
    - `DISTRITOS_LIMITES.zip`: 1891 registros, con `UBIGEO`, `CODPROV` y `PROVINCIA`.
  - Ambos están en GCS WGS 1984.
  - No hay un recurso de límites provinciales. Se podrían obtener disolviendo los distritos por `CODDEP` + `CODPROV`, pero eso es una propuesta que no se ha comprobado.
  - El ubigeo del INEI está en `https://www.inei.gob.pe/media/DATOS_ABIERTOS/UBIGEOS/UBIGEOS_2022_1891_distritos.zip`: un CSV Latin-1 con separador `;`, 1891 filas con código y 16 notas al pie sin código.
- **S4b:** tiene 1893 filas y el INEI 1891 distritos. La diferencia hay que revisarla en el ETL al cruzar por ubigeo.
- **S15:** en la tabla por departamento algunos nombres llevan asteriscos de nota (por ejemplo, "TACNA****"). Hay que quitarlos antes de cruzar.

## Lo que no se pudo comprobar

- **S4:** ninguna capa de riesgo de SIGRID, ni sus campos, conteos, formatos o cobertura por departamento, porque piden token.
- **S2:** el endpoint `descargar-datos` (no se conocen los valores de `tipoCatalogo`) y el detalle `/ultimo-sismo/sismo/{id}` (404 con el id probado).
- **S6:** ICEN por HTTPS, porque el puerto 443 no respondió.
- **S5:** si el PDF contiene capas vectoriales aprovechables. Solo se contaron páginas, imágenes y texto.
- **S8:** el respaldo de ENFEN desde el ETL, por el bloqueo de Cloudflare.
- **S15:** si el nombre de la sala o de los Excel cambia con el tiempo. Tampoco se descargó el CSV histórico completo: solo se comprobó con HEAD y con la API de datos abiertos.
- **S16:** la lectura directa de OSTIA, porque requiere una cuenta de Copernicus Marine.
- **Términos de uso para un tablero público:** falta revisar los de SIGRID (CENEPRED) y SENAMHI antes de publicar sus datos.
- La configuración alternativa del visor SIGRID (`?config=fen`, mencionada en `_ConfigMixin.js`) no se exploró.

## Cómo repetir la validación

    cd peru-riesgo-3d
    .\.venv\Scripts\python fase0\validate_sources.py --guardar-fixtures   # informe y fixtures
    .\.venv\Scripts\python -m pytest fase0\tests -q                       # pruebas de los conectores (48)

Para una sola fuente: `--solo S15` (también acepta varias separadas por coma, sin distinguir mayúsculas).

Reglas de cortesía aplicadas: User-Agent `peru-riesgo-3d-validador/0.1`, timeout de 30 s, hasta 3 reintentos con backoff de 1, 2 y 4 s, como máximo 3 fuentes en paralelo y una pausa de 0,6 s entre peticiones a SIGRID.
