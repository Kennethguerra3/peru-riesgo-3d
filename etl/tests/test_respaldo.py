"""Pruebas del respaldo de D1 con un cliente HTTP simulado (sin red)."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone

import httpx
import pytest

from etl import respaldo

AHORA = datetime(2026, 12, 11, 6, 23, 5, tzinfo=timezone.utc)
CUENTA, BASE, TOKEN = "cuenta-falsa", "base-falsa", "token-falso-123"
URL_EXPORT = f"https://api.cloudflare.com/client/v4/accounts/{CUENTA}/d1/database/{BASE}/export"
URL_FIRMADA = "https://descargas.ejemplo/respaldo.sql?firma=abc"
SQL = "PRAGMA defer_foreign_keys=TRUE;\nCREATE TABLE t (a INTEGER);\nINSERT INTO t VALUES(1);\n"


class Reloj:
    """Reloj y espera falsos: cada espera adelanta el reloj."""

    def __init__(self):
        self.t = 0.0
        self.esperas: list[float] = []

    def __call__(self) -> float:
        return self.t

    def esperar(self, segundos: float) -> None:
        self.esperas.append(segundos)
        self.t += segundos


def _cliente(respuestas_export, pedidos, sql=SQL):
    """`respuestas_export`: lista de (código HTTP, JSON) que devuelve el endpoint de exportación en orden."""
    pendientes = list(respuestas_export)

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        if request.method == "POST" and str(request.url) == URL_EXPORT:
            codigo, cuerpo = pendientes.pop(0) if len(pendientes) > 1 else pendientes[0]
            return httpx.Response(codigo, json=cuerpo)
        if request.method == "GET" and str(request.url) == URL_FIRMADA:
            return httpx.Response(200, content=sql.encode("utf-8"))
        return httpx.Response(404, json={"success": False})

    return httpx.Client(transport=httpx.MockTransport(handler))


def _activo():
    return 202, {"success": True, "errors": [], "messages": [],
                 "result": {"at_bookmark": "marca-1", "status": "active", "type": "export", "messages": ["Generando"]}}


def _completo(anidado=True):
    datos = {"filename": "base-falsa.sql", "signed_url": URL_FIRMADA}
    resultado = {"at_bookmark": "marca-1", "status": "complete", "type": "export", "success": True}
    resultado.update({"result": datos} if anidado else datos)
    return 200, {"success": True, "errors": [], "messages": [], "result": resultado}


def _exportar(cliente, carpeta, reloj):
    return respaldo.exportar(cliente, CUENTA, BASE, TOKEN, carpeta, ahora=AHORA, espera=reloj.esperar, reloj=reloj)


def test_sondea_hasta_complete_y_guarda_el_sql_comprimido(tmp_path):
    pedidos: list[httpx.Request] = []
    reloj = Reloj()
    cliente = _cliente([_activo(), _activo(), _completo()], pedidos)
    ruta = _exportar(cliente, tmp_path / "respaldo", reloj)
    assert ruta.parent == tmp_path / "respaldo" and ruta.name.endswith(".sql.gz")
    assert gzip.decompress(ruta.read_bytes()).decode("utf-8") == SQL
    posts = [p for p in pedidos if p.method == "POST"]
    assert len(posts) == 3
    cuerpos = [json.loads(p.content) for p in posts]
    assert cuerpos[0] == {"output_format": "polling"}
    assert cuerpos[1] == cuerpos[2] == {"output_format": "polling", "current_bookmark": "marca-1"}
    assert all(p.headers["Authorization"] == f"Bearer {TOKEN}" for p in posts)
    (descarga,) = [p for p in pedidos if p.method == "GET"]
    assert "Authorization" not in descarga.headers   # la URL firmada no recibe el token
    assert len(reloj.esperas) == 2
    assert list((tmp_path / "respaldo").iterdir()) == [ruta]   # sin archivos parciales


def test_acepta_signed_url_en_el_primer_nivel_del_resultado(tmp_path):
    ruta = _exportar(_cliente([_activo(), _completo(anidado=False)], []), tmp_path, Reloj())
    assert gzip.decompress(ruta.read_bytes()).decode("utf-8") == SQL


def test_error_de_la_exportacion_da_un_mensaje_claro(tmp_path):
    error = (200, {"success": True, "result": {"at_bookmark": "marca-1", "status": "error",
                                               "error": "Export failed: database too large"}})
    with pytest.raises(respaldo.ErrorRespaldo, match="La exportación de D1 falló: Export failed: database too large"):
        _exportar(_cliente([_activo(), error], []), tmp_path, Reloj())
    assert list(tmp_path.iterdir()) == []


def test_corta_a_los_10_minutos(tmp_path):
    reloj = Reloj()
    with pytest.raises(respaldo.ErrorRespaldo, match="10 minutos"):
        _exportar(_cliente([_activo()], []), tmp_path, reloj)
    assert reloj.t <= respaldo.TOPE_SEGUNDOS + respaldo.INTERVALO_SEGUNDOS
    assert reloj.t >= respaldo.TOPE_SEGUNDOS
    assert respaldo.TOPE_SEGUNDOS == 600


@pytest.mark.parametrize("codigo", [401, 403])
def test_sin_permiso_dice_que_permiso_falta(tmp_path, codigo):
    negado = (codigo, {"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]})
    with pytest.raises(respaldo.ErrorPermiso) as info:
        _exportar(_cliente([negado], []), tmp_path, Reloj())
    mensaje = str(info.value)
    assert "D1" in mensaje and "Edit" in mensaje and "CLOUDFLARE_API_TOKEN" in mensaje
    assert TOKEN not in mensaje


def test_otro_error_de_la_api_no_muestra_el_token(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", TOKEN)
    caido = (500, {"success": False, "errors": [{"code": 7500, "message": f"falla interna {TOKEN}"}]})
    with pytest.raises(respaldo.ErrorRespaldo) as info:
        _exportar(_cliente([caido], []), tmp_path, Reloj())
    assert TOKEN not in str(info.value) and "HTTP 500" in str(info.value)


def test_falla_la_descarga(tmp_path):
    def handler(request):
        if request.method == "POST":
            codigo, cuerpo = _completo()
            return httpx.Response(codigo, json=cuerpo)
        return httpx.Response(403, text="Request has expired")

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(respaldo.ErrorRespaldo, match="descargar"):
        _exportar(cliente, tmp_path, Reloj())
    assert list(tmp_path.iterdir()) == []


def test_main_sin_variables_sale_con_2(tmp_path, monkeypatch):
    monkeypatch.setattr(respaldo, "secreto", lambda nombre: None)
    assert respaldo.main(["--carpeta", str(tmp_path)]) == 2


def test_main_con_permiso_faltante_sale_con_1_y_lo_explica(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(respaldo, "secreto", lambda nombre: None if nombre == "DATABASE_URL" else f"valor-{nombre}")
    negado = httpx.Response(403, json={"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]})
    monkeypatch.setattr(respaldo, "crear_cliente",
                        lambda: httpx.Client(transport=httpx.MockTransport(lambda request: negado)))
    assert respaldo.main(["--carpeta", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "permiso" in err and "D1" in err


def test_main_ok_imprime_la_ruta(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(respaldo, "secreto", lambda nombre: None if nombre == "DATABASE_URL" else f"valor-{nombre}")
    url = "https://api.cloudflare.com/client/v4/accounts/valor-CLOUDFLARE_ACCOUNT_ID/d1/database/valor-D1_DATABASE_ID/export"

    def handler(request):
        if request.method == "POST" and str(request.url) == url:
            codigo, cuerpo = _completo()
            return httpx.Response(codigo, json=cuerpo)
        return httpx.Response(200, content=SQL.encode())

    monkeypatch.setattr(respaldo, "crear_cliente", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert respaldo.main(["--carpeta", str(tmp_path)]) == 0
    (archivo,) = tmp_path.iterdir()
    assert archivo.name in capsys.readouterr().out


# --- Respaldo de PostgreSQL con pg_dump (ejecutor simulado, sin servidor) ---

URL_PG = "postgresql://usuario_falso:clave-falsa-77@db.ejemplo-falso.net:5432/base_falsa"


def _ejecutor(codigo=0, salida=b"CREATE TABLE t (a integer);\n", error=b""):
    llamadas = []

    def ejecutar(orden, stdout, stderr, env, timeout):
        llamadas.append({"orden": orden, "env": env, "timeout": timeout})
        stdout.write(salida)
        return respaldo.subprocess.CompletedProcess(orden, codigo, None, error)

    return ejecutar, llamadas


def test_pg_deja_sql_gz_y_no_pasa_la_url_en_la_orden(tmp_path):
    ejecutar, llamadas = _ejecutor()
    ruta = respaldo.exportar_pg(URL_PG, tmp_path, ahora=AHORA, pg_dump="pg_dump", ejecutar=ejecutar)
    assert ruta.name == "respaldo-pg-2026-12-11T062305Z.sql.gz"
    assert gzip.decompress(ruta.read_bytes()) == b"CREATE TABLE t (a integer);\n"
    env = llamadas[0]["env"]
    assert env["PGHOST"] == "db.ejemplo-falso.net"
    assert env["PGPORT"] == "5432"
    assert env["PGUSER"] == "usuario_falso"
    assert env["PGPASSWORD"] == "clave-falsa-77"
    assert env["PGDATABASE"] == "base_falsa"
    assert "PGSSLMODE" not in env
    assert all(URL_PG not in parte and "clave-falsa-77" not in parte for parte in llamadas[0]["orden"])
    assert "--no-owner" in llamadas[0]["orden"]
    assert "--no-password" in llamadas[0]["orden"]
    assert list(tmp_path.iterdir()) == [ruta]


def test_pg_con_proceso_real_deja_un_gzip_valido(tmp_path):
    """Un proceso hijo escribe en el descriptor del archivo, no por `write`: el .sql.gz debe seguir siendo gzip."""
    import sys

    def ejecutar(orden, stdout, stderr, env, timeout):
        return respaldo.subprocess.run(
            [sys.executable, "-c", "import sys; sys.stdout.write('CREATE TABLE t (a integer);\\n')"],
            stdout=stdout, stderr=stderr, env=env, timeout=timeout)

    ruta = respaldo.exportar_pg(URL_PG, tmp_path, ahora=AHORA, ejecutar=ejecutar)
    assert gzip.decompress(ruta.read_bytes()).replace(b"\r\n", b"\n") == b"CREATE TABLE t (a integer);\n"
    assert list(tmp_path.iterdir()) == [ruta]


def test_pg_entorno_decodifica_clave_y_toma_sslmode():
    env = respaldo._entorno_pg("postgresql://u%40x:cl%2Fave@h.ejemplo-falso.net/b?sslmode=require")
    assert env["PGUSER"] == "u@x"
    assert env["PGPASSWORD"] == "cl/ave"
    assert env["PGSSLMODE"] == "require"
    assert "PGPORT" not in env


def test_pg_url_invalida_da_error_claro(tmp_path):
    ejecutar, llamadas = _ejecutor()
    with pytest.raises(respaldo.ErrorRespaldo, match="no es una URL de PostgreSQL"):
        respaldo.exportar_pg("mysql://x@y/z", tmp_path, ejecutar=ejecutar)
    assert llamadas == []
    assert list(tmp_path.iterdir()) == []


def test_pg_error_no_muestra_host_ip_usuario_ni_base(tmp_path):
    error = (
        'connection to server at "db.ejemplo-falso.net" (203.0.113.7), port 5432 failed: '
        'FATAL:  password authentication failed for user "usuario_falso"\n'
        'FATAL:  database "base_falsa" does not exist'
    ).encode()
    ejecutar, _ = _ejecutor(codigo=1, error=error)
    with pytest.raises(respaldo.ErrorRespaldo) as exc:
        respaldo.exportar_pg(URL_PG, tmp_path, ahora=AHORA, ejecutar=ejecutar)
    mensaje = str(exc.value)
    for dato in ("db.ejemplo-falso.net", "203.0.113.7", "usuario_falso", "base_falsa", "clave-falsa-77", "5432"):
        assert dato not in mensaje, dato
    assert "pg_dump falló" in mensaje


def test_pg_falla_sin_archivo_y_sin_mostrar_la_clave(tmp_path):
    ejecutar, _ = _ejecutor(codigo=1, error=f"connection to {URL_PG} failed: clave-falsa-77".encode())
    with pytest.raises(respaldo.ErrorRespaldo) as exc:
        respaldo.exportar_pg(URL_PG, tmp_path, ahora=AHORA, ejecutar=ejecutar)
    assert "clave-falsa-77" not in str(exc.value)
    assert URL_PG not in str(exc.value)
    assert "código 1" in str(exc.value)
    assert list(tmp_path.iterdir()) == []


def test_pg_sin_pg_dump_da_error_claro(tmp_path):
    def ejecutar(*_a, **_k):
        raise FileNotFoundError("pg_dump")

    with pytest.raises(respaldo.ErrorRespaldo, match="No se encontró pg_dump"):
        respaldo.exportar_pg(URL_PG, tmp_path, ahora=AHORA, ejecutar=ejecutar)
    assert list(tmp_path.iterdir()) == []


def test_main_usa_pg_si_hay_database_url(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL_PG)
    usados = []
    monkeypatch.setattr(respaldo, "exportar_pg", lambda url, carpeta: usados.append(url) or _archivo(carpeta))
    monkeypatch.setattr(respaldo, "exportar", lambda *a, **k: pytest.fail("no debe exportar D1"))
    assert respaldo.main(["--carpeta", str(tmp_path)]) == 0
    assert usados == [URL_PG]


def _archivo(carpeta):
    ruta = carpeta / "respaldo-pg-x.sql.gz"
    ruta.write_bytes(gzip.compress(b"x"))
    return ruta
