"""S15 · Dengue (CDC MINSA): sala situacional diaria (`fact_dengue_diario`) e histórico 2000-2025 agregado.

Sala diaria (`extraer`, grupo `diario`): se leen tres tablas ya agregadas: departamentos (confirmados, probables,
total de casos, fallecidos), distritos (casos y fallecidos) y forma clínica por distrito (con signos de alarma,
sin ellos y graves). La página antigua las traía como Excel en base64 dentro del HTML; desde el 13/12/2026 solo
redirige a la sala nueva, que se lee con `sala_dengue_shiny`. Allí la forma clínica viene en el mismo Excel de
distritos. Los nombres se limpian y se cruzan con
`dim_ubigeo`; los totales por departamento se cuadran contra la fila TOTAL. Nunca se lee `defunciones_dengue.xlsx`
(una fila por persona): las muertes salen solo de las columnas de fallecidos de las tablas agregadas.

Histórico (`extraer_hist`, carga única `dengue_hist`): CSV de datos abiertos con un caso por fila (licencia ODC-BY).
Se descarga a `etl/_descargas/`, se lee en flujo y se agrega en memoria por `anio, semana, ubigeo`; el archivo se
borra al terminar. Ningún campo por persona se guarda ni se registra: solo se escriben conteos.
"""
from __future__ import annotations

import csv
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from etl.common.contexto import Contexto
from etl.common.errores import FuenteNoDisponible
from etl.common.lote import Lote
from etl.fase0_puente import (
    DATASET_API_DENGUE, DATASET_ID_DENGUE, MAX_SALA_BYTES, SALA_DENGUE, extraer_excels, fecha_corte, leer_xlsx,
    normalizar, pedir, PATRON_XLSX_DENGUE,
)
from etl.load.d1 import costo_por_fila
from etl.sources.sala_dengue_shiny import leer_sala
from etl.transform.dengue import IndiceNombres, cuadrar, limpiar_nombre

SALA = SALA_DENGUE
DATASET_API = DATASET_API_DENGUE
DIR_DESCARGAS = Path(__file__).resolve().parents[1] / "_descargas"
NOMBRE_DESCARGA = "dengue_historico.csv"

TABLA_DIARIO = "fact_dengue_diario"
CLAVE_DIARIO = ["fecha_corte", "ubigeo"]
TABLA_HIST = "fact_dengue_semanal_hist"
CLAVE_HIST = ["anio", "semana", "ubigeo"]
FUENTE_HIST = "dengue_hist"
AVISO_PARCIAL = "parcial"
UMBRAL_SIN_UBIGEO = 0.01   # fracción de los casos que puede quedar sin ubigeo antes de advertir
UTC_LIMA = timezone(timedelta(hours=-5))

ARCHIVO_DEPARTAMENTOS = "indicadores_dengue_diario.xlsx"
ARCHIVO_DISTRITOS = "indicadores_dengue_diario_distrito.xlsx"
ARCHIVO_FORMA = "casos_dengue_forma_clinica.xlsx"
ARCHIVOS_USADOS = frozenset({ARCHIVO_DEPARTAMENTOS, ARCHIVO_DISTRITOS, ARCHIVO_FORMA})
# Encabezado normalizado (sin tildes, asteriscos ni mayúsculas) -> columna de salida.
COLUMNAS_DEPARTAMENTOS = {"departamento": "departamento", "confirmados": "confirmados", "probables": "probables",
                          "total de casos": "total_casos", "total de fallecidos": "fallecidos"}
COLUMNAS_DISTRITOS = {"departamento": "departamento", "provincia": "provincia", "distrito": "distrito",
                      "casos": "total_casos", "fallecidos": "fallecidos"}
COLUMNAS_FORMA = {"departamento": "departamento", "provincia": "provincia", "distrito": "distrito",
                  "con signos de alarma": "con_signos_alarma", "sin signos de alarma": "sin_signos_alarma",
                  "grave": "graves"}
# La sala nueva titula así la primera columna de la tabla de departamentos.
EQUIVALENTES = {"diris/geresa/diresa": "departamento"}
NUMERICAS = ("confirmados", "probables", "total_casos", "fallecidos", "con_signos_alarma", "sin_signos_alarma", "graves")
ERRORES_XLSX = (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, ValueError)


