# Fase 3: tablero de Power BI

**Objetivo:** un reporte público (Publicar en la web) que muestre a la población los sismos, El Niño, el riesgo por distrito, las lluvias y el dengue, con la frescura de cada fuente.

**Arquitectura:** proyecto PBIP en `powerbi/PeruRiesgo3D.pbip` con el modelo en TMDL (`PeruRiesgo3D.SemanticModel/`) y el reporte en PBIR (`PeruRiesgo3D.Report/`). Modo Import. Cada tabla se carga con Power Query desde los CSV de la API de la Fase 2. Licencia Pro: hasta 8 actualizaciones programadas al día, sin gateway (fuente web anónima).

## Restricciones globales

- Power BI Desktop 2.159 (octubre de 2026) en `C:\Program Files\Microsoft Power BI Desktop\bin\PBIDesktop.exe`. Usar el formato PBIR y TMDL; comprobar en learn.microsoft.com o en los esquemas JSON oficiales (`https://developer.microsoft.com/json-schemas/fabric/item/report/definition/...`) cada archivo PBIR antes de escribirlo.
- URL base fija para que la actualización programada funcione en el servicio: `Web.Contents("https://peru-riesgo-3d.warypos.workers.dev", [RelativePath = "api/v1/tablas/<nombre>.csv"])` y `Csv.Document(..., [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv])` con encabezados promovidos y tipos explícitos. Una función M `LeerTabla(nombre)` evita repetir código.
- Sin claves ni datos personales. Repositorio público.
- Textos visibles en español, con tildes. Fechas `dd/mm/yyyy`, horas de Lima, números con separador de miles y coma decimal según la configuración regional `es-PE`.
- No inventar datos. `Nivel de riesgo` es una tabla fija de referencia con los cinco niveles que usa el PDF de FONDES (Muy Alto, Alto, Medio, Bajo, Muy Bajo); no es un dato.
- Tema: `powerbi/tema-oscuro.json`, generado con `kit:tema-powerbi` desde `powerbi/paleta.json` y validado contra el esquema de temas. En celdas con tono claro de estado, texto oscuro `#06131D`.
- Avisos visibles en cada página: "Información referencial. No reemplaza las alertas oficiales del IGP ni de INDECI." y la hora de la última actualización del modelo. En la página de sismos, además: "Colores de alerta por magnitud: referenciales, no oficiales del IGP." y "Zona de 200 millas aproximada.". Cada página cita sus fuentes con enlace.
- Accesibilidad: contraste AA, estados con texto además de color, títulos y texto alternativo en cada visual, orden de tabulación lógico.

## Modelo

Tablas (nombre visible ← CSV de `/api/v1/tablas/`):

| Tabla | CSV | Tipo | Notas |
|---|---|---|---|
| Sismos | `sismos` | hecho | `Fecha` (date de `fecha_lima`) para la relación con Calendario; `fecha_utc` como datetime UTC |
| Ubigeo | `ubigeo` | dimensión | `Código departamento` = primeros 2 dígitos |
| Departamento | derivada en M de Ubigeo | dimensión | código y nombre únicos |
| Calendario | M, 01/01/1960 a 31/12/2030 | dimensión | marcada como tabla de fechas |
| Nivel de alerta | `nivel_alerta` | dimensión | orden verde, amarillo, rojo |
| Nivel de riesgo | tabla fija en M | dimensión | orden 1 a 5 y color |
| Fuente | `fuente` | dimensión | |
| Índices ENSO | `clima_enso` | hecho | `Fecha` = primer día de `anio`/`mes` |
| Comunicados ENFEN | `estado_enfen` | hecho | |
| Avisos SENAMHI | `avisos_senamhi` | hecho | |
| Avisos por distrito | `avisos_ubigeo` | puente | |
| Pronóstico de lluvia | `pronostico_lluvia` | hecho | puede venir vacía |
| Dengue diario | `dengue_diario` | hecho | |
| Dengue histórico | `dengue_hist_departamento` | hecho | por semana y departamento |
| Riesgo por distrito | `escenarios_riesgo` | hecho | `Nivel normalizado` = nivel en forma "Muy Alto" |
| Salud de fuentes | `salud` | hecho | |
| Corridas ETL | `etl_runs` | hecho | |

