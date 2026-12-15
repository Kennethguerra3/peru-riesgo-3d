"""Pruebas de S15 (dengue diario) y de la carga única `dengue_hist`. No salen a la red ni leen filas por persona."""
from __future__ import annotations

import base64
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from etl import cargas_unicas, registro, run
from etl.cargas_unicas import ejecutar_carga
from etl.common.contexto import Contexto
from etl.common.errores import DescuadreTotales
from etl.common.logs import reiniciar_cache
from etl.common.lote import Lote
from etl.load.d1 import D1Local, aplicar_esquema, upsert
from etl.sources import s15_dengue, sala_dengue_shiny
from etl.sources.s11_limites import extraer_dim_ubigeo
from etl.transform.dengue import IndiceNombres, a_ubigeo, cuadrar, limpiar_nombre

RAIZ = Path(__file__).resolve().parents[2]
FIXTURES = RAIZ / "fase0" / "tests" / "fixtures"
XLSX_DEPARTAMENTOS = (FIXTURES / "dengue_indicadores_diario.xlsx").read_bytes()
FRAGMENTO = json.loads((FIXTURES / "dengue_sala_fragmento.json").read_text(encoding="utf-8"))
AHORA = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _limpiar():
    reiniciar_cache()
    yield
    reiniciar_cache()