# ---------------------------------------------------------------- utilidades comunes
def _entero(texto) -> int | None:
    """Número entero del texto de una celda ('1,234' o '12.0'); None si está vacío o no es un entero."""
    try:
        valor = float(str(texto).strip().replace(",", ""))
    except ValueError:
        return None
    return int(valor) if valor.is_integer() else None


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def fecha_dato_utc(corte: dict) -> datetime:
    """Momento del corte en UTC: la fecha con su hora de Lima (00:00 si la sala no la trae)."""
    hora, minuto = (int(x) for x in (corte.get("hora") or "0:0").split(":"))
    local = datetime.strptime(corte["fecha"], "%Y-%m-%d").replace(hour=hora, minute=minuto, tzinfo=UTC_LIMA)
    return local.astimezone(timezone.utc)


def _dim_ubigeo(ctx: Contexto) -> IndiceNombres:
    filas = ctx.d1.consultar("SELECT ubigeo, nivel, departamento, provincia, distrito FROM dim_ubigeo").filas
    if not filas:
        raise FuenteNoDisponible("dim_ubigeo está vacía: falta correr la carga única `ubigeo` antes de cargar dengue")
    return IndiceNombres(filas)


# ---------------------------------------------------------------- sala diaria
@dataclass
class _Tabla:
    filas: list[dict] = field(default_factory=list)
    total: dict | None = None
    faltan: list[str] = field(default_factory=list)


def _es_fila_total(celdas: list[str]) -> bool:
    return any(normalizar(c) in ("total", "total general", "peru") for c in celdas[:3])


def _leer_tabla(filas: list[list[str]], columnas: dict[str, str]) -> _Tabla:
    """Filas de datos, fila TOTAL y encabezados que faltan. Los números pasan a entero (None si no se leen)."""
    if not filas:
        return _Tabla(faltan=list(columnas))
    encabezado = [EQUIVALENTES.get(c, c) for c in map(normalizar, filas[0])]
    faltan = [c for c in columnas if c not in encabezado]
    if faltan:
        return _Tabla(faltan=faltan)
    posicion = {salida: encabezado.index(c) for c, salida in columnas.items()}
    tabla = _Tabla()
    for celdas in filas[1:]:
        if not any(c.strip() for c in celdas):
            continue
        fila = {s: (celdas[i] if i < len(celdas) else "") for s, i in posicion.items()}
        for s in fila:
            if s in NUMERICAS:
                fila[s] = _entero(fila[s])
        if _es_fila_total(celdas):
            tabla.total = fila
        else:
            tabla.filas.append(fila)
    return tabla


def _vacio(aviso: str) -> list[Lote]:
    """Lote sin filas: la fuente respondió pero no se pudo usar; no se escribe ni se borra nada."""
    return [Lote("S15", TABLA_DIARIO, CLAVE_DIARIO, [], aviso=aviso)]


def _sumar(filas: list[dict], columnas: tuple[str, ...], estricto: bool = False) -> tuple[dict, int]:
    """Suma por columna solo las celdas legibles; None si ninguna se lee. Devuelve también cuántas celdas fueron ilegibles.

    Con `estricto=True` basta una celda ilegible en el grupo para que esa columna quede None (la suma parcial
    no se publica). Se usa donde la tabla no se cuadra contra ningún total (forma clínica).

    Una celda ilegible (vacía, '-', 's/d', '1.5'...) nunca vale 0: ese 0 sería un dato inventado.
    """
    suma, ilegibles = {}, 0
    for c in columnas:
        valores = [f[c] for f in filas if f.get(c) is not None]
        ilegibles += len(filas) - len(valores)
        suma[c] = sum(valores) if valores and not (estricto and len(valores) < len(filas)) else None
    return suma, ilegibles


def _aviso_ilegibles(nombre: str, ilegibles: int) -> str:
    return (f"{_plural(ilegibles, 'celda ilegible', 'celdas ilegibles')} en {nombre}; quedaron vacías, "
            "no se rellenaron con 0")


def _aviso_sin_ubigeo(nombre: str, filas: list[dict], total_casos: int | None) -> str:
    """Aviso por las filas sin ubigeo de una tabla; lleva ADVERTENCIA si sus casos pasan del 1 % del total.

    Con total 0 no hay nada que advertir (0 de 0). Si el total no se lee, la fracción no se puede calcular y se advierte.
    """
    casos = sum(f["total_casos"] for f in filas if f["total_casos"] is not None)
    if total_casos is None:
        return (f"ADVERTENCIA: {_plural(len(filas), 'fila', 'filas')} sin ubigeo en {nombre} "
                f"({casos} casos legibles; el total no se lee); no se cargaron")
    fraccion = casos / total_casos if total_casos else 0.0
    prefijo = "ADVERTENCIA: " if fraccion > UMBRAL_SIN_UBIGEO else ""
    return (f"{prefijo}{_plural(len(filas), 'fila', 'filas')} sin ubigeo en {nombre} "
            f"({casos} casos, {fraccion:.1%} del total); no se cargaron")


