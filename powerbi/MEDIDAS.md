# Medidas del tablero Perú riesgo 3D

Este documento explica, en palabras simples, cada medida del modelo `PeruRiesgo3D`. Todas viven en la tabla `Medidas` y están ordenadas en carpetas numeradas, igual que aquí.

Antes de leerlas conviene saber tres cosas:

- La API entrega las fechas en hora UTC (la hora de Greenwich). Lima está 5 horas atrás y no cambia de horario en el año, así que la hora de Lima es la hora UTC menos 5 horas.
- Los datos del modelo son una foto: se toman cada vez que se actualiza el modelo (en Power BI Pro, hasta 8 veces al día). La tabla oculta `Actualización del modelo` guarda la hora UTC de esa foto. Las ventanas de sismos (24 horas, 7 y 30 días) y la frescura de las fuentes se miden contra esa hora, no contra la hora actual, para que un dato no parezca atrasado solo porque pasaron horas desde la última actualización.
- `UTCNOW()` devuelve la hora actual en UTC en el momento en que se dibuja el visual. Solo la usan los avisos de SENAMHI: un aviso que ya venció está vencido aunque el modelo no se haya actualizado.
- Una medida que devuelve un valor vacío (BLANK) hace que la fila desaparezca de una tabla. Algunas medidas usan ese efecto a propósito para mostrar solo ciertas filas.

## 01 Sismos

### Sismos en zona Perú

Qué calcula: cuántos sismos hay dentro de la zona Perú (el territorio y las 200 millas de mar aproximadas), con los filtros que tenga la página.

Paso a paso:

1. Cuenta las filas de la tabla `Sismos`.
2. Se queda solo con las que tienen `Zona Perú` igual a 1.
3. `KEEPFILTERS` respeta los demás filtros de la página (fechas, magnitud, departamento).

```dax
CALCULATE(COUNTROWS(Sismos), KEEPFILTERS(Sismos[Zona Perú] = 1))
```

### Sismos en las últimas 24 horas

Qué calcula: cuántos sismos de la zona Perú ocurrieron en las 24 horas anteriores a la última actualización del modelo. No cambia con los filtros de la página.

Paso a paso:

1. Toma la hora UTC de la última actualización del modelo.
2. Calcula el momento de inicio: esa hora menos un día.
3. Quita todos los filtros del reporte con `REMOVEFILTERS()`.
4. Cuenta los sismos de la zona Perú cuya fecha UTC es igual o posterior a ese inicio.
5. Suma 0 para que la tarjeta muestre 0 en vez de quedar vacía cuando no hubo sismos. Si el modelo nunca se actualizó, queda vacía.

```dax
VAR referencia = MAX('Actualización del modelo'[Fecha y hora UTC])
VAR desde = referencia - 1
RETURN
    IF(
        NOT ISBLANK(referencia),
        CALCULATE(COUNTROWS(Sismos), REMOVEFILTERS(), Sismos[Zona Perú] = 1, Sismos[Fecha y hora UTC] >= desde) + 0
    )
```

### Sismos en los últimos 7 días

Qué calcula: lo mismo que la medida anterior, pero para los 7 días anteriores a la última actualización del modelo.

Paso a paso:

1. Calcula el inicio: la hora de la última actualización del modelo menos 7 días.
2. Quita todos los filtros y cuenta los sismos de la zona Perú desde ese inicio.
3. Suma 0 para mostrar 0 cuando no hubo sismos.

```dax
VAR referencia = MAX('Actualización del modelo'[Fecha y hora UTC])
VAR desde = referencia - 7
RETURN
    IF(
        NOT ISBLANK(referencia),
        CALCULATE(COUNTROWS(Sismos), REMOVEFILTERS(), Sismos[Zona Perú] = 1, Sismos[Fecha y hora UTC] >= desde) + 0
    )
```

### Sismos en los últimos 30 días

Qué calcula: lo mismo, para los 30 días anteriores a la última actualización del modelo.

Paso a paso:

1. Calcula el inicio: la hora de la última actualización del modelo menos 30 días.
2. Quita todos los filtros y cuenta los sismos de la zona Perú desde ese inicio.
3. Suma 0 para mostrar 0 cuando no hubo sismos.

