import { depDe } from '../nucleo/capas/sismos';
import { COLOR_RIESGO, colorAlerta, colorIcen, cssDeRgb } from '../nucleo/colores';
import { ESCALA_RIESGO } from '../nucleo/riesgo';
import type { NivelAlerta, SaludFuente, Sismo, Snapshot } from '../nucleo/tipos';
import { DEPARTAMENTOS, ENLACES_FUENTES, nombreDepartamento, nombreFuente } from './catalogos';
import {
  formatearDia,
  formatearEntero,
  formatearFechaLima,
  formatearNumero,
  formatearVariacion,
  nombreMes,
  nombrePropio,
} from './formato';
import { estadoFrescura, estaAtrasada } from './frescura';

function $(id: string): HTMLElement {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Falta el elemento #${id}`);
  return el;
}

/** Crea un elemento con texto (nunca HTML: los datos externos se tratan como texto). */
function el<K extends keyof HTMLElementTagNameMap>(
  etiqueta: K,
  texto?: string | null,
  clase?: string,
): HTMLElementTagNameMap[K] {
  const e = document.createElement(etiqueta);
  if (texto) e.textContent = texto;
  if (clase) e.className = clase;
  return e;
}

/** Solo enlaces http(s). */
function enlaceSeguro(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url, location.href);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
  } catch {
    return null;
  }
}

function enlace(texto: string, url: string | null | undefined): HTMLElement {
  const href = enlaceSeguro(url);
  if (!href) return el('span', texto);
  const a = el('a', texto);
  a.href = href;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}

export function lugarDe(s: Sismo): string {
  const distrito = nombrePropio(s.distrito);
  const dep = nombreDepartamento(depDe(s)) ?? nombrePropio(s.departamento);
  if (s.en_mar === 1) return distrito ? `En el mar, frente a ${distrito}` : 'En el mar';
  const provincia = nombrePropio(s.provincia);
  return [distrito, provincia, dep].filter(Boolean).join(', ') || 'Ubicación sin cruce con ubigeo';
}

export function magnitudTexto(mag: number | null): string {
  return mag === null ? 'M —' : `M ${formatearNumero(mag, 1)}`;
}

export class Interfaz {
  readonly tooltip = $('tooltip');
  private readonly tooltipContenido = $('tooltip-contenido');

  /** Rellena el selector de departamentos (los 25, con tildes). */
  prepararFiltros(): void {
    const sel = $('filtro-dep') as HTMLSelectElement;
    for (const d of DEPARTAMENTOS) {
      const o = el('option', d.nombre);
      o.value = d.dep;
      sel.append(o);
    }
  }

  /** Límites de fechas: los 30 días cargados. */
  limitarFechas(min: string, max: string): void {
    for (const id of ['filtro-desde', 'filtro-hasta']) {
      const i = $(id) as HTMLInputElement;
      i.min = min;
      i.max = max;
    }
  }

  mostrarSinDatos(mensaje: string | null): void {
    const p = $('sin-datos');
    p.hidden = mensaje === null;
    if (mensaje) p.textContent = mensaje;
  }

  mostrarMock(mock: boolean): void {
    $('banner-mock').hidden = !mock;
  }

  mostrarDesarrollo(): void {
    $('banner-desarrollo').hidden = false;
  }

  /** Aviso de que se muestran datos de una actualización anterior; null lo oculta. */
  mostrarDesactualizado(texto: string | null): void {
    const b = $('banner-desactualizado');
    b.hidden = texto === null;
    b.textContent = texto ?? '';
  }

  /** Saca o devuelve los botones de la lista al orden de tabulación (la tabla sigue legible). */
  tabulacionLista(tabulable: boolean): void {
    for (const b of document.querySelectorAll<HTMLButtonElement>('#lista-cuerpo button')) {
      b.tabIndex = tabulable ? 0 : -1;
    }
  }

