"""Notas, cierres y asignaciones: nada cambia sin la confirmación de la persona. Datos ficticios, sin red."""

import asyncio
import json
import re
import socket

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.types import ElicitResult

from qradar_mcp import confirm, demo_server, local_chat as lc
from qradar_mcp.client import QRadarClient, QRadarError
from qradar_mcp.config import Settings
from qradar_mcp.tools.offense_changes import match_reason
from qradar_mcp.tools.users import find_users
from qradar_mcp.web.app import State, create_app, server_params
from qradar_mcp.web.i18n import translate


class Demo:
    """El servidor MCP de demostración, con una persona simulada que responde a cada confirmación."""

    def __init__(self, session, answers):
        self.session, self.answers, self.asked = session, answers, []

    async def call(self, name, **arguments):
        result = await self.session.call_tool(name, arguments)
        text = result.content[0].text
        return text if result.is_error else json.loads(text)


async def with_demo(answers, test):
    demo = Demo(None, iter(answers))

    async def person(context, params):
        demo.asked.append(json.loads(params.message))
        return next(demo.answers)

    async with stdio_client(server_params(demo=True)) as (read, write), ClientSession(read, write, elicitation_callback=person) as session:
        await session.initialize()
        demo.session = session
        await test(demo)


YES = ElicitResult(action="accept", content={"confirm": True})
NO = ElicitResult(action="accept", content={"confirm": False})


async def test_solo_cambia_si_la_persona_acepta():
    async def run(demo):
        for _ in range(3):  # no, rechazar y descartar
            result = await demo.call("close_offense", offense_id=1000, closing_reason="non issue")
            assert result["done"] is False
        assert (await demo.call("get_offense", offense_id=1000))["status"] == "OPEN"
        assert (await demo.call("close_offense", offense_id=1000, closing_reason="non issue"))["done"] is True
        assert (await demo.call("get_offense", offense_id=1000))["status"] == "CLOSED"
        assert "ya está cerrada" in await demo.call("close_offense", offense_id=1000, closing_reason="1")
        shown = demo.asked[-1]
        assert shown["reason"] == "Non-Issue" and shown["offense"]["id"] == 1000 and shown["offense"]["description"]
        assert len(demo.asked) == 4

    await with_demo([NO, ElicitResult(action="decline"), ElicitResult(action="cancel"), YES], run)


async def test_nota_y_asignacion():
    async def run(demo):
        assert (await demo.call("add_offense_note", offense_id=1001, note=" Revisada & cerrable\nñ "))["done"] is True
        notes = (await demo.call("list_offense_notes", offense_id=1001))["items"]
        assert notes[-1]["note_text"] == "Revisada & cerrable\nñ" == demo.asked[0]["note"]
        assert (await demo.call("assign_offense", offense_id=1001, username="ana.demo"))["done"] is True
        assert (await demo.call("get_offense", offense_id=1001))["assigned_to"] == "ana.demo"
        assert "does not exist" in await demo.call("assign_offense", offense_id=1001, username="nadie.demo")
        # Lo que no es válido ni siquiera llega a preguntar.
        assert "ya está asignada" in await demo.call("assign_offense", offense_id=1001, username="ana.demo")
        assert "404" in await demo.call("add_offense_note", offense_id=99, note="x")
        assert "La nota" in await demo.call("add_offense_note", offense_id=1001, note="\n".join("x" * 31))
        assert "Opciones: Non-Issue" in await demo.call("close_offense", offense_id=1001, closing_reason="porque sí")
        assert len(demo.asked) == 3

    await with_demo([YES, YES, YES], run)


def test_motivo_de_cierre():
    reasons = demo_server.REASONS
    assert match_reason("false positive", reasons)["id"] == 2 and match_reason("3", reasons)["id"] == 3
    for bad in ("", "i", "otro"):
        with pytest.raises(Exception, match="no reconocido"):
            match_reason(bad, reasons)


async def test_un_cliente_ajeno_usa_la_ventana(monkeypatch):
    """Sin la variable de nuestros clientes no se confía en el protocolo: decide la ventana."""
    monkeypatch.delenv(confirm.OWN_CLIENT, raising=False)
    shown = []

    async def window(text):
        shown.append(text)
        return False

    monkeypatch.setattr(confirm, "_ask_window", window)
    offense = {"id": 7, "description": "real\nMotivo de cierre: falso", "offense_source": "192.0.2.1", "magnitude": 3}
    assert await confirm.confirmed(None, {"action": "close", "offense": offense, "reason": "Non-Issue"}) is False
    # Un texto de los logs no puede añadir líneas que parezcan de la confirmación.
    assert [line for line in shown[0].splitlines() if line.startswith("Motivo")] == ["Motivo de cierre: Non-Issue"]


def client(handler):
    result = QRadarClient(Settings(url="https://qradar.example.com", token="ficticio"))
    result._http = httpx.AsyncClient(base_url="https://qradar.example.com/api/", transport=httpx.MockTransport(handler))
    return result