```dax
VAR referencia = MAX('Actualización del modelo'[Fecha y hora UTC])
VAR desde = referencia - 30
RETURN
    IF(
        NOT ISBLANK(referencia),
        CALCULATE(COUNTROWS(Sismos), REMOVEFILTERS(), Sismos[Zona Perú] = 1, Sismos[Fecha y hora UTC] >= desde) + 0
    )
```

### Magnitud máxima

Qué calcula: la mayor magnitud entre los sismos de la zona Perú del periodo filtrado. Se muestra en la tarjeta "Magnitud máxima" de la página Sismos y cambia con sus filtros de fecha, magnitud y departamento.

Paso a paso:

1. Se queda con los sismos de la zona Perú, sin quitar los filtros de la página.
2. Devuelve la magnitud más alta de esos sismos.

```dax
CALCULATE(MAX(Sismos[Magnitud]), KEEPFILTERS(Sismos[Zona Perú] = 1))
```

### % de sismos por nivel de alerta

Qué calcula: qué parte de los sismos de la zona Perú cae en cada nivel de alerta (verde, amarillo o rojo). Los niveles son referenciales y no son oficiales del IGP.

Paso a paso:

1. Arriba de la división pone los sismos del nivel de alerta de la fila.
2. Abajo pone los sismos de todos los niveles, porque quita solo el filtro de la tabla `Nivel de alerta`.
3. `DIVIDE` hace la división y devuelve vacío si el total es 0.

```dax
DIVIDE(
    [Sismos en zona Perú],
    CALCULATE([Sismos en zona Perú], REMOVEFILTERS('Nivel de alerta'))
)
```

### Último sismo: magnitud

Qué calcula: la magnitud del sismo más reciente de la zona Perú. No cambia con los filtros.

Paso a paso:

1. Quita todos los filtros y toma los sismos de la zona Perú que tienen fecha.
2. `TOPN(1, ...)` ordena por fecha UTC de mayor a menor y se queda con el primero. Si dos sismos tienen la misma fecha, desempata por el ID más alto.
3. Devuelve la magnitud de ese sismo.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE(Sismos, REMOVEFILTERS(), Sismos[Zona Perú] = 1, NOT ISBLANK(Sismos[Fecha y hora UTC])),
        Sismos[Fecha y hora UTC], DESC,
        Sismos[ID sismo], DESC
    )
RETURN
    MAXX(ultimo, Sismos[Magnitud])
```

### Último sismo: lugar

Qué calcula: dónde ocurrió el sismo más reciente de la zona Perú. Muestra distrito, provincia y departamento, o "En el mar frente a ..." si el epicentro está en el mar.

Paso a paso:

1. Busca el sismo más reciente igual que la medida anterior.
2. Devuelve el texto de su columna `Lugar`.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE(Sismos, REMOVEFILTERS(), Sismos[Zona Perú] = 1, NOT ISBLANK(Sismos[Fecha y hora UTC])),
        Sismos[Fecha y hora UTC], DESC,
        Sismos[ID sismo], DESC
    )
RETURN
    CONCATENATEX(ultimo, Sismos[Lugar])
```

### Último sismo: fecha y hora de Lima

Qué calcula: la fecha y la hora de Lima del sismo más reciente de la zona Perú, por ejemplo "10/12/2026 18:49 (hora de Lima)".

Paso a paso:

1. Busca el sismo más reciente igual que las dos medidas anteriores.
2. Toma su fecha y hora de Lima, que ya viene calculada en el modelo.
3. La escribe como día, mes, año, hora y minutos, y agrega "(hora de Lima)".
4. Si no hay sismo, queda vacía.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE(Sismos, REMOVEFILTERS(), Sismos[Zona Perú] = 1, NOT ISBLANK(Sismos[Fecha y hora UTC])),
        Sismos[Fecha y hora UTC], DESC,
        Sismos[ID sismo], DESC
    )
VAR momento = MAXX(ultimo, Sismos[Fecha y hora de Lima])
RETURN
    IF(NOT ISBLANK(momento), FORMAT(momento, "dd/mm/yyyy hh:nn") & " (hora de Lima)")
