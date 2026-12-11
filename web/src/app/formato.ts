const FORMATO_LIMA = new Intl.DateTimeFormat('es-PE', {
  timeZone: 'America/Lima',
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const FORMATO_DIA_LIMA = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/Lima',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

/** `2026-12-11T19:35:00Z` → `11/12/2026 14:35` (hora de Lima). */
export function formatearFechaLima(iso: string | null | undefined): string {
  if (!iso) return '—';
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return '—';
  const p: Record<string, string> = {};
  for (const parte of FORMATO_LIMA.formatToParts(t)) p[parte.type] = parte.value;
  return `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}`;
}

const FORMATO_HORA_LIMA = new Intl.DateTimeFormat('es-PE', {
  timeZone: 'America/Lima',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

/** Hora de Lima `HH:MM` de un instante. */
export function formatearHoraLima(ms: number): string {
  const p: Record<string, string> = {};
  for (const parte of FORMATO_HORA_LIMA.formatToParts(ms)) p[parte.type] = parte.value;
  return `${p.hour}:${p.minute}`;
}

/** Fecha de Lima `YYYY-MM-DD` de un instante. */
export function diaLima(ms: number): string {
  return FORMATO_DIA_LIMA.format(ms);
}

/** `2026-11-28` → `28/11/2026`. */
export function formatearDia(fecha: string | null | undefined): string {
  if (!fecha) return '—';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(fecha);
  return m ? `${m[3]}/${m[2]}/${m[1]}` : fecha;
}

/** Número con coma decimal y signo menos tipográfico. */
export function formatearNumero(valor: number | null | undefined, decimales: number): string {
  if (valor === null || valor === undefined || !Number.isFinite(valor)) return '—';
  const texto = Math.abs(valor).toFixed(decimales).replace('.', ',');
  const redondeado = Number(Math.abs(valor).toFixed(decimales));
  return valor < 0 && redondeado !== 0 ? `−${texto}` : texto;
}

/** Enteros según la RAE: sin separador hasta 9999 y con espacio fino desde 10 000. */
export function formatearEntero(valor: number): string {
  const n = Math.round(valor);
  const texto = String(Math.abs(n));
  const agrupado = texto.length <= 4 ? texto : texto.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return n < 0 ? `−${agrupado}` : agrupado;
}

/** Igual que formatearNumero, con "+" para positivos. */
export function formatearVariacion(valor: number | null | undefined, decimales: number): string {
  if (valor === null || valor === undefined || !Number.isFinite(valor)) return '—';
  const texto = formatearNumero(valor, decimales);
  return valor > 0 && Number(valor.toFixed(decimales)) !== 0 ? `+${texto}` : texto;
}

const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'setiembre', 'octubre', 'noviembre', 'diciembre'];

export function nombreMes(mes: number | null | undefined): string {
  return mes && mes >= 1 && mes <= 12 ? MESES[mes - 1]! : '';
}

const MINUSCULAS = new Set(['de', 'del', 'la', 'las', 'los', 'y', 'el', 'en']);

/** "SAN JUAN DE LURIGANCHO" → "San Juan de Lurigancho". No agrega tildes que no vengan en el dato. */
export function nombrePropio(texto: string | null | undefined): string {
  if (!texto) return '';
  return texto
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .map((p, i) => (i > 0 && MINUSCULAS.has(p) ? p : p.charAt(0).toUpperCase() + p.slice(1)))
    .join(' ');
}
