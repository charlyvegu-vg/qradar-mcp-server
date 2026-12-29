"""Las listas que recibe el modelo caben en su contexto y sus avisos son exactos. Datos ficticios."""

import json

from mcp.types import CallToolResult, TextContent

from qradar_mcp.chat_session import ChatSession
from qradar_mcp.util import paged

TOOLS = [{"function": {"name": "list_offenses", "parameters": {"properties": {"limit": {}, "offset": {}}}}}]


class Server:
    def __init__(self, total):
        self.items = [{"id": i, "description": "Descripción ficticia " * 5, "severity": 3} for i in range(total)]

    async def call_tool(self, name, arguments):
        limit, offset = arguments["limit"], arguments.get("offset", 0)
        page = paged(self.items[offset : offset + limit], len(self.items), offset, limit, "id")
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(page))])


async def fetch(total, budget=7_000, **arguments):
    result = await ChatSession(Server(total), TOOLS, {"limit": 50}, budget).call_tool("list_offenses", arguments)
    return json.loads(result.content[0].text), len(result.content[0].text)


async def test_una_lista_que_cabe_va_entera_y_sin_aviso():
    data, _ = await fetch(20)
    assert len(data["rows"]) == data["total"] == 20 and "note" not in data and "next_offset" not in data


async def test_si_no_cabe_se_recorta_sin_perder_ninguno():
    seen, offset = [], 0
    while offset is not None:
        data, size = await fetch(130, offset=offset)
        assert size <= 7_000 and data["returned"] == len(data["rows"])
        if "next_offset" in data:
            assert "de 130" in data["note"] and f"offset={data['next_offset']}" in data["note"]
        seen += [row[0] for row in data["rows"]]
        offset = data.get("next_offset")
    assert seen == list(range(130))


async def test_pocos_elementos_conservan_todos_los_campos():
    data, _ = await fetch(130, limit=2)
    assert data["items"][0]["severity"] == 3 and data["next_offset"] == 2


async def test_con_orden_y_sin_limite_trae_pocos():
    data, _ = await fetch(130, sort="oldest")
    assert len(data["items"]) == 5 and data["total"] == 130
    data, _ = await fetch(20, sort="oldest", limit=20)
    assert len(data["rows"]) == 20