  barra(s: Snapshot, ahora: number): void {
    // Último sismo
    const us = $('dato-ultimo-sismo');
    us.replaceChildren();
    if (s.ultimoSismo) {
      us.append(
        el('span', magnitudTexto(s.ultimoSismo.mag)),
        el('span', ` · ${lugarDe(s.ultimoSismo)} · `, 'secundario'),
        el('span', formatearFechaLima(s.ultimoSismo.fecha_utc)),
      );
    } else us.textContent = 'Sin registro';

    // ENFEN
    const en = $('dato-enfen');
    en.replaceChildren();
    if (s.enfen) {
      en.append(enlace(s.enfen.estado ?? 'Sin estado', s.enfen.url));
      en.append(el('span', ` · ${formatearDia(s.enfen.fecha)}`, 'secundario'));
    } else en.textContent = 'Sin dato';

    // ICEN
    const icen = s.enso?.icen ?? null;
    const anterior = s.enso?.icenAnterior ?? null;
    $('dato-icen-titulo').textContent = icen ? `ICEN ${nombreMes(icen.mes)} ${icen.anio}`.trim() : 'ICEN';
    const di = $('dato-icen');
    di.replaceChildren();
    if (icen && icen.valor !== null) {
      di.append(el('span', formatearNumero(icen.valor, 2)));
      if (anterior && anterior.valor !== null) {
        di.append(el('span', ` (${formatearVariacion(icen.valor - anterior.valor, 2)} respecto del mes anterior)`, 'secundario'));
      }
    } else di.textContent = 'Sin dato';

    // Distritos en riesgo Muy Alto
    const total = (s.riesgos ?? []).reduce((a, r) => a + (r.muy_alto || 0), 0);
    $('dato-muy-alto').textContent = (s.riesgos ?? []).length ? formatearEntero(total) : 'Sin dato';

    this.sincronizacion(s.lastUpdated, s.sourceHealth ?? [], ahora);
  }

  private sincronizacion(ultima: string | null, fuentes: readonly SaludFuente[], ahora: number): void {
    const resumen = $('sincro-resumen');
    const atrasadas = fuentes.filter((f) => estaAtrasada(f, ahora));
    resumen.replaceChildren(el('span', formatearFechaLima(ultima)));
    if (atrasadas.length) {
      resumen.append(
        el('span', ` · ${atrasadas.length} ${atrasadas.length === 1 ? 'fuente atrasada' : 'fuentes atrasadas'}`, 'atrasada'),
      );
    }
    const lista = $('sincro-lista');
    lista.replaceChildren();
    for (const f of fuentes) {
      const li = el('li');
      li.append(enlace(nombreFuente(f), ENLACES_FUENTES[f.fuente]));
      const derecha = el('span', formatearFechaLima(f.ultimo_exito_utc));
      const estado = estadoFrescura(f, ahora);
      if (estado === 'atrasada') derecha.append(el('span', ' · atrasada', 'atrasada'));
      else if (estado === 'carga_unica') derecha.append(el('span', ' · carga única'));
      li.append(derecha);
      lista.append(li);
    }
    if (!fuentes.length) lista.append(el('li', 'Sin información de fuentes'));
  }

  leyenda(niveles: readonly NivelAlerta[]): void {
    const ul = $('leyenda-alerta');
    ul.replaceChildren();
    for (const n of niveles) {
      const li = el('li');
      const m = el('span', null, 'muestra muestra--circulo');
      m.style.background = colorAlerta(n.nivel, niveles);
      const desde = n.mag_min ?? 0;
      const rango =
        n.mag_max === null ? `${formatearNumero(desde, 1)} o más` : desde <= 0 ? `menor que ${formatearNumero(n.mag_max, 1)}` : `${formatearNumero(desde, 1)} a menos de ${formatearNumero(n.mag_max, 1)}`;
      li.append(m, el('span', `${n.nivel.charAt(0).toUpperCase()}${n.nivel.slice(1)}: magnitud ${rango}`));
      ul.append(li);
    }
    const ur = $('leyenda-riesgo');
    if (!ur.childElementCount) {
      for (const clave of ESCALA_RIESGO) {
        const li = el('li');
        const m = el('span', null, 'muestra');
        m.style.background = COLOR_RIESGO[clave];
        li.append(m, el('span', clave));
        ur.append(li);
      }
      const g = document.querySelector<HTMLElement>('.gradiente');
      if (g) {
        g.style.background = `linear-gradient(to right, ${cssDeRgb(colorIcen(-1.5))}, ${cssDeRgb(colorIcen(0))} 37.5%, ${cssDeRgb(colorIcen(2.5))})`;
      }
    }
  }