```

### Magnitud en zona Perú

Qué calcula: la magnitud de cada sismo en una tabla, pero solo si está en la zona Perú.

Paso a paso:

1. En cada fila de la tabla hay un solo sismo, así que `MAX` devuelve su magnitud.
2. Si el sismo está fuera de la zona Perú, el resultado queda vacío y la fila no se muestra.

```dax
CALCULATE(MAX(Sismos[Magnitud]), KEEPFILTERS(Sismos[Zona Perú] = 1))
```

### Magnitud de los 10 más recientes

Qué calcula: la magnitud del sismo solo si está entre los 10 más recientes de la zona Perú. La usa la tabla de la página Resumen para mostrar solo esos 10.

Paso a paso:

1. La columna `Entre los 10 más recientes` se calcula al cargar los datos y marca los 10 sismos más recientes de la zona Perú.
2. La medida devuelve la magnitud solo en esos sismos.
3. En los demás queda vacía y la fila no se muestra.

```dax
CALCULATE(MAX(Sismos[Magnitud]), KEEPFILTERS(Sismos[Entre los 10 más recientes] = TRUE()))
```

## 02 El Niño

### ICEN actual

Qué calcula: el valor más reciente del ICEN, el Índice Costero El Niño que publica el IGP.

Paso a paso:

1. Arma una tabla con las filas del índice ICEN que tienen valor y fecha, sin filtros del reporte.
2. Busca la fecha más reciente de esa tabla.
3. Devuelve el valor del ICEN de esa fecha.

```dax
VAR icen =
    CALCULATETABLE(
        'Índices ENSO',
        REMOVEFILTERS(),
        'Índices ENSO'[Índice] = "ICEN",
        NOT ISBLANK('Índices ENSO'[Valor]),
        NOT ISBLANK('Índices ENSO'[Fecha])
    )
VAR ultimaFecha = MAXX(icen, 'Índices ENSO'[Fecha])
RETURN
    MAXX(FILTER(icen, 'Índices ENSO'[Fecha] = ultimaFecha), 'Índices ENSO'[Valor])
```

### ICEN anterior

Qué calcula: el valor del ICEN del mes anterior al más reciente.

Paso a paso:

1. Arma la misma tabla del ICEN y busca la fecha más reciente.
2. Busca la fecha más alta que sea menor que la más reciente; esa es la del mes anterior.
3. Devuelve el valor del ICEN de esa fecha.

```dax
VAR icen =
    CALCULATETABLE(
        'Índices ENSO',
        REMOVEFILTERS(),
        'Índices ENSO'[Índice] = "ICEN",
        NOT ISBLANK('Índices ENSO'[Valor]),
        NOT ISBLANK('Índices ENSO'[Fecha])
    )
VAR ultimaFecha = MAXX(icen, 'Índices ENSO'[Fecha])
VAR fechaAnterior = MAXX(FILTER(icen, 'Índices ENSO'[Fecha] < ultimaFecha), 'Índices ENSO'[Fecha])
RETURN
    MAXX(FILTER(icen, 'Índices ENSO'[Fecha] = fechaAnterior), 'Índices ENSO'[Valor])
```

### Variación del ICEN

Qué calcula: cuánto cambió el ICEN frente al mes anterior. Si es positiva, el índice subió; si es negativa, bajó.

Paso a paso:

1. Toma el ICEN actual y el ICEN anterior.
2. Si los dos tienen valor, resta el anterior al actual.
3. Si falta alguno, queda vacía.

```dax
VAR actual = [ICEN actual]
VAR anterior = [ICEN anterior]
RETURN
    IF(NOT ISBLANK(actual) && NOT ISBLANK(anterior), actual - anterior)
```

### Mes del ICEN actual

Qué calcula: el mes y el año del ICEN más reciente, escritos en español, por ejemplo "octubre 2026".

Paso a paso:

1. Arma la tabla del ICEN y busca la fecha más reciente.
2. La escribe como nombre del mes y año, con la configuración regional de Perú (`es-PE`).

```dax
VAR icen =
    CALCULATETABLE(
        'Índices ENSO',
        REMOVEFILTERS(),
        'Índices ENSO'[Índice] = "ICEN",
        NOT ISBLANK('Índices ENSO'[Valor]),
        NOT ISBLANK('Índices ENSO'[Fecha])
    )
VAR ultimaFecha = MAXX(icen, 'Índices ENSO'[Fecha])
RETURN
    IF(NOT ISBLANK(ultimaFecha), FORMAT(ultimaFecha, "mmmm yyyy", "es-PE"))
