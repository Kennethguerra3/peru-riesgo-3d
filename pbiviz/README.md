# Visual de Power BI: Sismos del Perú 3D

Visual personalizado (`.pbiviz`) que dibuja en 3D los sismos que recibe del informe, sobre los 25 departamentos del Perú. Reutiliza el núcleo de la escena web (`web/src/nucleo/`) por importación: no hay una copia del código de la escena.

> **Información referencial.** Los colores por magnitud (verde, menor que 4,5; amarillo, de 4,5 a menos de 6; rojo, 6 o más) son referenciales, no oficiales del IGP.

## Qué hace

- Crea el renderer WebGL una sola vez, en el constructor, y lo libera en `destroy()`. `update()` solo cambia los datos y el tamaño. La pérdida del contexto WebGL la maneja el motor del núcleo.
- Dibuja solo las filas que entrega Power BI, es decir, las que pasan los filtros del informe (filtrado cruzado incluido). Si no hay filas, muestra «Sin sismos en el filtro actual».
- Pide como máximo 5000 filas (`dataReductionAlgorithm.top`). Si llega a ese límite, avisa que puede haber más sismos en el filtro.
- La geometría de los departamentos va dentro del paquete: es `api/src/datos/departamentos.json`, la misma que sirve la API (la genera `scripts/generar_departamentos.py`). El visual no declara privilegios (`"privileges": []`) y no hace llamadas de red.
- No trae datos de riesgo, El Niño ni avisos: los departamentos se ven en el color «sin dato» y la zona Niño 1+2 no se dibuja.
- Accesibilidad: el contenedor tiene `role="region"` y nombre accesible, el resumen se anuncia con `aria-live`, la escena acepta el foco y las flechas del teclado, respeta `prefers-reduced-motion` (sin anillos animados ni amortiguación de cámara) y, en alto contraste, los textos toman los colores del tema de Power BI.
- Panel de formato: tarjeta «Leyenda» para mostrarla u ocultarla.

## Campos

| Campo del visual | Columna sugerida de la tabla `Sismos` | Uso |
| --- | --- | --- |
| ID del sismo | `ID sismo` | Distingue un sismo de otro. Sin este campo, filas iguales se agrupan en una. |
| Fecha y hora (UTC) | `Fecha y hora UTC` | Se muestra en hora de Lima; los sismos de las últimas 24 h llevan un anillo animado. |
| Latitud | `Latitud` | Obligatoria. Fuera de −90 a 90, la fila no se dibuja. |
| Longitud | `Longitud` | Obligatoria. Fuera de −180 a 180, la fila no se dibuja. |
| Magnitud | `Magnitud` | Tamaño y color de la esfera. Sin magnitud: esfera mínima y color neutro. |
| Profundidad (km) | `Profundidad (km)` | Línea vertical hasta el hipocentro. |
| Lugar | `Lugar` | Texto del cuadro que aparece al pasar el puntero. |
| Departamento (opcional) | `Ubigeo` | Ubigeo o nombre. Si falta, el departamento se deduce de las coordenadas. |

## Compilar y probar

El núcleo de la escena toma `three` de `web/node_modules`, así que hay que instalar primero las dependencias de `web/`.

```powershell
cd web
npm ci
cd ..\pbiviz
npm ci
npm test               # vitest: conversión de datos y ciclo de vida del visual
npm run typecheck      # tsc sobre el código y las pruebas
npx pbiviz package     # deja el paquete en pbiviz/dist/*.pbiviz
```

`dist/`, `.tmp/` y `node_modules/` no se versionan.

## Autor del paquete

`pbiviz package` exige un correo con formato válido en `pbiviz.json`. Se usa `sin-correo@example.invalid`, un dominio reservado que no recibe correo (RFC 2606): el paquete no publica ningún correo real.
