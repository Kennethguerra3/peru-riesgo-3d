// Visual de Power BI: los sismos del Perú en 3D sobre el núcleo de la escena web (web/src/nucleo).
// El renderer WebGL se crea una sola vez en el constructor y se libera en destroy();
// update() solo cambia los datos y el tamaño. No hace llamadas de red.
import type powerbi from 'powerbi-visuals-api';
import '../style/visual.less';

import { formatearEntero, formatearFechaLima, formatearNumero } from '../../web/src/app/formato';
import { ALERTA_POR_DEFECTO, colorAlerta } from '../../web/src/nucleo/colores';
import { crearEscena, type Escena, type OpcionesEscena } from '../../web/src/nucleo/escena';
import type { Snapshot } from '../../web/src/nucleo/tipos';
import { LIMITE_FILAS, convertirDataView, type ResultadoConversion, type SismoVisual } from './datos';
import { geoDepartamentos } from './departamentos';

type IVisual = powerbi.extensibility.visual.IVisual;
type VisualConstructorOptions = powerbi.extensibility.visual.VisualConstructorOptions;
type VisualUpdateOptions = powerbi.extensibility.visual.VisualUpdateOptions;
type IVisualEventService = powerbi.extensibility.IVisualEventService;
type PaletaExtendida = powerbi.extensibility.ISandboxExtendedColorPalette;

// FormattingComponent es un `const enum` de la API: con `import type` se usa su valor literal.
const INTERRUPTOR = 'ToggleSwitch' as unknown as powerbi.visuals.FormattingComponent.ToggleSwitch;

export const TEXTOS = {
  region: 'Escena 3D de sismos del Perú',
  ayuda: 'Arrastra para girar la vista, usa la rueda para acercar y, con el foco en la escena, las flechas para desplazarla.',
  sinSismos: 'Sin sismos en el filtro actual',
  faltanCampos: 'Agrega los campos Latitud y Longitud del sismo para dibujar la escena.',
  error: 'No se pudo dibujar la escena con estos datos.',
  recorte: `Se alcanzó el límite de ${LIMITE_FILAS} sismos: puede haber más en el filtro actual. Acota las fechas o la magnitud para verlos todos.`,
  notaColores: 'Colores referenciales, no oficiales del IGP.',
} as const;

const LEYENDA: [nivel: string, texto: string][] = [
  ['verde', 'Magnitud menor que 4,5'],
  ['amarillo', 'De 4,5 a menos de 6'],
  ['rojo', '6 o más'],
];

let instancias = 0;

function crear<K extends keyof HTMLElementTagNameMap>(etiqueta: K, clase: string, texto?: string): HTMLElementTagNameMap[K] {
  const el = document.createElement(etiqueta);
  el.className = clase;
  if (texto !== undefined) el.textContent = texto;
  return el;
}

/** Snapshot mínimo para la escena: solo sismos. Sin riesgo, ENSO ni avisos (no vienen en este visual). */
function snapshotDe(sismos: SismoVisual[]): Snapshot {
  return {
    sismos,
    ultimoSismo: null,
    enso: { icen: null, icenAnterior: null, roni: null, rnino34: null },
    enfen: null,
    avisos: [],
    riesgos: [],
    dengue: null,
    nivelesAlerta: ALERTA_POR_DEFECTO,
    lastUpdated: null,
    sourceHealth: [],
    mock: false,
  };
}

function magnitudTexto(mag: number | null): string {
  return mag === null ? 'Magnitud sin dato' : `Magnitud ${formatearNumero(mag, 1)}`;
}

export class Visual implements IVisual {
  private readonly raiz: HTMLElement;
  private readonly contenedor: HTMLDivElement;
  private readonly lienzo: HTMLDivElement;
  private readonly resumen: HTMLParagraphElement;
  private readonly aviso: HTMLParagraphElement;
  private readonly mensaje: HTMLParagraphElement;
  private readonly tooltip: HTMLDivElement;
  private readonly leyendaLista: HTMLUListElement;
  private readonly escena: Escena;
  private mostrarLeyenda = true;
  private readonly eventos: IVisualEventService | undefined;
  private geoCargada = false;
  private destruido = false;
  private puntero: { x: number; y: number } | null = null;
  private idCuadro: number | null = null;

  private readonly alMoverPuntero = (e: PointerEvent): void => {
    const caja = this.lienzo.getBoundingClientRect();
    this.puntero = { x: e.clientX - caja.left, y: e.clientY - caja.top };
    if (this.idCuadro === null && typeof requestAnimationFrame === 'function') {
      this.idCuadro = requestAnimationFrame(() => {
        this.idCuadro = null;
        this.actualizarTooltip();
      });
    }
  };