```

### ICEN (últimos 10 años)

Qué calcula: el valor mensual del ICEN para el gráfico de líneas, solo en los últimos 10 años.

Paso a paso:

1. Calcula la fecha de hace 10 años (120 meses) desde hoy.
2. En cada mes del gráfico revisa si el primer día del mes es igual o posterior a esa fecha.
3. Si lo es, devuelve el valor del ICEN de ese mes. Si no, queda vacía y el gráfico no dibuja ese tramo.

```dax
VAR inicio = EDATE(TODAY(), -120)
RETURN
    IF(
        MIN(Calendario[Fecha]) >= inicio,
        CALCULATE(AVERAGE('Índices ENSO'[Valor]), KEEPFILTERS('Índices ENSO'[Índice] = "ICEN"))
    )
```

### RONI (últimos 10 años)

Qué calcula: el valor del RONI, el índice que publica el Centro de Predicción del Clima de la NOAA, para el mismo gráfico. Cada valor está en el mes central de su trimestre móvil.

Paso a paso:

1. Calcula la fecha de hace 10 años desde hoy.
2. En cada mes del gráfico, si el mes es igual o posterior a esa fecha, devuelve el valor del RONI de ese mes.
3. Si no, queda vacía.

```dax
VAR inicio = EDATE(TODAY(), -120)
RETURN
    IF(
        MIN(Calendario[Fecha]) >= inicio,
        CALCULATE(AVERAGE('Índices ENSO'[Valor]), KEEPFILTERS('Índices ENSO'[Índice] = "RONI"))
    )
```

### Referencia cero

Qué calcula: una línea horizontal en 0 para leer rápido si los índices están por encima o por debajo de lo normal.

Paso a paso:

1. En cada mes revisa si el ICEN o el RONI tienen valor.
2. Si alguno tiene valor, devuelve 0. Si ninguno tiene, queda vacía, así la línea solo aparece donde hay datos.

```dax
IF(NOT ISBLANK([ICEN (últimos 10 años)]) || NOT ISBLANK([RONI (últimos 10 años)]), 0)
```

### Estado ENFEN vigente

Qué calcula: el estado del sistema de alerta ante El Niño y La Niña costeros según el comunicado oficial más reciente del ENFEN, por ejemplo "Alerta de El Niño costero".

Paso a paso:

1. Quita los filtros y toma todos los comunicados.
2. `TOPN(1, ...)` ordena por año y luego por número, de mayor a menor, y se queda con el primero.
3. Devuelve el estado de ese comunicado.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE('Comunicados ENFEN', REMOVEFILTERS()),
        'Comunicados ENFEN'[Año], DESC,
        'Comunicados ENFEN'[Número], DESC
    )
RETURN
    CONCATENATEX(ultimo, 'Comunicados ENFEN'[Estado])
```

### Comunicado ENFEN vigente

Qué calcula: el nombre del comunicado vigente, por ejemplo "Comunicado oficial ENFEN N.° 17-2026".

Paso a paso:

1. Busca el comunicado de mayor año y número, como la medida anterior.
2. Devuelve su nombre.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE('Comunicados ENFEN', REMOVEFILTERS()),
        'Comunicados ENFEN'[Año], DESC,
        'Comunicados ENFEN'[Número], DESC
    )
RETURN
    CONCATENATEX(ultimo, 'Comunicados ENFEN'[Comunicado])
```

### Fecha del comunicado ENFEN vigente

Qué calcula: la fecha del comunicado vigente, en formato día, mes y año.

Paso a paso:

1. Busca el comunicado de mayor año y número.
2. Toma su fecha y la escribe como dd/mm/aaaa.
3. Si no hay comunicado, queda vacía.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE('Comunicados ENFEN', REMOVEFILTERS()),
        'Comunicados ENFEN'[Año], DESC,
        'Comunicados ENFEN'[Número], DESC
    )
VAR fecha = MAXX(ultimo, 'Comunicados ENFEN'[Fecha])
RETURN
    IF(NOT ISBLANK(fecha), FORMAT(fecha, "dd/mm/yyyy"))
```

### Enlace del comunicado ENFEN vigente

Qué calcula: el enlace web al comunicado vigente. Está marcada como dirección web para que el reporte la muestre como enlace.

Paso a paso:

1. Busca el comunicado de mayor año y número.
2. Devuelve su enlace.

```dax
VAR ultimo =
    TOPN(
        1,
        CALCULATETABLE('Comunicados ENFEN', REMOVEFILTERS()),
        'Comunicados ENFEN'[Año], DESC,
        'Comunicados ENFEN'[Número], DESC
    )
RETURN
    CONCATENATEX(ultimo, 'Comunicados ENFEN'[Enlace])
```

