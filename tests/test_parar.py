"""Al abandonar una búsqueda desde el navegador, se libera también en el servidor MCP. Usa un servidor web real."""

import asyncio
import re
import socket

import httpx
import pytest
import uvicorn

from qradar_mcp.web.app import State, create_app, main, server_params

SLOW = "SELECT sourceip FROM events WHERE username='slow' LAST 1 HOURS"


async def test_las_busquedas_abandonadas_no_bloquean_las_siguientes():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(State(server_params(demo=True), True, {}), port)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    running = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(40):
            while not server.started:
                await asyncio.sleep(0.1)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as page:
                token = re.search(r'content="([\w-]{40,})"', (await page.get("/")).text).group(1)
                headers = {"X-QRadar-Token": token}
                for _ in range(3):  # una más de las que QRadar atiende a la vez
                    async with page.stream("POST", "/api/events", json={"query": SLOW, "timeout": 600}, headers=headers) as r:
                        await anext(r.aiter_raw())
                        await asyncio.sleep(0.3)
                async with asyncio.timeout(10):
                    assert len((await page.post("/api/events", json={}, headers=headers)).json()["rows"]) == 100
    finally:
        server.should_exit = True
        await running


def test_avisa_si_ya_hay_otra_interfaz_abierta(monkeypatch, capsys):
    with socket.create_server(("127.0.0.1", 0)) as other:
        port = other.getsockname()[1]
        monkeypatch.setattr("sys.argv", ["web", "--demo", "--port", str(port)])
        with pytest.raises(SystemExit) as stop:
            main()
    assert stop.value.code == 1 and f"El puerto {port} ya está en uso" in capsys.readouterr().err
