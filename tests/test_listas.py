"""Las listas se ordenan y filtran sobre el total y avisan si están incompletas. QRadar simulado, datos ficticios."""

import json
import re
import time

import httpx
import pytest

from qradar_mcp import client as client_module
from qradar_mcp import context
from qradar_mcp import local_chat as lc
from qradar_mcp.client import QRadarClient
from qradar_mcp.config import Settings
from qradar_mcp.tools import ariel, log_sources, offenses, reference_data

NOW = int(time.time() * 1000)
HOUR = 3_600_000
# El mayor está al final, donde una sola página no lo ve.
SETS = [{"name": f"set-{i:03d}", "number_of_elements": i} for i in range(1237)]
SOURCES = [
    {"id": i, "name": f"LS {i}", "status": {"status": "ERROR" if i >= 1195 else "SUCCESS"},
     "last_event_time": NOW - i * HOUR if i != 700 else 0}
    for i in range(1200)
]
OFFENSES = [{"id": i, "description": "Fuerza\n bruta" if i % 100 == 0 else "Otra", "event_count": i} for i in range(1100)]
LISTS = {
    "/api/reference_data/sets": SETS,
    "/api/config/event_sources/log_source_management/log_sources": SOURCES,
    "/api/siem/offenses": OFFENSES,
}


SORTED = []


class Tools(dict):
    def tool(self):
        def add(function):
            self[function.__name__] = function
            return function
        return add


def respond(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path in LISTS:
        first, last = map(int, re.fullmatch(r"items=(\d+)-(\d+)", request.headers["Range"]).groups())
        data = LISTS[path]
        SORTED.append(request.url.params.get("sort"))
        headers = {"Content-Range": f"items {first}-{last}/{len(data)}"}
        return httpx.Response(200, json=data[first : last + 1], headers=headers)
    if path.startswith("/api/reference_data/sets/"):
        return httpx.Response(200, json={"name": "s", "number_of_elements": 80, "data": [{"value": n} for n in range(80)]})
    if path == "/api/ariel/searches":
        return httpx.Response(201, json={"search_id": "x", "status": "COMPLETED", "record_count": 5})
    if path.endswith("/results"):
        return httpx.Response(200, json={"events": [{"n": n} for n in range(5)]})
    return httpx.Response(200, json={})


@pytest.fixture
def tools(monkeypatch):
    fake = QRadarClient(Settings(url="https://qradar.test", token="ficticio", max_items=10))
    fake._http = httpx.AsyncClient(base_url="https://qradar.test/api/", transport=httpx.MockTransport(respond))
    monkeypatch.setattr(context, "_client", fake)
    found = Tools()
    for module in (ariel, log_sources, offenses, reference_data):
        module.register(found)
    return found


async def test_reference_sets_por_elementos_mira_todos(tools):
    result = await tools["list_reference_sets"](sort="elements", limit=100)
    assert [s["number_of_elements"] for s in result["items"]] == list(range(1236, 1226, -1))
    assert result["total"] == 1237 and result["truncated"] is True
    assert "1-10 de 1237" in result["note"] and "número de elementos" in result["note"]


async def test_reference_sets_filtro_y_paginas(tools):
    result = await tools["list_reference_sets"](name_contains="SET-00", limit=10)
    assert result["total"] == 10 and "note" not in result
    result = await tools["list_reference_sets"](limit=10, offset=1230)
    assert result["returned"] == 7 and "next_offset" not in result and "1231-1237 de 1237" in result["note"]


async def test_avisa_si_se_alcanza_el_tope_de_lectura(tools, monkeypatch):
    monkeypatch.setattr(client_module, "SCAN_MAX", 1000)
    result = await tools["list_reference_sets"](sort="elements")
    assert "no son completos" in result["note"]


async def test_contenido_de_un_reference_set_avisa(tools):
    result = await tools["get_reference_set"]("s")
    assert len(result["items"]) == 10 and result["total"] == 80 and "1-10 de 80" in result["note"]


async def test_log_sources_filtra_sobre_todos(tools):
    result = await tools["list_log_sources"](status="ERROR")
    assert [i["id"] for i in result["items"]] == [1195, 1196, 1197, 1198, 1199] and "note" not in result
    result = await tools["list_log_sources"](silent_hours=24, sort="oldest_event")
    assert [i["id"] for i in result["items"]][:3] == [700, 1199, 1198]
    assert result["total"] == 1176


async def test_offenses_texto_y_eventos_sobre_el_total(tools):
    result = await tools["list_offenses"](text="fuerza bruta", sort="event_count")
    assert [o["id"] for o in result["items"]] == list(range(1000, 0, -100))
    assert result["total"] == 11
    assert "1-10 de 1100" in (await tools["list_offenses"]())["note"]


async def test_aql_avisa_solo_si_alcanza_el_limite(tools):
    assert "límite de 5 filas" in (await tools["run_aql"]("SELECT n FROM events LIMIT 5 LAST 1 HOURS"))["note"]
    assert "note" not in await tools["run_aql"]("SELECT n FROM events LIMIT 6 LAST 1 HOURS")


async def test_el_chat_local_muestra_el_aviso(tools):
    result = await tools["list_reference_sets"](sort="elements")
    messages = [
        {"role": "user", "content": "?"},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "list_reference_sets"}}]},
        {"role": "tool", "content": json.dumps(result, ensure_ascii=False, indent=2)},
        {"role": "assistant", "content": "Estos son."},
    ]
    assert "[Lista parcial: se muestran 1-10 de 1237, ordenados por número de elementos" in lc.tools_used(messages)


async def test_offenses_pide_a_qradar_el_orden_correcto(tools):
    for sort, expected in (("newest", "-start_time"), ("oldest", "+start_time"), ("last_updated", "-last_updated_time"),
                           ("oldest_update", "+last_updated_time"), ("lowest_magnitude", "+magnitude")):
        await tools["list_offenses"](sort=sort, limit=1)
        assert SORTED[-1] == expected
    result = await tools["list_offenses"](sort="oldest", limit=1)
    assert "1-1 de 1100, ordenados por fecha de creación, de la más antigua" in result["note"] and "offset=1." in result["note"]
    assert (await tools["list_offenses"](sort="fewest_events", limit=1))["items"][0]["event_count"] == 0


async def test_las_listas_se_ordenan_en_los_dos_sentidos(tools):
    assert (await tools["list_reference_sets"](sort="fewest_elements", limit=1))["items"][0]["number_of_elements"] == 0
    assert (await tools["list_log_sources"](sort="newest_event", limit=1))["items"][0]["id"] == 0


async def test_reference_set_se_recorre_y_se_busca_entero(tools):
    seen, offset = [], 0
    while offset is not None:
        page = await tools["get_reference_set"]("s", limit=30, offset=offset)
        seen += [i["value"] for i in page["items"]]
        offset = page.get("next_offset")
    assert seen == list(range(80))
    found = await tools["get_reference_set"]("s", contains="79")
    assert [i["value"] for i in found["items"]] == [79] and found["total"] == 1 and "note" not in found


def test_el_resultado_llega_al_modelo_sin_relleno():
    from mcp.types import CallToolResult, TextContent

    text = json.dumps({"items": [{"id": 1, "assigned_to": None}]}, indent=2)
    assert lc._result_text(CallToolResult(content=[TextContent(type="text", text=text)])) == '{"items": [{"id": 1}]}'