def _departamentos(tabla: _Tabla, indice: IndiceNombres, avisos: list[str]) -> dict[str, dict]:
    """Filas por departamento (ubigeo de 2 dígitos); Lima junta sus DIRIS y su región. Cuadra contra la fila TOTAL."""
    columnas = ("confirmados", "probables", "total_casos", "fallecidos")
    con, sin = {}, []
    for fila in tabla.filas:
        ubigeo = indice.ubigeo(fila["departamento"], None, None)
        if ubigeo is None:
            sin.append(fila)
        else:
            con.setdefault(ubigeo, []).append(fila)
    cuadrar(tabla.filas, tabla.total, columnas)   # contra todas las filas, también las que no tienen ubigeo
    if sin:
        avisos.append(_aviso_sin_ubigeo("la tabla de departamentos", sin, tabla.total["total_casos"]))
    ilegibles, por_departamento = 0, {}
    for u, filas in con.items():
        por_departamento[u], n = _sumar(filas, columnas)
        ilegibles += n
    if ilegibles:
        avisos.append(_aviso_ilegibles("la tabla de departamentos", ilegibles))
    return por_departamento


def _distritos(tabla: _Tabla, indice: IndiceNombres, avisos: list[str]) -> dict[str, dict] | str:
    """Filas por distrito (ubigeo de 6 dígitos). Si la tabla trae fila TOTAL, cuadra contra ella.

    Sin fila TOTAL no hay contra qué cuadrar: si además hay celdas ilegibles devuelve el motivo (texto) y la sala no se escribe.
    """
    columnas = ("total_casos", "fallecidos")
    con, sin = {}, []
    for fila in tabla.filas:
        ubigeo = indice.ubigeo(fila["departamento"], fila["provincia"], fila["distrito"])
        if ubigeo is None:
            sin.append(fila)
        else:
            con.setdefault(ubigeo, []).append(fila)
    if tabla.total is not None:
        cuadrar(tabla.filas, tabla.total, columnas)
    else:
        _, ilegibles_tabla = _sumar(tabla.filas, columnas)
        if ilegibles_tabla:
            return (f"La tabla de distritos no trae fila TOTAL y tiene {_plural(ilegibles_tabla, 'celda ilegible', 'celdas ilegibles')}; "
                    "no hay cómo cuadrarla, no se escribió nada")
    if sin:
        total = tabla.total["total_casos"] if tabla.total else _sumar(tabla.filas, ("total_casos",))[0]["total_casos"]
        avisos.append(_aviso_sin_ubigeo("la tabla de distritos", sin, total))
    ilegibles, por_distrito = 0, {}
    for u, filas in con.items():
        por_distrito[u], n = _sumar(filas, columnas)
        ilegibles += n
    if ilegibles:
        avisos.append(_aviso_ilegibles("la tabla de distritos", ilegibles))
    return por_distrito


def _forma_clinica(tabla: _Tabla, indice: IndiceNombres, avisos: list[str]) -> dict[str, dict]:
    columnas = ("con_signos_alarma", "sin_signos_alarma", "graves")
    por_ubigeo: dict[str, list[dict]] = {}
    for fila in tabla.filas:
        ubigeo = indice.ubigeo(fila["departamento"], fila["provincia"], fila["distrito"])
        if ubigeo is not None:
            por_ubigeo.setdefault(ubigeo, []).append(fila)
    ilegibles, por_forma = 0, {}
    for u, filas in por_ubigeo.items():
        por_forma[u], n = _sumar(filas, columnas, estricto=True)
        ilegibles += n
    if ilegibles:
        avisos.append(_aviso_ilegibles("la tabla de forma clínica", ilegibles))
    return por_forma