  private readonly alSalirPuntero = (): void => {
    this.puntero = null;
    this.tooltip.hidden = true;
  };

  // El plugin que genera pbiviz declara `options` opcional; Power BI siempre lo entrega.
  constructor(options?: VisualConstructorOptions, dependencias: OpcionesEscena = {}) {
    if (!options?.element) throw new Error('Power BI no entregó el elemento del visual.');
    this.raiz = options.element;
    this.eventos = options.host?.eventService;
    const n = ++instancias;

    this.contenedor = crear('div', 'sismos3d');
    this.contenedor.setAttribute('role', 'region');
    this.contenedor.setAttribute('aria-label', TEXTOS.region);

    this.lienzo = crear('div', 'sismos3d__lienzo');
    this.resumen = crear('p', 'sismos3d__resumen');
    this.resumen.id = `sismos3d-resumen-${n}`;
    this.resumen.setAttribute('aria-live', 'polite');
    const ayuda = crear('p', 'sismos3d__oculto', TEXTOS.ayuda);
    ayuda.id = `sismos3d-ayuda-${n}`;
    this.contenedor.setAttribute('aria-describedby', `${this.resumen.id} ${ayuda.id}`);

    this.aviso = crear('p', 'sismos3d__aviso', TEXTOS.recorte);
    this.aviso.setAttribute('role', 'status');
    this.aviso.hidden = true;
    this.mensaje = crear('p', 'sismos3d__mensaje');
    this.mensaje.setAttribute('role', 'status');
    this.mensaje.hidden = true;
    this.tooltip = crear('div', 'sismos3d__tooltip');
    this.tooltip.setAttribute('aria-hidden', 'true');
    this.tooltip.hidden = true;

    this.leyendaLista = this.leyenda();
    this.contenedor.append(this.lienzo, this.resumen, ayuda, this.leyendaLista, this.aviso, this.mensaje, this.tooltip);
    this.raiz.append(this.contenedor);

    // Alto contraste: los textos superpuestos toman los colores del tema de Power BI.
    const paleta = options.host?.colorPalette as PaletaExtendida | undefined;
    if (paleta?.isHighContrast) {
      this.contenedor.classList.add('sismos3d--alto-contraste');
      this.contenedor.style.setProperty('--sismos3d-texto', paleta.foreground.value);
      this.contenedor.style.setProperty('--sismos3d-panel', paleta.background.value);
    }

    // Un solo renderer en toda la vida del visual.
    this.escena = crearEscena(this.lienzo, dependencias);
    this.escena.setCapas({ nino: false });
    const lienzo = this.lienzo.querySelector('canvas');
    lienzo?.setAttribute('aria-label', TEXTOS.region);

    this.lienzo.addEventListener('pointermove', this.alMoverPuntero);
    this.lienzo.addEventListener('pointerleave', this.alSalirPuntero);
  }

  private leyenda(): HTMLUListElement {
    const lista = crear('ul', 'sismos3d__leyenda');
    lista.setAttribute('aria-label', 'Leyenda de colores por magnitud');
    for (const [nivel, texto] of LEYENDA) {
      const item = crear('li', 'sismos3d__leyenda-item');
      const muestra = crear('span', 'sismos3d__muestra');
      muestra.style.background = colorAlerta(nivel, ALERTA_POR_DEFECTO);
      muestra.setAttribute('aria-hidden', 'true');
      item.append(muestra, document.createTextNode(texto));
      lista.append(item);
    }
    lista.append(crear('li', 'sismos3d__nota', TEXTOS.notaColores));
    return lista;
  }

  update(options: VisualUpdateOptions): void {
    if (this.destruido) return;
    this.eventos?.renderingStarted(options);
    try {
      this.aplicarTamano(options.viewport);
      const vista = options.dataViews?.[0];
      this.mostrarLeyenda = vista?.metadata?.objects?.leyenda?.mostrar !== false;
      this.leyendaLista.hidden = !this.mostrarLeyenda;
      const resultado = convertirDataView(vista);
      this.escena.updateData(snapshotDe(resultado.sismos), this.geoCargada ? undefined : geoDepartamentos());
      this.geoCargada = true;
      this.mostrarEstado(resultado);
      if (this.puntero) this.actualizarTooltip();
      this.eventos?.renderingFinished(options);
    } catch (error) {
      this.mensaje.textContent = TEXTOS.error;
      this.mensaje.hidden = false;
      this.eventos?.renderingFailed(options, String(error));
    }
  }