# ---------------------------------------------------------------- utilidades de prueba
def _xlsx(filas: list[list[str]]) -> bytes:
    """Excel mínimo de una hoja con textos en línea (lo que lee `leer_xlsx`)."""
    xml = ['<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           "<sheetData>"]
    for n, fila in enumerate(filas, 1):
        celdas = "".join(f'<c r="{chr(ord("A") + i)}{n}" t="inlineStr"><is><t>{v}</t></is></c>' for i, v in enumerate(fila))
        xml.append(f'<row r="{n}">{celdas}</row>')
    xml.append("</sheetData></worksheet>")
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", "".join(xml))
    return memoria.getvalue()


ENC_DISTRITO = ["Departamento", "Provincia", "Distrito", "Casos*", "Incidencia* x100mil", "Fallecidos*"]
DISTRITOS = [
    ["AMAZONAS", "BAGUA", "ARAMANGO", "153", "1548.43", "0"],
    ["AMAZONAS", "BAGUA", "BAGUA", "936", "3071.17", "1"],
    ["TACNA", "TACNA", "TACNA", "1", "0.4", "0"],
]
TOTAL_DISTRITO = ["TOTAL", "", "", "1090", "", "1"]
ENC_FORMA = ["Departamento", "Provincia", "Distrito", "Con signos de alarma", "Sin signos de alarma", "Grave", "Total"]
FORMAS = [
    ["AMAZONAS", "BAGUA", "ARAMANGO", "28", "125", "0", "153"],
    ["AMAZONAS", "BAGUA", "BAGUA", "311", "619", "6", "936"],
    ["TACNA", "TACNA", "TACNA", "0", "1", "0", "1"],
]
# Un archivo de defunciones (por persona) con un valor reconocible: nunca debe leerse.
XLSX_DEFUNCIONES = _xlsx([["edad", "sexo", "grupo_edad", "departamento", "provincia", "distrito", "tipo_dx", "diagnostic",
                           "fecha_def"], ["77", "F", "ADULTO MAYOR", "PIURA", "PIURA", "PIURA", "C", "A97", "2026-01-02"]])


def _html(departamentos: bytes = XLSX_DEPARTAMENTOS, distritos: list | None = None, formas: list | None = None,
          corte: str = "Acumulado al 10-12-2026&nbsp;&nbsp;Hora de corte: 08:00") -> str:
    distritos = [ENC_DISTRITO, *DISTRITOS, TOTAL_DISTRITO] if distritos is None else distritos
    formas = [ENC_FORMA, *FORMAS] if formas is None else formas
    archivos = {"indicadores_dengue_diario.xlsx": departamentos,
                "indicadores_dengue_diario_distrito.xlsx": _xlsx(distritos),
                "casos_dengue_forma_clinica.xlsx": _xlsx(formas),
                "defunciones_dengue.xlsx": XLSX_DEFUNCIONES}
    botones = "".join(
        f"<button onclick=\"fetch(&#39;data:application/vnd.ms-excel;base64,{base64.b64encode(c).decode()}&#39;)"
        f".then(r => r.blob()).then(b => {{ const a = document.createElement('a'); a.download = &#39;{n}&#39;; a.click(); }})\">"
        "Descargar</button>" for n, c in archivos.items())
    return f"<html><body><h3>{corte}</h3>{botones}</body></html>"


def _cliente_sala(cuerpo: str | bytes | None = None, estado: int = 200) -> httpx.Client:
    cuerpo = _html() if cuerpo is None else cuerpo

    def manejar(req: httpx.Request) -> httpx.Response:
        if str(req.url) == s15_dengue.SALA:
            return httpx.Response(estado, content=cuerpo.encode() if isinstance(cuerpo, str) else cuerpo)
        if str(req.url).startswith(sala_dengue_shiny.SALA_SHINY):
            return httpx.Response(200, text="<html>la sala nueva tampoco trae datos</html>")
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


@pytest.fixture(scope="module")
def dim_real() -> list[dict]:
    """`dim_ubigeo` con los límites reales del INEI versionados (se arma una sola vez)."""
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    assert run.ejecutar_grupo("carga_unica", Contexto(cliente=None, d1=d1, ahora_utc=AHORA), [("S11", extraer_dim_ubigeo)]) == 0
    return d1.consultar("SELECT * FROM dim_ubigeo").filas


def _ctx(dim: list[dict], cliente: httpx.Client | None = None, ahora: datetime = AHORA) -> Contexto:
    d1 = D1Local(":memory:")
    aplicar_esquema(d1)
    if dim:
        upsert(d1, Lote("S11", "dim_ubigeo", ["ubigeo"], dim))
    return Contexto(cliente=cliente, d1=d1, ahora_utc=ahora)


def _corrida(d1, fuente: str, grupo: str) -> dict:
    return d1.consultar("SELECT * FROM etl_runs WHERE grupo = ? AND fuente = ? ORDER BY rowid DESC", [grupo, fuente]).filas[0]


def _n(d1, tabla: str) -> int:
    return d1.consultar(f"SELECT COUNT(*) AS n FROM {tabla}").filas[0]["n"]


def _paso_diario(ctx: Contexto) -> int:
    return run.ejecutar_grupo("diario", ctx, [("S15", s15_dengue.extraer)])


# ---------------------------------------------------------------- transformaciones
def test_limpiar_nombre():
    assert limpiar_nombre("TACNA****") == "TACNA"
    assert limpiar_nombre("Huánuco ") == "HUANUCO"
    assert limpiar_nombre("  Lima   región ") == "LIMA REGION"
    assert limpiar_nombre("Ñuñoa") == "NUNOA"


def test_cuadrar_acepta_los_totales_que_coinciden():
    cuadrar([{"a": 1, "b": 2}, {"a": 3, "b": None}], {"a": 4, "b": 2}, ("a", "b"))


def test_descuadre_lanza():
    filas = [{"total_casos": 10, "fallecidos": 1}, {"total_casos": 5, "fallecidos": 0}]
    with pytest.raises(DescuadreTotales, match="total_casos"):
        cuadrar(filas, {"total_casos": 16, "fallecidos": 1}, ("total_casos", "fallecidos"))
    with pytest.raises(DescuadreTotales, match="fallecidos"):
        cuadrar(filas, {"total_casos": 15, "fallecidos": 2}, ("total_casos", "fallecidos"))


DIM = [
    {"ubigeo": "01", "nivel": "departamento", "departamento": "AMAZONAS", "provincia": None, "distrito": None},
    {"ubigeo": "15", "nivel": "departamento", "departamento": "LIMA", "provincia": None, "distrito": None},
    {"ubigeo": "0101", "nivel": "provincia", "departamento": "AMAZONAS", "provincia": "CHACHAPOYAS", "distrito": None},
    {"ubigeo": "010101", "nivel": "distrito", "departamento": "AMAZONAS", "provincia": "CHACHAPOYAS", "distrito": "CHACHAPOYAS"},
    {"ubigeo": "150101", "nivel": "distrito", "departamento": "LIMA", "provincia": "LIMA", "distrito": "LIMA"},
]


def test_a_ubigeo_por_departamento_provincia_distrito_y_sin_coincidencia():
    assert a_ubigeo("Amazonas****", None, None, DIM) == "01"
    assert a_ubigeo("AMAZONAS", "Chachapoyas", "Chachapoyas ", DIM) == "010101"
    assert a_ubigeo("AMAZONAS", "CHACHAPOYAS", None, DIM) == "0101"
    assert a_ubigeo("AMAZONAS", "CHACHAPOYAS", "OTRO", DIM) is None
    assert a_ubigeo("NO EXISTE", None, None, DIM) is None
    assert a_ubigeo("", None, None, DIM) is None


def test_a_ubigeo_las_diris_y_lima_region_cuentan_como_el_departamento_de_lima():
    for nombre in ("DIRIS LIMA CENTRO", "DIRIS LIMA SUR", "LIMA REGIÓN"):
        assert a_ubigeo(nombre, None, None, DIM) == "15"
    assert a_ubigeo("LIMA REGIÓN", "LIMA", "LIMA", DIM) == "150101"


def test_a_ubigeo_con_nombre_repetido_no_adivina_y_acepta_un_indice_ya_armado():
    repetido = [*DIM, {"ubigeo": "010102", "nivel": "distrito", "departamento": "AMAZONAS", "provincia": "CHACHAPOYAS",
                       "distrito": "CHACHAPOYAS"}]
    assert a_ubigeo("AMAZONAS", "CHACHAPOYAS", "CHACHAPOYAS", repetido) is None
    assert a_ubigeo("AMAZONAS", None, None, IndiceNombres(DIM)) == "01"


# ---------------------------------------------------------------- S15 diario
def test_el_fragmento_real_de_la_sala_tiene_las_columnas_que_lee_s15():
    cabecera = FRAGMENTO["tablas"]["indicadores_dengue_diario.xlsx"][0]
    assert {"Departamento", "Confirmados", "Probables", "Total de casos", "Total de fallecidos"} <= set(cabecera)
    assert FRAGMENTO["tablas"]["indicadores_dengue_diario_distrito.xlsx"][0][3:] == ["Casos*", "Incidencia* x100mil", "Fallecidos*"]
    assert FRAGMENTO["tablas"]["casos_dengue_forma_clinica.xlsx"][0][3:] == [
        "Con signos de alarma", "Sin signos de alarma", "Grave", "Total"]
    assert FRAGMENTO["corte"]["fecha"] == "2026-12-10"


def test_s15_carga_departamentos_y_distritos(dim_real):
    ctx = _ctx(dim_real, _cliente_sala())
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and corrida["error"] is None
    filas = {f["ubigeo"]: f for f in ctx.d1.consultar("SELECT * FROM fact_dengue_diario").filas}
    assert {f["fecha_corte"] for f in filas.values()} == {"2026-12-10"}
    assert filas["01"] == {"fecha_corte": "2026-12-10", "ubigeo": "01", "confirmados": 3575, "probables": 166,
                           "total_casos": 3741, "fallecidos": 6, "con_signos_alarma": None,
                           "sin_signos_alarma": None, "graves": None}
    assert filas["23"]["total_casos"] == 1 and filas["14"]["total_casos"] == 27037   # TACNA**** y LAMBAYEQUE
    # Lima suma las 4 DIRIS y LIMA REGIÓN.
    assert filas["15"]["total_casos"] == 3028 + 987 + 8898 + 4339 + 1043
    assert filas["15"]["confirmados"] == 1895 + 642 + 3901 + 2514 + 701
    assert filas["15"]["fallecidos"] == 1 + 1 + 8 + 2 + 3
    assert corrida["filas_leidas"] == 25 + 3 and _n(ctx.d1, "fact_dengue_diario") == 28   # 25 departamentos + 3 distritos
    # Distritos: casos y fallecidos, más la forma clínica; sin confirmados ni probables.
    assert filas["010201"] == {"fecha_corte": "2026-12-10", "ubigeo": "010201", "confirmados": None, "probables": None,
                               "total_casos": 936, "fallecidos": 1, "con_signos_alarma": 311, "sin_signos_alarma": 619,
                               "graves": 6}
    assert filas["230101"]["total_casos"] == 1


def test_s15_la_fecha_del_dato_es_el_corte_de_las_8_en_lima():
    assert s15_dengue.fecha_dato_utc({"fecha": "2026-12-10", "hora": "08:00"}) == datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    assert s15_dengue.fecha_dato_utc({"fecha": "2026-12-10", "hora": None}) == datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


def test_repetir_la_corrida_del_mismo_corte_escribe_cero_filas(dim_real):
    ctx = _ctx(dim_real, _cliente_sala())
    assert _paso_diario(ctx) == 0
    assert _corrida(ctx.d1, "S15", "diario")["filas_escritas"] == 28
    ctx.ahora_utc = AHORA + timedelta(minutes=30)
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["filas_escritas"] == 0 and corrida["estado"] == "ok" and corrida["escrituras_d1"] == 0
    assert _n(ctx.d1, "fact_dengue_diario") == 28


def test_un_corte_nuevo_agrega_filas_y_conserva_las_anteriores(dim_real):
    ctx = _ctx(dim_real, _cliente_sala())
    _paso_diario(ctx)
    ctx.cliente = _cliente_sala(_html(corte="Acumulado al 11-12-2026&nbsp;&nbsp;Hora de corte: 08:00"))
    ctx.ahora_utc = AHORA + timedelta(days=1)
    assert _paso_diario(ctx) == 0
    assert _n(ctx.d1, "fact_dengue_diario") == 56
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'S15'").filas[0]
    assert salud["fecha_ultimo_dato_utc"] == "2026-12-11T13:00:00Z" and salud["desactualizada"] == 0


def test_no_lee_defunciones(dim_real, monkeypatch):
    leidos: list[bytes] = []
    original = s15_dengue.leer_xlsx

    def espia(contenido: bytes):
        leidos.append(contenido)
        return original(contenido)
    monkeypatch.setattr(s15_dengue, "leer_xlsx", espia)
    ctx = _ctx(dim_real, _cliente_sala())
    assert _paso_diario(ctx) == 0
    assert leidos and XLSX_DEFUNCIONES not in leidos
    assert len(leidos) == 3   # departamentos, distritos y forma clínica


def test_ni_siquiera_decodifica_defunciones(dim_real, monkeypatch):
    """El contenido base64 de `defunciones_dengue.xlsx` (una fila por persona) no se decodifica ni se guarda."""
    decodificados: list[bytes] = []
    original = base64.b64decode

    def espia(*args, **kwargs):
        salida = original(*args, **kwargs)
        decodificados.append(salida)
        return salida
    monkeypatch.setattr(base64, "b64decode", espia)
    ctx = _ctx(dim_real, _cliente_sala())
    assert _paso_diario(ctx) == 0
    assert len(decodificados) == 3 and XLSX_DEFUNCIONES not in decodificados


def test_descuadre_de_totales_no_escribe_nada_y_deja_el_paso_en_rojo(dim_real):
    filas = [list(f) for f in s15_dengue.leer_xlsx(XLSX_DEPARTAMENTOS)]
    filas[1][4] = "3742"   # AMAZONAS: total de casos 3741 -> 3742
    ctx = _ctx(dim_real, _cliente_sala(_html(departamentos=_xlsx(filas))))
    assert _paso_diario(ctx) == 1
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "descuadre" and "total_casos" in corrida["error"]
    assert _n(ctx.d1, "fact_dengue_diario") == 0
    assert ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'S15'").filas[0]["ultimo_exito_utc"] is None


def test_filas_sin_ubigeo_se_cuentan_y_no_se_cargan_con_advertencia_si_pasan_del_1_por_ciento(dim_real):
    distritos = [ENC_DISTRITO, *DISTRITOS, ["AMAZONAS", "BAGUA", "DISTRITO INVENTADO", "90", "1", "0"], ["TOTAL", "", "", "1180", "", "1"]]
    ctx = _ctx(dim_real, _cliente_sala(_html(distritos=distritos)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and corrida["filas_escritas"] == 28
    assert "1 fila sin ubigeo" in corrida["error"] and "90 casos" in corrida["error"] and "ADVERTENCIA" in corrida["error"]
    assert "INVENTADO" not in corrida["error"]


def test_filas_sin_ubigeo_bajo_el_1_por_ciento_se_cuentan_sin_advertencia(dim_real):
    distritos = [ENC_DISTRITO, *DISTRITOS, ["AMAZONAS", "BAGUA", "DISTRITO INVENTADO", "5", "1", "0"], ["TOTAL", "", "", "1095", "", "1"]]
    ctx = _ctx(dim_real, _cliente_sala(_html(distritos=distritos)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and "1 fila sin ubigeo" in corrida["error"] and "ADVERTENCIA" not in corrida["error"]


def test_sin_forma_clinica_los_distritos_quedan_con_esas_columnas_vacias_y_se_avisa(dim_real):
    ctx = _ctx(dim_real, _cliente_sala(_html(formas=[["Departamento", "Provincia", "Distrito"]])))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and "forma clínica" in corrida["error"]
    fila = ctx.d1.consultar("SELECT * FROM fact_dengue_diario WHERE ubigeo = '010201'").filas[0]
    assert fila["total_casos"] == 936 and fila["con_signos_alarma"] is None and fila["graves"] is None


@pytest.mark.parametrize("cuerpo", [
    b"",
    "<html><body>Acumulado al 10-12-2026 Hora de corte: 08:00</body></html>",             # sin Excel
    _html(corte="Sin fecha de corte"),                                                      # sin fecha
])
def test_sala_vacia_o_cambiada_deja_cero_filas_sin_datos_y_no_borra_lo_anterior(dim_real, cuerpo):
    ctx = _ctx(dim_real, _cliente_sala())
    _paso_diario(ctx)
    ctx.cliente = _cliente_sala(cuerpo)
    ctx.ahora_utc = AHORA + timedelta(days=1)
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "sin_datos" and corrida["filas_leidas"] == 0 and corrida["error"]
    assert _n(ctx.d1, "fact_dengue_diario") == 28


def test_columnas_de_departamento_cambiadas_dejan_sin_datos(dim_real):
    filas = [list(f) for f in s15_dengue.leer_xlsx(XLSX_DEPARTAMENTOS)]
    filas[0][2] = "Positivos"   # ya no existe "Confirmados"
    ctx = _ctx(dim_real, _cliente_sala(_html(departamentos=_xlsx(filas))))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "sin_datos" and "confirmados" in corrida["error"]
    assert _n(ctx.d1, "fact_dengue_diario") == 0


def test_sala_caida_es_fallo_de_fuente_sin_escribir(dim_real):
    ctx = _ctx(dim_real, _cliente_sala(estado=404))
    assert _paso_diario(ctx) == 0
    assert _corrida(ctx.d1, "S15", "diario")["estado"] == "fallo_fuente"
    assert _n(ctx.d1, "fact_dengue_diario") == 0


# ---------------------------------------------------------------- sala nueva (Shiny)
REDIRECCION = '<html><script>window.location.replace("https://app7.dge.gob.pe/maps2/shiny_sala_diaria_web/?enf=dengue");</script></html>'
NOTA = "Fuente: CDC - MINSA.\n(*) Hasta el 14 de diciembre del 2026  Hora de corte: 08:00\n** Se consideran casos"
ENC_DEP_SHINY = ["N°", "DIRIS/GERESA/DIRESA", "Confirmados", "Probables", "Total de casos", "%", "Incidencia x 100 mil",
                 "En investigación", "Relacionados a dengue", "Total de fallecidos", "% de fallecidos", "Letalidad (%)"]
DEP_SHINY = [
    ["1", "AMAZONAS****", "1000", "98", "1098", "99.9", "1", "0", "1", "1", "100", "0.09"],
    ["2", "TACNA****", "0", "2", "2", "0.1", "0.49", "0", "0", "0", "0", "0"],
    ["3", "TOTAL", "1000", "100", "1100", "100", "1", "0", "1", "1", "100", "0.09"],
]
ENC_DIS_SHINY = ["Departamento", "Provincia", "Distrito", "Sin signos de alarma", "Con signos de alarma", "Grave", "Casos**",
                 "Incidencia** x100mil", "Fallecidos***", "Letalidad*** (%)"]
DIS_SHINY = [
    ["AMAZONAS", "BAGUA", "ARAMANGO", "128", "28", "0", "156", "1578.79", "0", "0"],
    ["AMAZONAS", "BAGUA", "BAGUA", "624", "312", "6", "942", "3090.86", "1", "0.11"],
    ["TACNA", "TACNA", "TACNA", "2", "0", "0", "2", "0.49", "0", "0"],
]


def _cliente_shiny(tramas: list[str] | None = None, estado: int = 200, pedidas: list | None = None, **cambios) -> httpx.Client:
    """Sala antigua que redirige y sala nueva por SockJS (`xhr`). `cambios` reemplaza valores de las salidas."""
    ruta = "session/ab12/download/{}?w="
    valores = {"tab-dl_tbl_dep": ruta.format("tab-dl_tbl_dep"), "tab-dl_tbl_dis": ruta.format("tab-dl_tbl_dis"),
               "tab-foot_tbl_dep": NOTA, "tab-foot_tbl_dis": NOTA, "tab-ctx_enf": "Dengue", "tab-ctx_ambito": "Perú"}
    valores.update({k.replace("__", "-"): v for k, v in cambios.items()})
    valores = {k: v for k, v in valores.items() if v is not None}
    primera = {k: v for k, v in valores.items() if "dis" in k}
    resto = {k: v for k, v in valores.items() if k not in primera}
    if tramas is None:
        tramas = ["o", "h", "a" + json.dumps(['0#0|m|{"busy":"busy"}', "1#0|m|" + json.dumps({"values": primera})]),
                  "a" + json.dumps(["2#0|m|" + json.dumps({"values": resto})]), 'c[3000,"Go away!"]']
    cola = iter(tramas)
    excels = {"tab-dl_tbl_dep": _xlsx([ENC_DEP_SHINY, *DEP_SHINY]), "tab-dl_tbl_dis": _xlsx([ENC_DIS_SHINY, *DIS_SHINY])}

    def manejar(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if pedidas is not None:
            pedidas.append((req.method, url, req.content.decode()))
        if url == s15_dengue.SALA:
            return httpx.Response(200, text=REDIRECCION)
        assert url.startswith(sala_dengue_shiny.SALA_SHINY)
        if estado != 200:
            return httpx.Response(estado)
        if url.endswith("/xhr_send"):
            return httpx.Response(204)
        if url.endswith("/xhr"):
            return httpx.Response(200, text=next(cola) + "\n")
        return httpx.Response(200, content=next(c for b, c in excels.items() if b in url))
    return httpx.Client(transport=httpx.MockTransport(manejar))


def test_sala_nueva_carga_departamentos_distritos_y_forma_clinica(dim_real):
    pedidas: list = []
    ctx = _ctx(dim_real, _cliente_shiny(pedidas=pedidas))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and corrida["filas_escritas"] == 5
    filas = {f["ubigeo"]: f for f in ctx.d1.consultar("SELECT * FROM fact_dengue_diario").filas}
    assert {f["fecha_corte"] for f in filas.values()} == {"2026-12-14"}
    assert (filas["01"]["confirmados"], filas["01"]["probables"], filas["01"]["total_casos"], filas["01"]["fallecidos"]) == (1000, 98, 1098, 1)
    bagua = filas["010201"]
    assert (bagua["total_casos"], bagua["sin_signos_alarma"], bagua["con_signos_alarma"], bagua["graves"], bagua["fallecidos"]) == (942, 624, 312, 6, 1)
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'S15'").filas[0]
    assert salud["fecha_ultimo_dato_utc"] == "2026-12-14T13:00:00Z"
    # Solo se piden los dos botones agregados y se declara dengue, todo el país.
    descargas = [u for m, u, _ in pedidas if "/download/" in u]
    assert len(descargas) == 2 and all("dl_tbl_dep" in u or "dl_tbl_dis" in u for u in descargas)
    envios = [c for _, u, c in pedidas if u.endswith("/xhr_send")]
    assert json.loads(envios[0]) == ["0#0|o|"] and json.loads(envios[1])[0].startswith("1#0|m|")
    inicio = json.loads(json.loads(envios[1])[0].split("|m|", 1)[1])
    assert inicio["data"]["tab-sel_enf"] == "DENGUE" and inicio["data"]["tab-sel_dep"] == "TODOS"


@pytest.mark.parametrize("cambios", [
    {"tab__foot_tbl_dis": NOTA.replace("14 de", "13 de")},     # cortes distintos
    {"tab__foot_tbl_dep": "Sin fecha", "tab__foot_tbl_dis": "Sin fecha"},
    {"tab__ctx_enf": "Leptospirosis"},
    {"tab__ctx_ambito": "Loreto"},
    {"tab__dl_tbl_dep": "https://otro.sitio/archivo.xlsx"},
    {"tab__dl_tbl_dep": "session/ab12/download/tab-dl_def_sem?w="},
    {"tab__foot_tbl_dep": None},                               # falta una salida y la sala cierra
    {"tramas": ["<html>mantenimiento</html>"]},
    {"tramas": ["o", "a[no es json"]},
])
def test_sala_nueva_incompleta_o_cambiada_no_escribe_nada(dim_real, cambios):
    ctx = _ctx(dim_real, _cliente_shiny(**cambios))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "sin_datos" and "no se escribió nada" in corrida["error"]
    assert _n(ctx.d1, "fact_dengue_diario") == 0


def test_sala_nueva_caida_es_fallo_de_fuente(dim_real):
    ctx = _ctx(dim_real, _cliente_shiny(estado=503))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "fallo_fuente" and "503" in corrida["error"]


@pytest.mark.parametrize("nota, esperado", [
    ("Hasta el 1 de setiembre de 2027", {"fecha": "2027-09-01", "hora": None}),
    ("Hasta el 05 de Enero del 2027  Hora de corte: 08:00", {"fecha": "2027-01-05", "hora": "08:00"}),
    ("Hasta el 5 de brumario del 2027", None),
    ("", None),
])
def test_corte_de_la_nota(nota, esperado):
    assert sala_dengue_shiny.corte_de_la_nota(nota) == esperado


def test_sin_dim_ubigeo_es_fallo_de_fuente_sin_escribir():
    ctx = _ctx([], _cliente_sala())
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "fallo_fuente" and "dim_ubigeo" in corrida["error"]


def test_s15_esta_en_el_grupo_diario():
    assert ("S15", s15_dengue.extraer) in run.GRUPOS["diario"]


# ---------------------------------------------------------------- histórico agregado
URL_CSV = "https://www.datosabiertos.gob.pe/archivo/dengue-historico.csv"
# Sentinelas de datos por persona: no deben aparecer en D1, en etl_runs ni en la salida.
EDAD, SEXO, DIAG = "EDAD-SENTINELA-77", "SEXO-SENTINELA-F", "DIAG-SENTINELA"
DIM_HIST = [
    {"ubigeo": "01", "nivel": "departamento", "departamento": "AMAZONAS", "provincia": None, "distrito": None},
    {"ubigeo": "0101", "nivel": "provincia", "departamento": "AMAZONAS", "provincia": "CHACHAPOYAS", "distrito": None},
    {"ubigeo": "010101", "nivel": "distrito", "departamento": "AMAZONAS", "provincia": "CHACHAPOYAS", "distrito": "CHACHAPOYAS"},
    {"ubigeo": "0102", "nivel": "provincia", "departamento": "AMAZONAS", "provincia": "BAGUA", "distrito": None},
    {"ubigeo": "010201", "nivel": "distrito", "departamento": "AMAZONAS", "provincia": "BAGUA", "distrito": "BAGUA"},
]
ENC_HIST = "ano;semana;departamento;provincia;distrito;ubigeo;edad;sexo;diagnostic"


def _csv_hist(anios=(2001, 2002, 2003), semanas=(1, 2), extra: list[str] | None = None, encabezado: str = ENC_HIST) -> bytes:
    """Un caso por fila: por año y semana, 2 casos en Chachapoyas y 1 en Bagua (2 grupos y 3 filas)."""
    lineas = [encabezado]
    for a in anios:
        for s in semanas:
            for ubigeo, dist, prov in (("010101", "CHACHAPOYAS", "CHACHAPOYAS"), ("010101", "CHACHAPOYAS", "CHACHAPOYAS"),
                                       ("010201", "BAGUA", "BAGUA")):
                lineas.append(f"{a};{s};AMAZONAS;{prov};{dist};{ubigeo};{EDAD};{SEXO};{DIAG}")
    return ("\n".join([*lineas, *(extra or [])]) + "\n").encode("utf-8")


def _cliente_hist(csv: bytes | None, ckan: int = 200, descarga: int = 200) -> httpx.Client:
    cuerpo = _csv_hist() if csv is None else csv

    def manejar(req: httpx.Request) -> httpx.Response:
        if str(req.url).startswith(s15_dengue.DATASET_API):
            recursos = [{"id": "r1", "format": "PDF", "url": "https://www.datosabiertos.gob.pe/archivo/nota.pdf"},
                        {"id": "r2", "format": "CSV", "url": URL_CSV}]
            return httpx.Response(ckan, json={"result": {"license_title": "ODC-BY", "resources": recursos}})
        if str(req.url) == URL_CSV:
            return httpx.Response(descarga, content=cuerpo)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(manejar))


@pytest.fixture
def descargas(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(s15_dengue, "DIR_DESCARGAS", tmp_path / "descargas")
    return tmp_path / "descargas"


def _ctx_hist(csv: bytes | None = None, **kw) -> Contexto:
    return _ctx(DIM_HIST, _cliente_hist(csv, **kw), ahora=datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc))


def _carga_hist(ctx: Contexto) -> int:
    return ejecutar_carga("dengue_hist", ctx)


def test_dengue_hist_es_una_carga_unica_que_no_vence():
    assert "dengue_hist" in cargas_unicas.CARGAS
    assert "dengue_hist" in registro.SIN_VENCIMIENTO and "S3" in registro.SIN_VENCIMIENTO
    flujo = (RAIZ / ".github" / "workflows" / "etl-carga-unica.yml").read_text(encoding="utf-8")
    assert "- dengue_hist" in flujo
    assert cargas_unicas.MAX_ESCRITURAS_CORRIDA == 80_000


def test_hist_agrega_por_anio_semana_y_ubigeo_y_solo_guarda_conteos(descargas):
    ctx = _ctx_hist()
    assert _carga_hist(ctx) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_dengue_semanal_hist ORDER BY anio, semana, ubigeo").filas
    assert len(filas) == 12
    assert filas[0] == {"anio": 2001, "semana": 1, "ubigeo": "010101", "casos": 2}
    assert filas[1] == {"anio": 2001, "semana": 1, "ubigeo": "010201", "casos": 1}
    corrida = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert corrida["estado"] == "ok" and corrida["error"] is None and corrida["filas_escritas"] == 12
    assert corrida["filas_leidas"] == 12 and corrida["escrituras_d1"] == 24   # PK compuesta: 2 escrituras por fila
    salud = ctx.d1.consultar("SELECT * FROM source_health WHERE fuente = 'dengue_hist'").filas[0]
    assert salud["desactualizada"] == 0 and salud["ultimo_exito_utc"] is not None


def test_hist_no_guarda_ni_registra_ningun_campo_por_persona_y_borra_la_descarga(descargas, capsys):
    ctx = _ctx_hist(_csv_hist(extra=[f"2001;1;AMAZONAS;BAGUA;BAGUA;000000;{EDAD};{SEXO};{DIAG}"]))
    assert _carga_hist(ctx) == 0
    volcado = json.dumps({t: ctx.d1.consultar(f"SELECT * FROM {t}").filas for t in
                          ("fact_dengue_semanal_hist", "etl_runs", "source_health", "fact_dengue_diario")})
    salida = capsys.readouterr()
    for sentinela in (EDAD, SEXO, DIAG):
        assert sentinela not in volcado and sentinela not in salida.out and sentinela not in salida.err
    assert [c["name"] for c in ctx.d1.consultar("PRAGMA table_info(fact_dengue_semanal_hist)").filas] == [
        "anio", "semana", "ubigeo", "casos"]
    assert not any(descargas.glob("*"))   # el CSV por caso no queda en disco


def test_hist_tope_de_escrituras(descargas, monkeypatch):
    monkeypatch.setattr(cargas_unicas, "MAX_ESCRITURAS_CORRIDA", 20)
    ctx = _ctx_hist()
    assert _carga_hist(ctx) == 0
    primera = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert primera["error"] == "parcial" and primera["estado"] == "ok"
    assert primera["filas_escritas"] == 10 and primera["escrituras_d1"] == 20
    anios = [f["anio"] for f in ctx.d1.consultar("SELECT anio FROM fact_dengue_semanal_hist ORDER BY rowid").filas]
    assert anios == sorted(anios) and anios.count(2001) == 4 and anios.count(2002) == 4 and anios.count(2003) == 2

    ctx.ahora_utc += timedelta(days=1)
    assert _carga_hist(ctx) == 0
    segunda = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert segunda["error"] is None and segunda["filas_escritas"] == 2 and segunda["escrituras_d1"] == 4   # sin repetir filas
    assert _n(ctx.d1, "fact_dengue_semanal_hist") == 12
    assert ctx.d1.consultar("SELECT SUM(casos) AS n FROM fact_dengue_semanal_hist").filas[0]["n"] == 18   # 3 casos x 6

    ctx.ahora_utc += timedelta(days=1)
    assert _carga_hist(ctx) == 0
    assert _corrida(ctx.d1, "dengue_hist", "carga_unica")["filas_escritas"] == 0


def test_hist_usa_el_menor_entre_el_tope_de_la_corrida_y_el_cupo_del_dia(descargas):
    ctx = _ctx_hist()
    ctx.d1.consultar("INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, escrituras_d1) VALUES"
                     " ('gasto', 'diario', 'S6', '2026-12-11T10:00:00Z', 89990)")   # quedan 10 escrituras
    assert _carga_hist(ctx) == 0
    corrida = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert corrida["error"] == "parcial" and corrida["filas_escritas"] == 5 and corrida["escrituras_d1"] == 10


def test_hist_sin_cupo_no_escribe_y_avisa_parcial(descargas):
    ctx = _ctx_hist()
    ctx.d1.consultar("INSERT INTO etl_runs (run_id, grupo, fuente, inicio_utc, escrituras_d1) VALUES"
                     " ('gasto', 'diario', 'S6', '2026-12-11T10:00:00Z', 95000)")
    assert _carga_hist(ctx) == 0
    corrida = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert corrida["filas_escritas"] == 0 and corrida["error"] == "parcial" and _n(ctx.d1, "fact_dengue_semanal_hist") == 0


def test_hist_con_cupo_exacto_no_marca_parcial(descargas, monkeypatch):
    monkeypatch.setattr(cargas_unicas, "MAX_ESCRITURAS_CORRIDA", 24)
    ctx = _ctx_hist()
    assert _carga_hist(ctx) == 0
    assert _corrida(ctx.d1, "dengue_hist", "carga_unica")["error"] is None and _n(ctx.d1, "fact_dengue_semanal_hist") == 12


def test_hist_sin_columna_ubigeo_cruza_por_nombre_y_cuenta_las_filas_sin_ubigeo(descargas):
    encabezado = "anio;semana;departamento;provincia;distrito;edad"
    lineas = [encabezado, f"2001;1;Amazonas;Chachapoyas;Chachapoyas;{EDAD}", f"2001;1;AMAZONAS;BAGUA;BAGUA ;{EDAD}",
              f"2001;1;AMAZONAS;BAGUA;NO EXISTE;{EDAD}", f"2001;1;AMAZONAS;BAGUA;NO EXISTE;{EDAD}",
              f"2001;99;AMAZONAS;BAGUA;BAGUA;{EDAD}", f"x;1;AMAZONAS;BAGUA;BAGUA;{EDAD}"]
    ctx = _ctx_hist(("\n".join(lineas) + "\n").encode())
    assert _carga_hist(ctx) == 0
    filas = ctx.d1.consultar("SELECT * FROM fact_dengue_semanal_hist ORDER BY ubigeo").filas
    assert [(f["ubigeo"], f["casos"]) for f in filas] == [("010101", 1), ("010201", 1)]
    corrida = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert corrida["estado"] == "ok"
    assert "2 filas sin ubigeo" in corrida["error"] and "2 filas descartadas" in corrida["error"]
    assert EDAD not in corrida["error"] and "NO EXISTE" not in corrida["error"]


def test_hist_acepta_el_ubigeo_sin_cero_inicial(descargas):
    csv = b"ano;semana;ubigeo\n2001;1;10101\n2001;1;10101\n"
    ctx = _ctx_hist(csv)
    assert _carga_hist(ctx) == 0
    assert ctx.d1.consultar("SELECT ubigeo, casos FROM fact_dengue_semanal_hist").filas == [{"ubigeo": "010101", "casos": 2}]


@pytest.mark.parametrize("csv", [b"", b"ano;semana;edad\n2001;1;5\n", _csv_hist().replace(b"semana", b"sem")])
def test_hist_vacio_o_con_columnas_cambiadas_deja_cero_filas_sin_datos(descargas, csv):
    ctx = _ctx_hist(csv)
    assert _carga_hist(ctx) == 0
    corrida = _corrida(ctx.d1, "dengue_hist", "carga_unica")
    assert corrida["estado"] == "sin_datos" and corrida["filas_leidas"] == 0 and corrida["error"]
    assert _n(ctx.d1, "fact_dengue_semanal_hist") == 0


def test_hist_caido_es_fallo_de_fuente(descargas):
    for kw in ({"ckan": 404}, {"descarga": 404}):
        ctx = _ctx_hist(**kw)
        assert _carga_hist(ctx) == 0
        assert _corrida(ctx.d1, "dengue_hist", "carga_unica")["estado"] == "fallo_fuente"
        assert _n(ctx.d1, "fact_dengue_semanal_hist") == 0


def test_hist_sin_dim_ubigeo_es_fallo_de_fuente(descargas):
    ctx = _ctx([], _cliente_hist(None), ahora=datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc))
    assert _carga_hist(ctx) == 0
    assert _corrida(ctx.d1, "dengue_hist", "carga_unica")["estado"] == "fallo_fuente"


def test_hist_lee_latin1_y_coma(descargas):
    csv = "ANO,SEMANA,DEPARTAMENTO,PROVINCIA,DISTRITO\n2001,1,AMAZONAS,CHACHAPOYAS,CHACHAPOYAS\n".encode("latin-1")
    ctx = _ctx_hist(csv)
    assert _carga_hist(ctx) == 0
    assert ctx.d1.consultar("SELECT ubigeo, casos FROM fact_dengue_semanal_hist").filas == [{"ubigeo": "010101", "casos": 1}]


# ---------------------------------------------------------------- celdas ilegibles y total 0
def test_sumar_ignora_los_nulos_y_deja_none_si_todos_son_nulos():
    suma, ilegibles = s15_dengue._sumar([{"a": 1, "b": None}, {"a": None, "b": None}, {"a": 4, "b": None}], ("a", "b"))
    assert suma == {"a": 5, "b": None} and ilegibles == 4


@pytest.mark.parametrize("celda", ["", "-", "s/d", "1.5"])
def test_una_celda_ilegible_de_distrito_queda_vacia_y_se_avisa(dim_real, celda):
    distritos = [ENC_DISTRITO, ["AMAZONAS", "BAGUA", "ARAMANGO", "153", "1548.43", celda], DISTRITOS[1], DISTRITOS[2], TOTAL_DISTRITO]
    ctx = _ctx(dim_real, _cliente_sala(_html(distritos=distritos)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "ok" and "1 celda ilegible" in corrida["error"] and "distritos" in corrida["error"]
    fila = ctx.d1.consultar("SELECT * FROM fact_dengue_diario WHERE ubigeo = '010202'").filas[0]
    assert fila["total_casos"] == 153 and fila["fallecidos"] is None   # no se publica un 0 inventado
    assert ctx.d1.consultar("SELECT * FROM fact_dengue_diario WHERE ubigeo = '010201'").filas[0]["fallecidos"] == 1


def test_distritos_sin_total_y_con_celda_ilegible_no_se_escriben(dim_real):
    distritos = [ENC_DISTRITO, ["AMAZONAS", "BAGUA", "ARAMANGO", "s/d", "1548.43", "0"], DISTRITOS[1], DISTRITOS[2]]
    ctx = _ctx(dim_real, _cliente_sala(_html(distritos=distritos)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert corrida["estado"] == "sin_datos" and "ilegible" in corrida["error"] and "TOTAL" in corrida["error"]
    assert _n(ctx.d1, "fact_dengue_diario") == 0


def test_una_celda_ilegible_de_forma_clinica_queda_vacia_y_se_avisa(dim_real):
    formas = [ENC_FORMA, FORMAS[0], ["AMAZONAS", "BAGUA", "BAGUA", "311", "619", "1.5", "936"], FORMAS[2]]
    ctx = _ctx(dim_real, _cliente_sala(_html(formas=formas)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert "1 celda ilegible" in corrida["error"] and "forma clínica" in corrida["error"]
    fila = ctx.d1.consultar("SELECT * FROM fact_dengue_diario WHERE ubigeo = '010201'").filas[0]
    assert fila["con_signos_alarma"] == 311 and fila["graves"] is None


def test_total_cero_no_dispara_la_advertencia(dim_real):
    distritos = [ENC_DISTRITO, ["AMAZONAS", "BAGUA", "DISTRITO INVENTADO", "0", "0", "0"], ["TOTAL", "", "", "0", "", "0"]]
    ctx = _ctx(dim_real, _cliente_sala(_html(distritos=distritos)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert "1 fila sin ubigeo" in corrida["error"] and "ADVERTENCIA" not in corrida["error"]
    assert "ADVERTENCIA" not in s15_dengue._aviso_sin_ubigeo("la tabla", [{"total_casos": 0}], 0)


def test_forma_clinica_con_celdas_legibles_e_ilegibles_no_publica_la_suma_parcial(dim_real):
    """Dos filas del mismo distrito: si una celda del grupo es ilegible, el valor de esa columna queda vacío."""
    formas = [ENC_FORMA, FORMAS[0], ["AMAZONAS", "BAGUA", "BAGUA", "300", "600", "1.5", "900"],
              ["AMAZONAS", "BAGUA", "BAGUA", "11", "19", "6", "36"], FORMAS[2]]
    ctx = _ctx(dim_real, _cliente_sala(_html(formas=formas)))
    assert _paso_diario(ctx) == 0
    corrida = _corrida(ctx.d1, "S15", "diario")
    assert "1 celda ilegible" in corrida["error"] and "forma clínica" in corrida["error"]
    fila = ctx.d1.consultar("SELECT * FROM fact_dengue_diario WHERE ubigeo = '010201'").filas[0]
    assert (fila["con_signos_alarma"], fila["sin_signos_alarma"]) == (311, 619)   # grupos completos: se suman
    assert fila["graves"] is None   # no se publica 6 como si fuera el total


def test_sumar_estricto_deja_none_si_alguna_celda_del_grupo_es_ilegible():
    filas = [{"a": 1, "b": 2}, {"a": None, "b": 3}]
    assert s15_dengue._sumar(filas, ("a", "b"), estricto=True) == ({"a": None, "b": 5}, 1)
    assert s15_dengue._sumar(filas, ("a", "b")) == ({"a": 1, "b": 5}, 1)