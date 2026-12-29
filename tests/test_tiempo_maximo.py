"""El tiempo máximo de AQL se respeta y ninguna búsqueda abandonada sigue corriendo. QRadar simulado."""

import asyncio

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from qradar_mcp import context
from qradar_mcp.chat_session import ChatSession
from qradar_mcp.client import QRadarClient
from qradar_mcp.config import Settings
from qradar_mcp.tools import ariel

QUERY = "SELECT sourceip FROM events LAST 1 HOURS"


@pytest.fixture
def qradar(monkeypatch):
    """run_aql contra una búsqueda que nunca termina, y la lista de búsquedas borradas."""
    deleted, found = [], {}

    def respond(request):
        if request.method == "DELETE":
            deleted.append(request.url.path)
        return httpx.Response(200, json={"search_id": "x", "status": "EXECUTE"})

    def build(**settings):
        client = QRadarClient(Settings(url="https://qradar.test", token="ficticio", **settings))
        client._http = httpx.AsyncClient(base_url="https://qradar.test/api/", transport=httpx.MockTransport(respond))
        monkeypatch.setattr(context, "_client", client)
        return found["run_aql"], deleted

    class Tools:
        def tool(self):
            return lambda function: found.setdefault(function.__name__, function)

    ariel.register(Tools())
    return build


async def test_se_puede_pedir_otro_tiempo_hasta_el_tope(qradar):
    run_aql, deleted = qradar(aql_timeout_seconds=60, aql_timeout_max_seconds=1800)
    with pytest.raises(ToolError, match="superó 1 s"):
        await run_aql(QUERY, timeout_seconds=1)
    assert deleted == ["/api/ariel/searches/x"]


async def test_sin_tope_configurado_no_se_puede_ampliar(qradar):
    run_aql, _ = qradar(aql_timeout_seconds=1)
    with pytest.raises(ToolError, match="superó 1 s"):
        await asyncio.wait_for(run_aql(QUERY, timeout_seconds=900), 10)


async def test_si_se_abandona_se_borra_en_qradar(qradar):
    run_aql, deleted = qradar()
    task = asyncio.create_task(run_aql(QUERY))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert deleted == ["/api/ariel/searches/x"]


async def test_en_el_chat_manda_el_tiempo_de_la_persona():
    seen = []

    class Server:
        async def call_tool(self, name, arguments):
            seen.append(arguments)
            return type("R", (), {"is_error": False, "content": []})()

    await ChatSession(Server(), [], {}, 9_000, 300).call_tool("run_aql", {"query": QUERY, "timeout_seconds": 5})
    assert seen[0]["timeout_seconds"] == 300