Relaciones de uno a varios, filtro en una sola dirección: Ubigeo → Sismos, Dengue diario, Riesgo por distrito, Avisos por distrito; Departamento → Ubigeo y Dengue histórico; Calendario → Sismos, Índices ENSO, Dengue diario; Nivel de alerta → Sismos; Nivel de riesgo → Riesgo por distrito; Fuente → Salud de fuentes. Avisos SENAMHI → Avisos por distrito por (anio, nro_aviso) con una columna de clave compuesta. Columnas técnicas ocultas. Descripción en cada tabla y medida.

## Medidas (tabla `Medidas`, cada una con descripción y explicación paso a paso en `powerbi/MEDIDAS.md`)

- Último sismo: magnitud, lugar ("Distrito, Provincia, Departamento" o "En el mar frente a ..."), fecha y hora de Lima. Solo `zona_peru = 1`.
- Sismos en las últimas 24 h, 7 días y 30 días (`UTCNOW()` contra `fecha_utc`, solo `zona_peru = 1`).
- Magnitud máxima del periodo filtrado.
- % de sismos por nivel de alerta.
- ICEN actual, ICEN anterior y variación; mes del ICEN actual.
- Estado ENFEN vigente (el comunicado con mayor año y número) con su fecha y enlace.
- Distritos en riesgo Muy Alto (distintos `ubigeo`).
- Casos de dengue del último corte y fallecidos del último corte.
- Avisos SENAMHI vigentes (fin mayor o igual a `UTCNOW()`).
- Minutos desde la última sincronización por fuente y estado de frescura ("al día" o "atrasada", con los umbrales: S1, S2 y SISMOS 60 min; S13 12 h; S8 24 h; S15 48 h; S6 y S7 45 días; S4b 14 días; otras 7 días; o `desactualizada = 1`).

## Páginas (16:9, 1280 × 720)

1. **Resumen**: tarjetas de último sismo, sismos 24 h, 7 días y 30 días, estado ENFEN, ICEN actual y variación, distritos en riesgo Muy Alto, avisos SENAMHI vigentes y casos de dengue del último corte; tabla de los 10 sismos más recientes.
2. **Sismos**: espacio reservado para el visual 3D de la Fase 5 (un rectángulo con el texto "Aquí va la escena 3D"), línea de sismos por mes, barras por nivel de alerta, tabla de sismos con segmentadores de fecha, magnitud y departamento.
3. **El Niño**: línea del ICEN y del RONI por mes (últimos 10 años) con una línea de referencia en 0, tarjeta del estado ENFEN y tabla de comunicados con enlace.
4. **Riesgo por distrito**: barras de distritos por nivel y por departamento, y tabla de distritos con nivel, documento de sustento y fecha de corte, con segmentadores de departamento y nivel.
5. **Lluvias y dengue**: tabla de avisos SENAMHI vigentes con nivel y enlace, casos de dengue del último corte por departamento y curva histórica semanal por año.
6. **Salud de fuentes**: tabla por fuente con último éxito, minutos desde la sincronización y estado de frescura con formato condicional (texto más color), y tabla de las últimas corridas del ETL.

## Verificación (la hace el coordinador)

Con Power BI Desktop abierto y el MCP de modelado conectado: actualizar, correr con DAX los conteos (sismos totales, en zona Perú, últimos 30 días, ICEN actual, último comunicado ENFEN, distritos Muy Alto) y compararlos con las mismas consultas en D1. Mirar cada página renderizada.

## Lo que hace la persona

Iniciar sesión en Power BI con su cuenta Pro, publicar, configurar la actualización programada (fuente web, autenticación anónima, nivel de privacidad público) y usar "Publicar en la web".