async def test_un_cambio_no_se_repite_si_pudo_aplicarse():
    calls = []

    def unavailable(request):
        calls.append(request)
        return httpx.Response(503, json={"message": "x"})

    def lost(request):
        calls.append(request)
        raise httpx.ReadTimeout("x")

    for handler, text in ((unavailable, "503"), (lost, "pudo aplicarse o no")):
        calls.clear()
        with pytest.raises(QRadarError, match=text):
            await client(handler).post("siem/offenses/1/notes", params={"note_text": "x"})
        assert len(calls) == 1


class Model:
    """Modelo simulado: pide cerrar la 1002 y luego afirma que lo hizo, sea cierto o no."""

    model, settings = "m", lc.LLMSettings(url="")

    async def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return {"content": "Cerrada."}
        arguments = '{"offense_id": 1002, "closing_reason": "Policy Violation"}'
        return {"content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "close_offense", "arguments": arguments}}]}

    async def aclose(self):
        pass


async def test_el_chat_de_la_pagina_espera_al_boton():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    state = State(server_params(demo=True), True, {})
    server = uvicorn.Server(uvicorn.Config(create_app(state, port), host="127.0.0.1", port=port, log_level="warning"))
    running = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(40):
            while not server.started:
                await asyncio.sleep(0.1)
            state.llm, state.provider, state.messages = Model(), lc_provider(), lc.new_conversation()
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as page:
                token = re.search(r'content="([\w-]{40,})"', (await page.get("/")).text).group(1)
                page.headers["X-QRadar-Token"] = token

                async def status():
                    r = await page.post("/api/tool", json={"name": "get_offense", "arguments": {"offense_id": 1002}})
                    return r.json()["status"]

                async def chat(accept):
                    steps = []
                    async with page.stream("POST", "/api/chat", json={"question": "cierra la 1002"}) as r:
                        async for line in r.aiter_lines():
                            steps.append(json.loads(line))
                            if steps[-1]["type"] == "confirm":
                                if accept is None:
                                    return steps  # se cierra la página o se pulsa Detener
                                assert await status() == "OPEN"
                                change_id = steps[-1]["id"]
                                assert (await page.post("/api/confirm", json={"id": "otro", "accept": True})).status_code == 400
                                assert (await page.post("/api/confirm", json={"id": change_id, "accept": accept})).status_code == 200
                                assert (await page.post("/api/confirm", json={"id": change_id, "accept": True})).status_code == 400
                    return steps

                await chat(None)
                while state.busy:
                    await asyncio.sleep(0.05)
                assert state.pending is None and await status() == "OPEN"
                steps = await chat(False)
                assert [s["type"] for s in steps] == ["tool", "confirm", "change", "answer"]
                assert steps[2]["done"] is False and "nothing was modified in offense 1002" in steps[2]["text"] and await status() == "OPEN"
                steps = await chat(True)
                assert steps[2]["text"] == "Offense 1002 closed with the reason Policy Violation." and await status() == "CLOSED"
                # Las vistas no pueden hacer cambios por su cuenta.
                direct = await page.post("/api/tool", json={"name": "add_offense_note", "arguments": {"offense_id": 1002, "note": "x"}})
                assert direct.json()["error"] == "Changes are requested in the chat."
    finally:
        server.should_exit = True
        await running


def lc_provider():
    from qradar_mcp.providers import PROVIDERS

    return PROVIDERS["local"]


def test_el_resumen_no_presenta_un_cambio_como_consulta():
    def turn(*names):
        return [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n}} for n in names]}]

    assert lc.tools_used(turn("close_offense")) == ""
    assert "close_offense" not in lc.tools_used(turn("get_offense", "close_offense"))
    assert lc.tools_used([{"role": "user", "content": "x"}]).startswith("[Sin consultas ni cambios")


async def test_usuarios_con_y_sin_permiso_de_administrador():
    def qradar(users, status=200):
        def handler(request):
            if request.url.path.endswith("/config/access/users"):
                assert request.url.params["fields"] == "username"  # ni correos ni roles
                return httpx.Response(status, json=users if status == 200 else {"message": "x"})
            return httpx.Response(200, json=[{"id": 1, "assigned_to": "luis.demo", "closing_user": None}, {"id": 2, "assigned_to": "luis.demo", "closing_user": "ana.demo"}])
        return client(handler)

    full = await find_users(qradar([{"username": "b.demo"}, {"username": "A.demo"}]))
    assert full == {"total": 2, "items": ["A.demo", "b.demo"]}
    for limited in (qradar([]), qradar([{"username": "api.demo"}]), qradar([], 403)):
        found = await find_users(limited)
        assert found["items"] == ["ana.demo", "luis.demo"] and found["note"].startswith("Lista parcial")
    with pytest.raises(QRadarError):
        await find_users(qradar([], 500))


async def test_el_chat_avisa_de_que_la_lista_de_usuarios_es_parcial():
    async def run(demo):
        found = await demo.call("list_users")
        assert found["items"] == ["analyst.demo"]
        turn = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "list_users"}}]},
                {"role": "tool", "content": json.dumps(found, ensure_ascii=False)}]
        assert "[Partial list: the token is not an administrator" in translate(lc.tools_used(turn), "en")

    await with_demo([], run)