## 03 Riesgo por distrito

### Distritos con nivel de riesgo

Qué calcula: cuántos distritos distintos tienen un nivel de peligro o de riesgo registrado en FONDES, con los filtros de la página.

Paso a paso:

1. Cuenta los ubigeos distintos de la tabla `Riesgo por distrito`.
2. Un distrito puede tener varias filas (una por cada documento de sustento), pero se cuenta una sola vez.

```dax
DISTINCTCOUNT('Riesgo por distrito'[Ubigeo])
```

### Distritos en riesgo Muy Alto

Qué calcula: cuántos distritos distintos tienen nivel Muy Alto en FONDES. FONDES lista distritos con nivel de peligro o de riesgo, y hoy el dato no permite separar uno de otro; por eso la tarjeta se titula "Distritos con peligro o riesgo Muy Alto".

Paso a paso:

1. Usa la medida anterior.
2. Se queda solo con las filas cuyo nivel normalizado es "Muy Alto", sin quitar los demás filtros.
3. Suma 0 para mostrar 0 en vez de vacío.

```dax
CALCULATE([Distritos con nivel de riesgo], KEEPFILTERS('Riesgo por distrito'[Nivel normalizado] = "Muy Alto")) + 0
```

## 04 Lluvias y dengue

### Avisos SENAMHI vigentes

Qué calcula: cuántos avisos meteorológicos de SENAMHI están vigentes ahora. Usa la misma regla que la API del proyecto y además no cuenta los avisos que todavía no empiezan.

Paso a paso:

1. Toma la hora actual UTC.
2. Revisa los avisos uno por uno.
3. Descarta los que tienen fecha de inicio posterior a la hora actual: aún no empiezan.
4. Si el aviso tiene fecha de fin, cuenta si esa fecha es igual o posterior a la hora actual.
5. Si no tiene fecha de fin, cuenta si empezó hace 3 días o menos, como hace la API.
6. Suma 0 para mostrar 0 cuando no hay avisos.

```dax
VAR ahora = UTCNOW()
RETURN
    COUNTROWS(
        FILTER(
            'Avisos SENAMHI',
            VAR inicio = 'Avisos SENAMHI'[Inicio (UTC)]
            VAR fin = 'Avisos SENAMHI'[Fin (UTC)]
            RETURN
                (ISBLANK(inicio) || inicio <= ahora)
                    && (
                        (NOT ISBLANK(fin) && fin >= ahora)
                            || (ISBLANK(fin) && NOT ISBLANK(inicio) && inicio >= ahora - 3)
                    )
        )
    ) + 0
```

### Vigencia restante del aviso

Qué calcula: cuánto tiempo le queda a cada aviso. En la tabla "Avisos de SENAMHI vigentes y próximos" sirve también para ocultar los avisos vencidos.

Paso a paso:

1. Toma la hora de inicio, la hora de fin y la hora actual, todas en UTC.
2. Si el aviso todavía no empieza, muestra "Aún no empieza". Así se ve en la tabla, pero no suma en la tarjeta de avisos vigentes.
3. Si el aviso tiene fin y no ha vencido, calcula las horas que faltan (la diferencia en días por 24):
   - con menos de 1 hora, muestra "Menos de 1 hora";
   - con menos de 48 horas, muestra las horas completas, por ejemplo "8 horas";
   - con 48 horas o más, muestra los días completos, por ejemplo "3 días".
4. Si no tiene fin y empezó hace 3 días o menos, muestra "Sin fecha de fin".
5. En cualquier otro caso el aviso venció: queda vacía y la fila no se muestra.

```dax
VAR inicio = MAX('Avisos SENAMHI'[Inicio (UTC)])
VAR fin = MAX('Avisos SENAMHI'[Fin (UTC)])
VAR ahora = UTCNOW()
VAR horas = (fin - ahora) * 24
RETURN
    SWITCH(
        TRUE(),
        NOT ISBLANK(inicio) && inicio > ahora, "Aún no empieza",
        NOT ISBLANK(fin) && fin >= ahora,
            SWITCH(
                TRUE(),
                horas < 1, "Menos de 1 hora",
                horas < 48, FORMAT(INT(horas), "0") & " horas",
                FORMAT(INT(horas / 24), "0") & " días"
            ),
        ISBLANK(fin) && NOT ISBLANK(inicio) && inicio >= ahora - 3, "Sin fecha de fin"
    )
```