  avisoNino(visible: boolean): void {
    $('aviso-nino').hidden = !visible;
    $('leyenda-nino').hidden = !visible;
  }

  pie(s: Snapshot, base: string): void {
    const cont = $('pie-fuentes');
    cont.replaceChildren();
    const fuentes = s.sourceHealth ?? [];
    fuentes.forEach((f, i) => {
      if (i > 0) cont.append(document.createTextNode('; '));
      cont.append(enlace(nombreFuente(f), ENLACES_FUENTES[f.fuente]));
    });
    if (!fuentes.length) cont.textContent = 'sin información de fuentes';
    ($('enlace-openapi') as HTMLAnchorElement).href = `${base.replace(/\/+$/, '')}/api/v1/openapi.json`;
  }

  conteo(visibles: number, total: number): void {
    $('filtro-conteo').textContent = `${formatearEntero(visibles)} de ${formatearEntero(total)} sismos visibles`;
  }

  /** Tabla accesible con los 20 sismos más recientes. */
  lista(sismos: readonly Sismo[], alElegir: (s: Sismo, boton: HTMLButtonElement) => void, tabulable: boolean): void {
    const cuerpo = $('lista-cuerpo');
    cuerpo.replaceChildren();
    const recientes = [...sismos].sort((a, b) => (a.fecha_utc < b.fecha_utc ? 1 : -1)).slice(0, 20);
    for (const s of recientes) {
      const tr = el('tr');
      tr.append(
        el('td', formatearFechaLima(s.fecha_utc)),
        el('td', magnitudTexto(s.mag)),
        el('td', s.prof_km === null ? '—' : `${formatearNumero(s.prof_km, 0)} km`),
        el('td', lugarDe(s)),
        el('td', s.nivel_riesgo ?? 'Sin dato'),
      );
      const td = el('td');
      const b = el('button', 'Ver en el mapa', 'boton');
      b.type = 'button';
      b.tabIndex = tabulable ? 0 : -1;
      b.setAttribute('aria-label', `Ver en el mapa el sismo ${magnitudTexto(s.mag)} del ${formatearFechaLima(s.fecha_utc)}`);
      b.addEventListener('click', () => alElegir(s, b));
      td.append(b);
      tr.append(td);
      cuerpo.append(tr);
    }
    if (!recientes.length) {
      const tr = el('tr');
      const td = el('td', 'No hay sismos con los filtros elegidos.');
      td.colSpan = 6;
      tr.append(td);
      cuerpo.append(tr);
    }
  }

  /** Contenido del tooltip de un sismo. */
  contenidoTooltip(s: Sismo): void {
    const c = this.tooltipContenido;
    c.replaceChildren();
    const titulo = el('h2', `${magnitudTexto(s.mag)} · profundidad ${s.prof_km === null ? '—' : `${formatearNumero(s.prof_km, 0)} km`}`);
    titulo.id = 'tooltip-titulo';
    c.append(
      titulo,
      el('p', `${formatearFechaLima(s.fecha_utc)} (hora de Lima)`),
      el('p', lugarDe(s)),
      el('p', `Riesgo del distrito: ${s.nivel_riesgo ?? 'sin dato'}`, 'secundario'),
    );
    const fuente = el('p', `Fuente: ${s.fuente ?? 'sin dato'}`, 'secundario');
    if (enlaceSeguro(s.url)) {
      fuente.append(document.createTextNode(' · '), enlace('Ver reporte oficial', s.url));
    }
    c.append(fuente);
  }

  posicionarTooltip(x: number, y: number): void {
    const t = this.tooltip;
    const ancho = t.offsetWidth || 260;
    const alto = t.offsetHeight || 120;
    let left = x + 16;
    let top = y + 16;
    if (left + ancho > innerWidth - 8) left = x - ancho - 16;
    if (top + alto > innerHeight - 8) top = y - alto - 16;
    t.style.left = `${Math.max(8, left)}px`;
    t.style.top = `${Math.max(8, top)}px`;
  }
}