  private aplicarTamano(viewport: powerbi.IViewport | undefined): void {
    if (!viewport) return;
    this.lienzo.style.width = `${Math.max(0, Math.floor(viewport.width))}px`;
    this.lienzo.style.height = `${Math.max(0, Math.floor(viewport.height))}px`;
    this.escena.ajustarTamano();
  }

  private mostrarEstado(r: ResultadoConversion): void {
    const n = r.sismos.length;
    if (r.faltan.length) {
      this.mensaje.textContent = TEXTOS.faltanCampos;
    } else if (n === 0) {
      this.mensaje.textContent = TEXTOS.sinSismos;
    }
    this.mensaje.hidden = !(r.faltan.length || n === 0);
    this.aviso.hidden = !(n > 0 && r.recortado);

    const partes: string[] = [];
    if (n > 0) {
      partes.push(`${formatearEntero(n)} ${n === 1 ? 'sismo' : 'sismos'}`);
      const mags = r.sismos.map((s) => s.mag).filter((m): m is number => m !== null);
      if (mags.length) partes.push(`magnitud máxima ${formatearNumero(Math.max(...mags), 1)}`);
      if (r.sinMagnitud) partes.push(`${formatearEntero(r.sinMagnitud)} sin magnitud`);
    }
    if (r.descartadas) {
      partes.push(`${formatearEntero(r.descartadas)} ${r.descartadas === 1 ? 'fila' : 'filas'} sin coordenadas válidas`);
    }
    this.resumen.textContent = partes.join(' · ');
    this.resumen.hidden = partes.length === 0;
  }

  private actualizarTooltip(): void {
    if (this.destruido || !this.puntero) return;
    const s = this.escena.elegir(this.puntero.x, this.puntero.y) as SismoVisual | null;
    if (!s) {
      this.tooltip.hidden = true;
      return;
    }
    const lineas = [
      s.prof_km === null ? 'Profundidad sin dato' : `Profundidad ${formatearNumero(s.prof_km, 0)} km`,
      s.fecha_utc ? `${formatearFechaLima(s.fecha_utc)} (hora de Lima)` : 'Fecha sin dato',
      s.lugar ?? s.departamento ?? 'En el mar o fuera del Perú',
    ];
    const titulo = crear('p', 'sismos3d__tooltip-titulo', magnitudTexto(s.mag));
    this.tooltip.replaceChildren(titulo, ...lineas.map((l) => crear('p', 'sismos3d__tooltip-linea', l)));
    this.tooltip.hidden = false;
    const ancho = this.tooltip.offsetWidth || 220;
    const alto = this.tooltip.offsetHeight || 80;
    const maxX = this.lienzo.clientWidth - ancho - 8;
    const maxY = this.lienzo.clientHeight - alto - 8;
    const x = this.puntero.x + 14 > maxX ? this.puntero.x - ancho - 14 : this.puntero.x + 14;
    const y = this.puntero.y + 14 > maxY ? this.puntero.y - alto - 14 : this.puntero.y + 14;
    this.tooltip.style.left = `${Math.max(8, x)}px`;
    this.tooltip.style.top = `${Math.max(8, y)}px`;
  }

  /** Panel de formato: una tarjeta para mostrar u ocultar la leyenda (objeto `leyenda` en capabilities.json). */
  getFormattingModel(): powerbi.visuals.FormattingModel {
    return {
      cards: [
        {
          uid: 'leyenda_tarjeta',
          displayName: 'Leyenda',
          groups: [
            {
              uid: 'leyenda_grupo',
              displayName: 'Opciones',
              slices: [
                {
                  uid: 'leyenda_mostrar',
                  displayName: 'Mostrar leyenda',
                  control: {
                    type: INTERRUPTOR,
                    properties: {
                      descriptor: { objectName: 'leyenda', propertyName: 'mostrar' },
                      value: this.mostrarLeyenda,
                    },
                  },
                },
              ],
            },
          ],
          revertToDefaultDescriptors: [{ objectName: 'leyenda', propertyName: 'mostrar' }],
        },
      ],
    };
  }

  destroy(): void {
    if (this.destruido) return;
    this.destruido = true;
    if (this.idCuadro !== null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.idCuadro);
    this.idCuadro = null;
    this.lienzo.removeEventListener('pointermove', this.alMoverPuntero);
    this.lienzo.removeEventListener('pointerleave', this.alSalirPuntero);
    this.escena.destroy();
    this.contenedor.remove();
  }
}
