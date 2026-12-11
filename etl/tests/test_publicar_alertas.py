"""Pruebas de la publicación de alertas como issues, con un `gh` simulado (sin red)."""
from __future__ import annotations

import json
import subprocess

import pytest

from etl import publicar_alertas as pub


class GhFalso:
    """Simula los comandos de `gh` que usa el módulo sobre una lista de issues en memoria."""

    def __init__(self, issues: list[dict] | None = None):
        self.issues = issues or []
        self.llamadas: list[list[str]] = []

    def _opcion(self, args, nombre, defecto=None):
        return args[args.index(nombre) + 1] if nombre in args else defecto

    def __call__(self, args: list[str]) -> str:
        self.llamadas.append(list(args))
        if args[:2] == ["issue", "list"]:
            estado = self._opcion(args, "--state", "open")
            etiqueta = self._opcion(args, "--label")
            busqueda = self._opcion(args, "--search")
            elegidos = [i for i in self.issues
                        if (estado == "all" or i["state"] == estado.upper())
                        and (etiqueta is None or etiqueta in i["labels"])]
            if busqueda:
                termino = busqueda.replace(" in:body", "").strip('"')
                elegidos = [i for i in elegidos if termino in i["body"]]
            campos = self._opcion(args, "--json").split(",")
            return json.dumps([{c: i[c] for c in campos} for i in elegidos])
        if args[:2] == ["issue", "create"]:
            numero = len(self.issues) + 1
            self.issues.append({"number": numero, "title": self._opcion(args, "--title"),
                                "body": self._opcion(args, "--body"), "state": "OPEN",
                                "labels": [self._opcion(args, "--label")], "comentarios": []})
            return f"https://github.com/propietario/repo/issues/{numero}\n"
        if args[:2] == ["issue", "close"]:
            issue = next(i for i in self.issues if i["number"] == int(args[2]))
            issue["state"] = "CLOSED"
            issue["comentarios"].append(self._opcion(args, "--comment"))
            return ""
        raise AssertionError(f"comando no previsto: {args}")

    def creados(self):
        return [c for c in self.llamadas if c[:2] == ["issue", "create"]]


def _issue(numero, clave, estado="OPEN"):
    return {"number": numero, "title": f"issue {clave}", "body": f"texto\n\n<!-- clave: {clave} -->",
            "state": estado, "labels": ["alerta"], "comentarios": []}


def _datos(alertas=(), ok=()):
    return {"alertas": [{"clave": c, "titulo": f"Título {c}", "cuerpo": f"Cuerpo de {c}\n"} for c in alertas],
            "fuentes_ok": list(ok)}


def test_crea_un_issue_con_la_clave_al_final_y_la_etiqueta():
    gh = GhFalso()
    resumen = pub.publicar(_datos(["sismo-igp:1"]), gh)
    assert resumen["creados"] == ["sismo-igp:1"]
    (issue,) = gh.issues
    assert issue["title"] == "Título sismo-igp:1"
    assert issue["body"].rstrip().endswith("<!-- clave: sismo-igp:1 -->")
    assert issue["body"].startswith("Cuerpo de sismo-igp:1")
    assert issue["labels"] == ["alerta"]


def test_publicar_dos_veces_no_duplica():
    gh = GhFalso()
    datos = _datos(["fuente-S1", "sismo-igp:1"])
    pub.publicar(datos, gh)
    resumen = pub.publicar(datos, gh)
    assert resumen["creados"] == []
    assert len(gh.issues) == 2


def test_sismo_con_issue_cerrado_no_se_vuelve_a_crear():
    gh = GhFalso([_issue(1, "sismo-igp:1", "CLOSED")])
    assert pub.publicar(_datos(["sismo-igp:1"]), gh)["creados"] == []
    busquedas = [c for c in gh.llamadas if "--search" in c]
    assert busquedas and all("all" == c[c.index("--state") + 1] for c in busquedas)


def test_la_clave_debe_coincidir_exacta():
    # Buscar "sismo-igp:1" también encuentra "sismo-igp:10"; no por eso se deja de crear.
    gh = GhFalso([_issue(1, "sismo-igp:10", "CLOSED")])
    assert pub.publicar(_datos(["sismo-igp:1"]), gh)["creados"] == ["sismo-igp:1"]


def test_fuente_con_issue_abierto_no_crea_otro():
    gh = GhFalso([_issue(1, "fuente-S1")])
    assert pub.publicar(_datos(["fuente-S1"]), gh)["creados"] == []
    assert gh.creados() == []


def test_fuente_que_vuelve_a_fallar_tras_cerrarse_abre_uno_nuevo():
    gh = GhFalso([_issue(1, "fuente-S1", "CLOSED")])
    assert pub.publicar(_datos(["fuente-S1"]), gh)["creados"] == ["fuente-S1"]
    assert [i["state"] for i in gh.issues] == ["CLOSED", "OPEN"]


def test_fuente_que_vuelve_a_ok_comenta_y_cierra_su_issue():
    gh = GhFalso([_issue(1, "fuente-S1"), _issue(2, "fuente-S2"), _issue(3, "sismo-igp:1")])
    resumen = pub.publicar(_datos(["fuente-S2"], ok=["S1", "S6"]), gh)
    assert resumen["cerrados"] == ["fuente-S1"]
    s1, s2, sismo = gh.issues
    assert s1["state"] == "CLOSED" and "S1" in s1["comentarios"][0] and "ok" in s1["comentarios"][0]
    assert s2["state"] == "OPEN" and sismo["state"] == "OPEN"


def test_main_lee_el_json_y_publica(tmp_path):
    entrada = tmp_path / "alertas.json"
    entrada.write_text(json.dumps(_datos(["sismo-igp:9"], ok=["S1"])), encoding="utf-8")
    gh = GhFalso([_issue(1, "fuente-S1")])
    assert pub.main(["--entrada", str(entrada)], gh=gh) == 0
    assert [i["state"] for i in gh.issues] == ["CLOSED", "OPEN"]


def test_main_con_gh_fallando_sale_con_1(tmp_path, capsys):
    entrada = tmp_path / "alertas.json"
    entrada.write_text(json.dumps(_datos(["sismo-igp:9"])), encoding="utf-8")

    def gh_roto(args):
        raise subprocess.CalledProcessError(1, ["gh", *args], stderr="HTTP 403")

    assert pub.main(["--entrada", str(entrada)], gh=gh_roto) == 1
    assert "gh" in capsys.readouterr().err


def test_ejecutar_gh_usa_la_lista_de_argumentos_sin_shell(monkeypatch):
    vistos = {}

    def falso_run(cmd, **kwargs):
        vistos["cmd"], vistos["kwargs"] = cmd, kwargs
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    monkeypatch.setattr(pub.subprocess, "run", falso_run)
    assert pub.ejecutar_gh(["issue", "list"]) == "[]"
    assert vistos["cmd"] == ["gh", "issue", "list"]
    assert vistos["kwargs"].get("shell", False) is False and vistos["kwargs"]["check"] is True
