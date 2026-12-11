# Fase 4: escena 3D web (Three.js)

**Objetivo:** una página pública que muestra en 3D los sismos de los últimos 30 días en el Perú y su mar, los departamentos con su nivel de riesgo y la zona Niño 1+2 coloreada por el ICEN, con los datos de la API de la Fase 2.

**Arquitectura:** proyecto Vite + TypeScript en `web/`. El núcleo de la escena (`web/src/nucleo/`) no depende del DOM de la interfaz ni de `fetch`: recibe datos por `updateData(payload)` y lo reutiliza el visual de Power BI de la Fase 5. La app (`web/src/app/`) pone la interfaz y el servicio de datos. `npm run build` deja la página en `api/public/` (la sirve el Worker de la Fase 2, mismo origen que la API). `npm run build:simulador` genera un solo HTML autocontenido en `web/dist-simulador/peru-riesgo-3d.html` que consulta la API por URL absoluta.

**Stack:** TypeScript estricto, Vite, Three.js (con `OrbitControls` de `three/examples/jsm`), Vitest para las pruebas de los módulos puros, `vite-plugin-singlefile` para el simulador. Sin frameworks de interfaz.

## Restricciones globales

- Repositorio público: ninguna clave, token, correo ni ruta local.
- Textos de la interfaz en español, con tildes. Fechas y horas en hora de Lima (`America/Lima`), formato `11/12/2026 14:35`.
- Avisos fijos visibles en la página: "Información referencial. No reemplaza las alertas oficiales del IGP ni de INDECI."; "Colores de alerta por magnitud: referenciales, no oficiales del IGP."; "Zona de 200 millas aproximada: no es el límite marítimo oficial."; y, si se dibuja la zona Niño 1+2 con un color uniforme, "Color según el ICEN del último mes; no es un mapa de temperatura del mar.". Cada fuente se cita con su nombre y enlace (`sourceHealth` trae el nombre).
- No inventar datos. `web/public/mock/peru_sample.json` es una copia de una respuesta real de `/api/v1/snapshot` con `"mock": true` y un campo `"copiado_utc"`; el coordinador la descarga y la guarda después de desplegar la API. Mientras no exista, la prueba usa un archivo de prueba sintético en `web/test/`, que nunca se publica.
- La URL base de la API sale de `import.meta.env.VITE_API_BASE` (vacía = mismo origen). El simulador se construye con `VITE_API_BASE=https://peru-riesgo-3d.warypos.workers.dev`.
- Contrato de datos: el de `/api/v1/snapshot` y `/api/v1/riesgos.geojson` en `docs/superpowers/plans/2026-12-11-fase2-api.md` (el objeto `Sismo` lleva además `nivel_riesgo`). Los tipos van en `web/src/nucleo/tipos.ts`.

## Núcleo (`web/src/nucleo/`)

- `geo.ts`: `latLonToVector3(lat, lon, alt = 0): Vector3` con proyección equirectangular centrada en (-9.19, -75.015) sobre el plano XZ: `x = (lon + 75.015) * cos(-9.19°) * 111.32 / 10`, `z = -(lat + 9.19) * 110.57 / 10` (1 unidad = 10 km, norte hacia −Z), `y = alt`. `profundidadAY(prof_km) = -prof_km / 10 * 0.5`. `geojsonAFormas(feature): Shape[]` para Polygon y MultiPolygon con huecos.
- `motor.ts`: clase `Motor(contenedor: HTMLElement)`. Un solo `WebGLRenderer({ antialias: true })` en toda su vida, `setPixelRatio(Math.min(devicePixelRatio, 2))`, `PerspectiveCamera`, `OrbitControls` con `enableDamping`, `minDistance` 20, `maxDistance` 600, `maxPolarAngle` 0.47π. `ResizeObserver` sobre el contenedor. `resetCamara()`, `alCuadro(fn)`, `destroy()` que libera todo, corta el bucle y quita el canvas. Fondo y luces sobrios; plano oscuro con grilla de coordenadas cada 5° rotulada en los bordes.
- `capas/departamentos.ts`: `ExtrudeGeometry` por departamento desde `riesgos.geojson`, con `EdgesGeometry` para los bordes. Altura opcional por `nivel_max` (Muy Alto 6, Alto 4, Medio 2, resto 1 unidad; apagada = 1 para todos). Color de cada departamento según `nivel_max` con la escala de `riesgo.ts`.
- `capas/sismos.ts`: un `InstancedMesh` de esferas; escala `0.6 * 1.5^(mag - 4)` acotada entre 0.3 y 6; color por `nivel_alerta` con los colores de `nivelesAlerta`; posición en el epicentro a `y = 0` y una sola `LineSegments` translúcida con una línea por sismo hasta `profundidadAY(prof_km)`. Anillos de onda animados solo para sismos de las últimas 24 h. `setFiltro({ magMin, dep, desde, hasta })` cambia `count` y las matrices sin crear geometrías nuevas.
- `capas/nino.ts`: plano en la región Niño 1+2 (0° a 10° S, 90° a 80° O) con `ShaderMaterial`: color en un gradiente de azul (ICEN ≤ −1,5) a blanco (0) a rojo (≥ 2,5) según el último ICEN, con un movimiento sutil del patrón hacia la costa (uniforme de tiempo). Sin ICEN, la capa se oculta.
- `riesgo.ts` y `colores.ts`: escala de riesgo (Muy Alto, Alto, Medio, Bajo, Muy Bajo, sin dato) y colores. Cada color con contraste de al menos 3:1 sobre el fondo de la escena; la leyenda usa también texto, no solo color.
- `escena.ts`: `crearEscena(contenedor, opciones) => { updateData(payload: Snapshot, geo?: FeatureCollection): void; setCapas({ departamentos, sismos, nino, extrusion }): void; setFiltro(...): void; resetCamara(): void; elegir(x, y): Sismo | null; destroy(): void }`. `updateData` reemplaza mallas y llama a `dispose()` de geometrías, materiales y texturas que deja de usar; nunca crea otro renderer. `elegir` usa `Raycaster` contra el `InstancedMesh` (`instanceId`).
- Movimiento: si `prefers-reduced-motion: reduce`, no hay anillos animados, ni flujo del shader, ni amortiguación de cámara.