def _tablas_de_la_sala(excels: dict[str, bytes], avisos: list[str]) -> tuple[_Tabla, _Tabla, _Tabla | None] | str:
    """Las tres tablas agregadas o un texto con el motivo si falta o cambió alguna de las dos principales.

    Solo se lee lo que se necesita: `defunciones_dengue.xlsx` (una fila por persona) no se abre nunca.
    """
    principales = {}
    for archivo, columnas in ((ARCHIVO_DEPARTAMENTOS, COLUMNAS_DEPARTAMENTOS), (ARCHIVO_DISTRITOS, COLUMNAS_DISTRITOS)):
        if archivo not in excels:
            return f"La sala no trae {archivo}; no se escribió nada"
        try:
            tabla = _leer_tabla(leer_xlsx(excels[archivo]), columnas)
        except ERRORES_XLSX:
            return f"No se pudo leer {archivo}; no se escribió nada"
        if tabla.faltan:
            return f"{archivo} no trae las columnas esperadas ({', '.join(tabla.faltan)}); no se escribió nada"
        principales[archivo] = tabla
    forma = None
    try:
        if ARCHIVO_FORMA in excels:
            forma = _leer_tabla(leer_xlsx(excels[ARCHIVO_FORMA]), COLUMNAS_FORMA)
    except ERRORES_XLSX:
        forma = None
    if forma is None or forma.faltan:
        avisos.append("La tabla de forma clínica no se pudo leer o cambió de columnas; esas columnas quedan vacías")
        forma = None
    return principales[ARCHIVO_DEPARTAMENTOS], principales[ARCHIVO_DISTRITOS], forma


def _excels_necesarios(html: str) -> dict[str, bytes]:
    """Decodifica solo los tres Excel agregados que se usan, filtrando por nombre antes de decodificar.

    El contenido de `defunciones_dengue.xlsx` (una fila por persona) no se decodifica ni se guarda.
    """
    excels: dict[str, bytes] = {}
    for coincidencia in PATRON_XLSX_DENGUE.finditer(html):
        if coincidencia.group(3) in ARCHIVOS_USADOS:
            excels.update(extraer_excels(coincidencia.group(0)))
    return excels


def extraer(ctx: Contexto) -> list[Lote]:
    """Sala diaria -> `fact_dengue_diario` (departamentos y distritos al último corte).

    Si el HTML no trae fecha de corte se lee la sala nueva. Si la sala no responde sube `FuenteNoDisponible` (`fallo_fuente`). Si responde 200 pero vacía, sin fecha de
    corte, sin los Excel o con columnas cambiadas, el lote queda sin filas y con aviso (`sin_datos`). Si los
    totales por departamento no cuadran con la fila TOTAL sube `DescuadreTotales` y no se escribe nada.
    """
    resp = pedir(ctx.cliente, SALA, max_bytes_memoria=MAX_SALA_BYTES)
    if not resp.ok:
        raise FuenteNoDisponible(f"La sala diaria de dengue no respondió: {resp.error}")
    indice = _dim_ubigeo(ctx)
    html = resp.texto()
    corte = fecha_corte(html)
    if corte:
        excels = _excels_necesarios(html)
    else:
        sala = leer_sala(ctx.cliente)
        if isinstance(sala, str):
            return _vacio(sala)
        corte = sala.corte
        excels = {ARCHIVO_DEPARTAMENTOS: sala.departamentos, ARCHIVO_DISTRITOS: sala.distritos,
                  ARCHIVO_FORMA: sala.distritos}
    avisos: list[str] = []
    tablas = _tablas_de_la_sala(excels, avisos)
    if isinstance(tablas, str):
        return _vacio(tablas)
    departamentos, distritos, forma = tablas
    if departamentos.total is None:
        return _vacio("La tabla de departamentos no trae la fila TOTAL para cuadrar; no se escribió nada")

    por_departamento = _departamentos(departamentos, indice, avisos)
    por_distrito = _distritos(distritos, indice, avisos)
    if isinstance(por_distrito, str):
        return _vacio(por_distrito)
    por_forma = _forma_clinica(forma, indice, avisos) if forma else {}
    base = {c: None for c in NUMERICAS}
    filas = [{"fecha_corte": corte["fecha"], "ubigeo": u, **base, **valores}
             for u, valores in por_departamento.items()]
    filas += [{"fecha_corte": corte["fecha"], "ubigeo": u, **base, **valores, **por_forma.get(u, {})}
              for u, valores in por_distrito.items()]
    filas.sort(key=lambda f: (len(f["ubigeo"]), f["ubigeo"]))
    return [Lote("S15", TABLA_DIARIO, CLAVE_DIARIO, filas, fecha_dato_utc=fecha_dato_utc(corte),
                 columnas_sin_comparar=(), aviso="; ".join(avisos) or None)]