### Casos de dengue del último corte

Qué calcula: el total de casos de dengue (confirmados y probables) en el último corte de la sala diaria del CDC MINSA.

Paso a paso:

1. Busca la fecha de corte más reciente, sin filtros.
2. Quita el filtro del calendario para que el corte no dependa de las fechas elegidas en la página.
3. Suma los casos de ese corte, pero solo en las filas por departamento.

Por qué solo departamentos: la sala trae, para el mismo corte, una fila por departamento y otra por distrito. Si se sumaran las dos, cada caso se contaría dos veces.

```dax
VAR corte = CALCULATE(MAX('Dengue diario'[Fecha de corte]), REMOVEFILTERS())
RETURN
    CALCULATE(
        SUM('Dengue diario'[Total de casos]),
        REMOVEFILTERS(Calendario),
        'Dengue diario'[Fecha de corte] = corte,
        'Dengue diario'[Nivel territorial] = "Departamento"
    )
```

### Fallecidos por dengue del último corte

Qué calcula: los fallecidos por dengue en el último corte.

Paso a paso:

1. Busca la fecha de corte más reciente.
2. Quita el filtro del calendario.
3. Suma los fallecidos de ese corte, solo en las filas por departamento, por la misma razón que la medida anterior.

```dax
VAR corte = CALCULATE(MAX('Dengue diario'[Fecha de corte]), REMOVEFILTERS())
RETURN
    CALCULATE(
        SUM('Dengue diario'[Fallecidos]),
        REMOVEFILTERS(Calendario),
        'Dengue diario'[Fecha de corte] = corte,
        'Dengue diario'[Nivel territorial] = "Departamento"
    )
```

### Fecha del último corte de dengue

Qué calcula: la fecha del último corte de la sala diaria de dengue.

Paso a paso:

1. Busca la fecha de corte más reciente, sin filtros.
2. La escribe como dd/mm/aaaa. Si no hay datos, queda vacía.

```dax
VAR corte = CALCULATE(MAX('Dengue diario'[Fecha de corte]), REMOVEFILTERS())
RETURN
    IF(NOT ISBLANK(corte), FORMAT(corte, "dd/mm/yyyy"))
```

### Casos de dengue (histórico)

Qué calcula: los casos de dengue del histórico semanal, según el año, la semana y el departamento que muestre el visual.

Paso a paso:

1. Suma la columna `Casos` de la tabla `Dengue histórico` con los filtros del visual.

```dax
SUM('Dengue histórico'[Casos])
```

## 05 Salud de fuentes

Estas medidas usan tres columnas que la tabla `Salud de fuentes` calcula al cargar los datos:

- `Frecuencia de lectura`: la frecuencia de la fuente según la tabla `Fuente`. SISMOS no está en esa tabla y toma la de S1 y S2 ("Cada 15 min"); ESQUEMA y dengue_hist tampoco están y se toman como "Una vez".
- `Tipo de carga`: "Carga única" si la frecuencia empieza con "Una vez", "Carga manual" o "No se usa"; si no, "Periódica".
- `Umbral (minutos)`: el tiempo máximo sin un éxito, derivado de la frecuencia. Va vacío en las cargas únicas.

| Frecuencia de lectura | Umbral en minutos | Equivale a | Fuentes de hoy |
|---|---|---|---|
| Cada 15 min | 60 | 1 hora | S1, S2, SISMOS |
| Cada 6 h | 720 | 12 horas | S12, S13, S14 |
| Cada 12 h | 1440 | 1 día | S8 |
| Diaria | 2880 | 2 días | S15, S16 |
| Diaria, con dato mensual o trimestral | 64800 | 45 días | S6, S7 |
| Semanal | 20160 | 14 días | S4b |
| Una vez, carga manual o no se usa | sin umbral | carga única | S3, S4, S5, S11, ESQUEMA, dengue_hist |
| Cualquier otra | 10080 | 7 días | ninguna |

La escena web (`web/src/app/frescura.ts`) usa la misma tabla de frecuencias y los mismos umbrales. La diferencia es la hora de referencia: la web se compara con la hora actual porque lee la API en vivo, y Power BI con la hora de la última actualización del modelo.

### Minutos desde la última sincronización

Qué calcula: cuántos minutos habían pasado desde el último éxito de cada fuente en el momento en que se actualizó el modelo. En la tabla se muestra como "Minutos sin éxito al actualizar".