## App (`web/src/app/`)

- `datos.ts`: `crearServicioDatos({ base, intervaloMs = 300000, fetch })` con `iniciar(cb)`, `detener()`, `refrescar()`. Usa `AbortController` (tiempo límite 15 s), hasta 3 reintentos con espera 1 s, 2 s y 4 s, y si todo falla carga `mock/peru_sample.json` y marca `mock: true`. Carga `riesgos.geojson` una vez y luego cada hora.
- Interfaz (estilo sala de operaciones, modo oscuro, paneles de vidrio translúcido con desenfoque):
  - Barra superior: último sismo (magnitud, lugar, hora de Lima), estado ENFEN vigente con su fecha, ICEN del último mes y su variación respecto del anterior, distritos en riesgo Muy Alto (suma de `muy_alto`), y "Última sincronización" por fuente; una fuente pasa a ámbar, con texto "atrasada", cuando su `ultimo_exito_utc` supera el umbral (S1, S2 y SISMOS 60 min; S13 12 h; S8 24 h; S15 48 h; S6 y S7 45 días; S4b 14 días; otras 7 días) o tiene `desactualizada = 1`.
  - Panel lateral: interruptores de capas (departamentos, sismos, zona Niño 1+2, altura por riesgo), control deslizante de magnitud mínima (de 3 a 8, paso 0,1), filtro por departamento (lista de los 25), fechas desde y hasta dentro de los 30 días cargados, y botón "Restablecer cámara".
  - Tooltip HTML posicionado con `vector.project(camera)`: magnitud, profundidad, fecha y hora de Lima, distrito, provincia y departamento (o "En el mar, frente a <distrito>" si `en_mar = 1`), nivel de riesgo del distrito, fuente y enlace oficial. Se abre al pasar el puntero o al hacer clic, y se cierra con Escape.
  - Leyenda de alerta por magnitud y de riesgo, con texto.
  - Una tabla accesible (oculta a la vista, visible para lectores de pantalla y desplegable con un botón "Ver lista") con los 20 sismos más recientes.
  - Banner visible "Datos de muestra: la API no respondió" cuando `mock` es `true`.
  - Pie con los avisos fijos, las fuentes con enlace y un enlace a `/api/v1/openapi.json`.
- Accesibilidad: todos los controles con teclado, foco visible, `aria-label` donde no haya texto, contraste AA en el texto, `lang="es"`.
- `?debug=1` muestra un contador de cuadros por segundo y `renderer.info.memory` (geometrías y texturas).

## Diseño

Tipografía de sistema (`"Segoe UI Variable", "Segoe UI", system-ui, sans-serif`), cifras tabulares. Fondo de la escena azul noche del Pacífico (`#06131D`), paneles `rgba(10, 26, 38, 0.66)` con `backdrop-filter: blur(14px)` y borde de 1 px `rgba(140, 190, 220, 0.18)`, texto `#E4EDF3`, texto secundario `#93A9B8`. Tierra extruida `#163246` con bordes `#5B8CA8`. El acento se reserva para el estado (alerta, atraso). Sin gradientes decorativos ni sombras de colores.

## Pruebas (Vitest; TDD)

1. `latLonToVector3(-9.19, -75.015)` es (0, 0, 0); un punto 1° al norte tiene `z` negativo cercano a −11,06; uno 1° al este tiene `x` positivo cercano a 10,99.
2. `geojsonAFormas` da una forma por polígono, con sus huecos.
3. Escala de sismos acotada en 0,3 y 6; color según `nivelesAlerta`.
4. Filtros: magnitud mínima, departamento y fechas dejan el `count` esperado.
5. Umbrales de frescura: cada fuente pasa a "atrasada" justo después de su umbral.
6. `datos.ts` con un `fetch` falso: reintenta 3 veces con esperas crecientes (temporizadores falsos), aborta a los 15 s, cae al mock con `mock: true`, y `detener()` corta el sondeo.
7. Memoria: crear la escena sin renderer real (el motor acepta un renderer inyectado para pruebas), llamar 50 veces a `updateData` con datos distintos y comprobar que la cantidad de geometrías y materiales vivos (creados menos liberados) no crece.
8. `destroy()` libera todo (cero geometrías vivas).

## Criterio de salida (lo comprueba el coordinador en el navegador)

60 cuadros por segundo con 2000 sismos y los 25 departamentos en una laptop media (`?debug=1`), y `renderer.info.memory` estable tras 50 actualizaciones.