# ---------------------------------------------------------------- histórico agregado
@dataclass
class Historico:
    """Casos por (anio, semana, ubigeo) y cuántas filas del CSV no entraron."""

    casos: Counter = field(default_factory=Counter)
    leidas: int = 0
    sin_ubigeo: int = 0
    descartadas: int = 0
    formato_ok: bool = False


def _url_csv_historico(cliente) -> str:
    """URL del recurso CSV del conjunto de datos abiertos (la misma ficha CKAN que usa la Fase 0)."""
    resp = pedir(cliente, DATASET_API, params={"id": DATASET_ID_DENGUE})
    if not resp.ok:
        raise FuenteNoDisponible(f"No se pudo leer la ficha del histórico de dengue: {resp.error}")
    try:
        resultado = resp.json().get("result")
        resultado = resultado[0] if isinstance(resultado, list) and resultado else resultado
        recursos = (resultado or {}).get("resources") or []
        urls = [str(r.get("url") or "").strip() for r in recursos
                if str(r.get("format") or "").lower().strip(".") == "csv" or str(r.get("url") or "").lower().endswith(".csv")]
    except (ValueError, AttributeError, TypeError) as exc:
        raise FuenteNoDisponible(f"La ficha del histórico de dengue llegó con un formato inesperado: {type(exc).__name__}") from exc
    urls = [u for u in urls if u]
    if not urls:
        raise FuenteNoDisponible("La ficha del histórico de dengue no tiene un recurso CSV")
    return urls[0]


def _abrir_csv(ruta: Path):
    """Lector CSV en flujo: detecta codificación (UTF-8 o Latin-1) y separador con el inicio del archivo."""
    with open(ruta, "rb") as f:
        inicio = f.read(65_536)
    corte = inicio.rfind(b"\n")
    muestra = inicio[:corte] if corte > 0 else inicio
    try:
        muestra.decode("utf-8-sig")
        codificacion = "utf-8-sig"
    except UnicodeDecodeError:
        codificacion = "latin-1"
    texto = muestra.decode(codificacion, errors="replace")
    try:
        separador = csv.Sniffer().sniff(texto[:20_000], delimiters=",;|\t").delimiter
    except csv.Error:
        separador = ","
    archivo = open(ruta, encoding=codificacion, errors="replace", newline="")
    return archivo, csv.reader(archivo, delimiter=separador)


def agregar_historico(ruta: Path, indice: IndiceNombres, ubigeos_distrito: frozenset[str]) -> Historico:
    """Lee el CSV por caso en flujo y devuelve solo conteos por (anio, semana, ubigeo).

    Del archivo solo se toman año, semana, ubigeo y nombres de departamento, provincia y distrito (para
    cruzar); nada más sale de cada fila. Un archivo vacío o sin esas columnas queda con `formato_ok=False`.
    """
    resultado = Historico()
    archivo, lector = _abrir_csv(ruta)
    with archivo:
        encabezado = [normalizar(c) for c in next(lector, [])]
        col = {n: encabezado.index(n) for n in ("semana", "ubigeo", "departamento", "provincia", "distrito") if n in encabezado}
        col_anio = next((encabezado.index(n) for n in ("ano", "anio", "year") if n in encabezado), None)
        con_nombres = all(n in col for n in ("departamento", "provincia", "distrito"))
        if col_anio is None or "semana" not in col or not ("ubigeo" in col or con_nombres):
            return resultado
        resultado.formato_ok = True
        por_nombre: dict[tuple, str | None] = {}

        def celda(celdas, nombre):
            i = col.get(nombre)
            return celdas[i] if i is not None and i < len(celdas) else ""

        for celdas in lector:
            if not any(c.strip() for c in celdas):
                continue
            resultado.leidas += 1
            anio = _entero(celdas[col_anio]) if col_anio < len(celdas) else None
            semana = _entero(celda(celdas, "semana"))
            if anio is None or semana is None or not (1900 <= anio <= 2100 and 1 <= semana <= 53):
                resultado.descartadas += 1
                continue
            ubigeo = None
            codigo = celda(celdas, "ubigeo").strip()
            if codigo.isdigit() and len(codigo) <= 6 and codigo.zfill(6) in ubigeos_distrito:
                ubigeo = codigo.zfill(6)
            elif con_nombres:
                nombres = (celda(celdas, "departamento"), celda(celdas, "provincia"), celda(celdas, "distrito"))
                if nombres not in por_nombre:
                    por_nombre[nombres] = indice.ubigeo(*nombres)
                ubigeo = por_nombre[nombres]
            if ubigeo is None:
                resultado.sin_ubigeo += 1
            else:
                resultado.casos[(anio, semana, ubigeo)] += 1
    # Cada fila leída quedó contada una sola vez: con ubigeo, sin ubigeo o descartada.
    cuadrar([{"casos": sum(resultado.casos.values())}, {"casos": resultado.sin_ubigeo}, {"casos": resultado.descartadas}],
            {"casos": resultado.leidas}, ("casos",))
    return resultado