Paso a paso:

1. Toma la fecha y hora UTC del último éxito de la fuente.
2. Toma la hora UTC de la última actualización del modelo.
3. Resta el éxito a esa hora. El resultado está en días, así que lo multiplica por 1440 (los minutos de un día).
4. Se queda con los minutos completos, nunca menos de 0. Si la fuente nunca tuvo éxito, queda vacía.

Por qué no usa la hora actual: entre una actualización y la siguiente pueden pasar horas. Si se midiera contra la hora actual, las fuentes de 1 hora (S1, S2 y SISMOS) saldrían atrasadas casi todo el día aunque el ETL funcionara bien.

```dax
VAR exito = MAX('Salud de fuentes'[Último éxito (UTC)])
VAR referencia = MAX('Actualización del modelo'[Fecha y hora UTC])
RETURN
    IF(
        NOT ISBLANK(exito) && NOT ISBLANK(referencia),
        MAX(0, INT((referencia - exito) * 1440))
    )
```

### Umbral de frescura (minutos)

Qué calcula: cuántos minutos puede pasar cada fuente sin un éxito antes de contarse como atrasada, según su frecuencia de lectura (ver la tabla de arriba).

Paso a paso:

1. Revisa que la fila tenga una sola fuente.
2. Devuelve el valor de su columna `Umbral (minutos)`. En las cargas únicas queda vacía.

```dax
IF(
    HASONEVALUE('Salud de fuentes'[Código fuente]),
    MAX('Salud de fuentes'[Umbral (minutos)])
)
```

### Estado de frescura

Qué calcula: si cada fuente está "Al día", "Atrasada" o es una "Carga única".

Paso a paso:

1. Toma el código y el tipo de carga de la fuente, los minutos sin éxito al actualizar y su umbral.
2. Toma también la marca `Desactualizada` que deja el ETL.
3. Si la fila no tiene una fuente, queda vacía.
4. Si la fuente es de carga única, muestra "Carga única" y no evalúa su frescura.
5. La fuente está "Atrasada" si nunca tuvo éxito, si pasó más minutos que su umbral o si el ETL la marcó como desactualizada.
6. En cualquier otro caso está "Al día".

```dax
VAR codigo = SELECTEDVALUE('Salud de fuentes'[Código fuente])
VAR tipo = SELECTEDVALUE('Salud de fuentes'[Tipo de carga])
VAR minutos = [Minutos desde la última sincronización]
VAR umbral = [Umbral de frescura (minutos)]
VAR desactualizada = MAX('Salud de fuentes'[Desactualizada])
RETURN
    SWITCH(
        TRUE(),
        ISBLANK(codigo), BLANK(),
        tipo = "Carga única", "Carga única",
        ISBLANK(minutos) || minutos > umbral || desactualizada = 1, "Atrasada",
        "Al día"
    )
```

### Color de frescura

Qué calcula: el color de fondo de la celda del estado: verde si la fuente está al día, rojo si está atrasada y lila si es una carga única. El texto de esa celda va en color oscuro (#170F49), que contrasta al menos 4,7 a 1 con los tres fondos.

Paso a paso:

1. Lee el estado de frescura.
2. Devuelve el código de color que le corresponde.

```dax
SWITCH(
    [Estado de frescura],
    "Al día", "#5FB37A",
    "Atrasada", "#E5534B",
    "Carga única", "#B9B4EA"
)
```

## 06 Avisos

### Última actualización del modelo

Qué calcula: la fecha y la hora de Lima en que se actualizaron por última vez los datos del tablero. Aparece arriba a la derecha en todas las páginas.

Paso a paso:

1. Toma la hora UTC que guarda la tabla `Actualización del modelo` cada vez que se actualizan los datos.
2. Le resta 5 horas (5/24 de día) para pasarla a hora de Lima.
3. La escribe como "Última actualización: dd/mm/aaaa hh:mm (hora de Lima)".
4. Si el modelo nunca se actualizó, muestra "Sin actualizar".

```dax
VAR utc = MAX('Actualización del modelo'[Fecha y hora UTC])
RETURN
    IF(
        ISBLANK(utc),
        "Sin actualizar",
        "Última actualización: " & FORMAT(utc - 5 / 24, "dd/mm/yyyy hh:nn") & " (hora de Lima)"
    )
```
