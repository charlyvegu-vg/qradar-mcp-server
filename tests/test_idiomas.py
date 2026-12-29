"""La interfaz está completa en inglés y en español. Sin red ni datos reales."""

import ast
import json
import re
from pathlib import Path

import pytest

from qradar_mcp import local_chat as lc
from qradar_mcp.tools import log_sources, offenses, reference_data
from qradar_mcp.web import i18n

SRC = Path(lc.__file__).parent
STATIC = SRC / "web" / "static"
SPANISH = json.loads((STATIC / "es.js").read_text(encoding="utf-8").split("window.ES = ")[1].rstrip().rstrip(";"))


def test_cada_texto_de_la_pagina_tiene_espanol():
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    keys = {json.loads(k) for k in re.findall(r'\bt\(\s*("(?:[^"\\]|\\.)*")', script)}
    keys |= {json.loads(k) for k in re.findall(r'total === null \? ("[^"]*") : ', script)}
    keys |= set(re.findall(r"data-t>([^<]+)<", page))
    keys |= {v for tag in re.findall(r"<[^>]*data-t-attr[^>]*>", page) for v in re.findall(r'(?:aria-label|placeholder)="([^"]*)"', tag)}
    assert len(keys) > 120 and keys - SPANISH.keys() == set()
    for english, spanish in SPANISH.items():
        assert sorted(re.findall(r"\{\w+\}", english)) == sorted(re.findall(r"\{\w+\}", spanish))


def test_la_pagina_no_tiene_espanol_fijo():
    script = re.sub(r"^\s*//.*$|/\*.*?\*/", "", (STATIC / "app.js").read_text(encoding="utf-8"), flags=re.M)
    assert re.findall(r"[áéíóúñ¿¡]", script) == []


def literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "7" for v in node.values)
    return None


def own_errors():
    for path in [*SRC.glob("*.py"), *SRC.glob("tools/*.py"), *SRC.glob("web/*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")).endswith("Error"):
                for text in filter(None, map(literal, node.args)):
                    yield pytest.param(text, id=f"{path.stem}-{node.lineno}")


@pytest.mark.parametrize("text", list(own_errors()))
def test_cada_error_propio_tiene_ingles(text):
    assert i18n.translate(text, "en") != text
    assert i18n.translate(text, "es") == text


def test_traduce_avisos_anidados_y_resumenes():
    denied = "QRadar respondió 403: No capability (el token no tiene la capacidad necesaria para este endpoint)"
    assert i18n.translate(denied, "en") == "QRadar responded 403: No capability (the token lacks the capability this endpoint needs)"
    summary = "[Consultado: list_offenses. No se consultaron eventos (run_aql).]\n[Lista parcial: se muestran 1-10 de 21, ordenados por magnitude, de mayor a menor.]"
    assert i18n.translate(summary, "en") == (
        "[Queried: list_offenses. No events were queried (run_aql).]\n[Partial list: showing 1-10 of 21, sorted by magnitude, highest first.]")
    error = "ERROR: Error executing tool run_aql: Solo se permiten consultas SELECT"
    assert i18n.translate(error, "en") == "ERROR: Only SELECT queries are allowed"
    assert i18n.translate(lc.aql_hint("now() - 24h"), "en").startswith("ERROR: that is not AQL")


@pytest.mark.parametrize("module", [offenses, log_sources, reference_data])
def test_cada_orden_tiene_ingles(module):
    for *_, label in module.SORTS.values():
        note = i18n.translate(f"[Lista parcial: se muestran 1-1 de 47, ordenados por {label}.]", "en")
        assert note.startswith("[Partial list") and not re.search(r"[áéíóúñ]| de |magnitud\b|nombre", note)


def test_no_toca_el_texto_del_modelo():
    assert i18n.translate_answer("nombre", "en") == "nombre"
    assert i18n.translate_answer("Hola\n\n[Respuesta cortada por longitud.]", "en") == "Hola\n\n[Answer cut off due to length.]"


def test_los_dos_prompts_llevan_las_mismas_reglas():
    count = [sum(line.startswith(("- ", "SELECT ")) for line in p.splitlines()) for p in i18n.PROMPTS.values()]
    assert count[0] == count[1]
    assert "2026" in lc.new_conversation(i18n.ENGLISH_PROMPT.replace("{now}", "2026 {now}"))[0]["content"]