def _avisos_historico(h: Historico) -> list[str]:
    avisos = []
    if h.sin_ubigeo:
        avisos.append(f"{_plural(h.sin_ubigeo, 'fila', 'filas')} sin ubigeo no se agregaron")
    if h.descartadas:
        avisos.append(f"{_plural(h.descartadas, 'fila descartada', 'filas descartadas')} por año o semana ilegibles")
    return avisos


def _pendientes(ctx: Contexto, anio: int, semanas: list[dict]) -> list[dict]:
    """Filas del año que no están en D1 o difieren de lo guardado (las ya escritas cuestan 0)."""
    guardadas = {(f["semana"], f["ubigeo"]): f["casos"] for f in ctx.d1.consultar(
        f"SELECT semana, ubigeo, casos FROM {TABLA_HIST} WHERE anio = ?", [anio]).filas}
    return [f for f in semanas if guardadas.get((f["semana"], f["ubigeo"])) != f["casos"]]


def lotes_del_historico(ctx: Contexto, h: Historico, tope: int | None = None) -> list[Lote]:
    """Lotes por año, en orden de año, con solo lo que falta escribir.

    `tope` se mide en escrituras de D1 (cada fila nueva cuesta `costo_por_fila`: la fila y su autoíndice). Al
    llegar al tope el último lote se recorta y la corrida queda con `aviso="parcial"`; la siguiente continúa.
    """
    avisos = _avisos_historico(h)
    por_anio: dict[int, list[dict]] = {}
    for (anio, semana, ubigeo), casos in sorted(h.casos.items()):
        por_anio.setdefault(anio, []).append({"anio": anio, "semana": semana, "ubigeo": ubigeo, "casos": casos})
    costo = costo_por_fila(TABLA_HIST)
    restante, parcial, lotes = tope, False, []
    for anio in sorted(por_anio):
        pendientes = _pendientes(ctx, anio, por_anio[anio])
        if restante is not None and len(pendientes) * costo > restante:
            parcial = True
            pendientes = pendientes[:restante // costo]
        if pendientes:
            lotes.append(Lote(FUENTE_HIST, TABLA_HIST, CLAVE_HIST, pendientes, columnas_sin_comparar=()))
            restante = None if restante is None else restante - len(pendientes) * costo
        if parcial:
            break
    if parcial:
        avisos.append(AVISO_PARCIAL)
    if avisos:
        if not lotes:
            lotes.append(Lote(FUENTE_HIST, TABLA_HIST, CLAVE_HIST, []))
        lotes[-1].aviso = "; ".join(avisos)
    return lotes


def extraer_hist(ctx: Contexto, tope: int | None = None) -> list[Lote]:
    """Descarga el CSV histórico, lo agrega en memoria y arma los lotes (ver `lotes_del_historico`).

    El archivo por caso solo existe en `etl/_descargas/` mientras se agrega y se borra al terminar.
    """
    indice = _dim_ubigeo(ctx)
    ubigeos = frozenset(f["ubigeo"] for f in ctx.d1.consultar("SELECT ubigeo FROM dim_ubigeo WHERE nivel = 'distrito'").filas)
    url = _url_csv_historico(ctx.cliente)
    destino = DIR_DESCARGAS / NOMBRE_DESCARGA
    try:
        resp = pedir(ctx.cliente, url, destino=destino)
        if not resp.ok:
            raise FuenteNoDisponible(f"Falló la descarga del CSV histórico de dengue: {resp.error}")
        historico = agregar_historico(destino, indice, ubigeos)
    finally:
        destino.unlink(missing_ok=True)
    if not historico.formato_ok or not historico.casos:
        aviso = "; ".join([*_avisos_historico(historico), "ninguna fila válida"]) if historico.formato_ok else \
            "El CSV histórico de dengue llegó vacío o con columnas distintas de las esperadas; no se escribió nada"
        return [Lote(FUENTE_HIST, TABLA_HIST, CLAVE_HIST, [], aviso=aviso)]
    return lotes_del_historico(ctx, historico, tope)
