"""Pruebas de la interfaz web y de los modelos en la nube. Todo simulado: datos y claves ficticios, sin red."""

import json

import anthropic
import httpx
import httpx2
import pytest
from starlette.testclient import TestClient

from qradar_mcp import local_chat as lc
from qradar_mcp import providers as pv
from qradar_mcp.guards import sanitize_aql
from qradar_mcp.web import app as web
from qradar_mcp.web.events import WINDOWS, events_aql

BASE = "http://127.0.0.1:8765"


class FakeLLM:
    """Modelo simulado: pide ofensas y responde."""

    def __init__(self, settings):
        self.settings, self.model, self.seen = settings, settings.model, []

    async def aclose(self):
        pass

    async def list_models(self):
        return ["modelo-prueba"]

    async def complete(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        if messages[-1]["content"].startswith("falla"):
            raise lc.LocalChatError("Fallo simulado")
        if messages[-1]["role"] == "tool":
            return {"content": "Hay ofensas."}
        return {"content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "list_offenses", "arguments": '{"limit": 400}'}}]}


@pytest.fixture
def ui(monkeypatch):
    built = []

    def build(provider, url, model, key):
        built.append((provider.id, url, model, key))
        return FakeLLM(lc.LLMSettings(url=url, model=model, api_key=key))

    monkeypatch.setattr(web, "build_llm", build)
    state = web.State(web.server_params(demo=True), True, {"OPENAI_API_KEY": "clave-ficticia"})
    with TestClient(web.create_app(state, 8765), base_url=BASE) as client:
        token = client.get("/").text.split('name="qradar-token" content="')[1].split('"')[0]
        client.headers["X-QRadar-Token"] = token
        client.state, client.built = state, built
        yield client


def ask(ui, question):
    return [json.loads(line) for line in ui.post("/api/chat", json={"question": question}).text.splitlines()]


def test_rechaza_otros_origenes(ui):
    assert ui.get("/", headers={"Host": "malo.example"}).status_code == 403
    assert ui.get("/api/status", headers={"X-QRadar-Token": "otro"}).status_code == 403
    assert "script-src 'self'" in ui.get("/").headers["content-security-policy"]


def test_vistas_con_datos_ficticios(ui):
    data = ui.post("/api/tool", json={"name": "list_offenses", "arguments": {"min_magnitude": 7, "limit": 50}}).json()
    assert data["items"] and all(o["magnitude"] >= 7 for o in data["items"])
    rows = ui.post("/api/events", json={"window": "1h", "ip": "192.0.2.15"}).json()["rows"]
    assert rows and all("192.0.2.15" in (r["sourceip"], r["destinationip"]) for r in rows)
    content = ui.post("/api/tool", json={"name": "get_reference_set", "arguments": {"name": "Demo - Blocked IPs", "limit": 500}}).json()
    assert len(content["items"]) == 340
    assert ui.post("/api/tool", json={"name": "borrar", "arguments": {}}).status_code == 400
    error = ui.post("/api/events", json={"query": "DELETE FROM events"})
    assert error.json()["error"].startswith("Only SELECT")


def test_la_nube_exige_aceptar_y_la_clave_no_vuelve(ui):
    body = {"provider": "openai", "model": "m"}
    assert "you agree" in ui.post("/api/llm", json=body).json()["error"]
    assert ui.state.llm is None
    response = ui.post("/api/llm", json={**body, "accept_cloud": True})
    assert response.json()["llm"]["cloud"] is True
    assert ui.built[-1][3] == "clave-ficticia" and "clave-ficticia" not in response.text


def test_una_clave_guardada_no_se_envia_a_otra_direccion(ui):
    ui.post("/api/models", json={"provider": "custom", "url": "https://uno.example/v1", "key": "k1"})
    ui.post("/api/models", json={"provider": "custom", "url": "https://uno.example/v1"})
    assert ui.built[-1][3] == "k1"
    ui.post("/api/models", json={"provider": "custom", "url": "https://dos.example/v1"})
    assert ui.built[-1][3] == ""


def test_chat_acota_resultados_y_empieza_de_cero_al_cambiar_de_modelo(ui):
    assert "Choose a model first" in ui.post("/api/chat", json={"question": "hola"}).json()["error"]
    ui.post("/api/llm", json={"provider": "local", "model": "m"})
    steps = ask(ui, "¿ofensas?")
    assert [s["type"] for s in steps] == ["tool", "answer"] and "list_offenses" in steps[-1]["summary"]
    result = next(m for m in ui.state.llm.seen[-1] if m["role"] == "tool")
    data = json.loads(result["content"])
    assert data["returned"] == len(data["rows"]) == 50 == data["next_offset"] and data["columns"][0] == "id"
    assert "RESULTADO CORTADO" not in result["content"] and "1-50 de 54" in data["note"]
    size = len(ui.state.messages)
    assert ask(ui, "falla") == [{"type": "error", "text": "Fallo simulado"}]
    assert len(ui.state.messages) == size and ui.state.busy is False
    ui.post("/api/llm", json={"provider": "openai", "model": "m", "accept_cloud": True})
    assert [m["role"] for m in ui.state.messages] == ["system"]


def test_el_tiempo_maximo_se_elige_en_la_pagina(ui, monkeypatch):
    assert ui.get("/api/status").json()["aql_timeout"] == 60
    seen = []
    call_tool = ui.state.session.call_tool

    async def spy(name, arguments):
        seen.append(arguments.get("timeout_seconds"))
        return await call_tool(name, arguments)

    monkeypatch.setattr(ui.state.session, "call_tool", spy)
    ui.post("/api/events", json={})
    ui.post("/api/events", json={"timeout": 1800})
    assert seen == [60, 1800]
    for bad in (5, 1801, "60", True):
        assert "between 10 and 1800" in ui.post("/api/events", json={"timeout": bad}).json()["error"]
    assert "timeout_seconds" not in json.dumps(next(t for t in ui.state.tools if t["function"]["name"] == "run_aql")["function"]["parameters"])


def test_archivos_estaticos(ui):
    assert ui.get("/static/app.js").headers["content-type"].startswith("text/javascript")
    assert ui.get("/static/index.html").status_code == 404 and ui.get("/static/..%2Fapp.py").status_code == 404


def test_idioma_de_errores_y_del_chat(ui):
    spanish = {"X-QRadar-Lang": "es"}
    assert ui.post("/api/events", json={"query": "DROP"}, headers=spanish).json()["error"].startswith("Solo se permiten")
    ui.post("/api/llm", json={"provider": "local", "model": "m"}, headers=spanish)
    assert "Eres un analista" in ui.state.messages[0]["content"]
    # Si se cambia el idioma antes de la primera pregunta, el chat usa el nuevo.
    assert ask(ui, "offenses?")[-1]["summary"].startswith("[Queried: list_offenses")
    assert "You are a security analyst" in ui.state.messages[0]["content"]


@pytest.mark.parametrize("window", WINDOWS)
def test_aql_de_los_filtros_pasa_las_guardas(window):
    query = events_aql({"window": window, "ip": "192.0.2.1", "user": "DOMINIO\\ana", "name": "fallido", "limit": 5000})
    assert sanitize_aql(query, 1000, 7) == query and "LIMIT 500" in query


@pytest.mark.parametrize("filters", [{"user": "x' OR '1'='1"}, {"name": "a;b"}, {"ip": "192.0.2.1' OR 1=1"}, {"window": "99d"}, {"limit": "x"}])
def test_filtros_peligrosos_rechazados(filters):
    with pytest.raises(ValueError):
        events_aql(filters)


@pytest.mark.parametrize("url", ["http://api.example/v1", "https://u:p@api.example", "https://api.example/?k=1", ""])
def test_direccion_de_nube_exige_https(url):
    with pytest.raises(lc.LocalChatError):
        pv.check_cloud_url(url)


async def two_rounds(llm):
    fake, messages = lc._FakeSession(), lc.new_conversation()
    answer = await lc.ask(llm, fake, fake.tools, messages, "¿ofensas?", lambda step: None)
    await lc.ask(llm, fake, fake.tools, messages, "¿y ahora?", lambda step: None)
    return answer, fake, messages


async def test_openai_devuelve_el_razonamiento_y_reintenta_sin_include():
    seen = []
    reasoning = {"type": "reasoning", "id": "r", "encrypted_content": "x"}
    text = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Listo"}]}

    def handler(request):
        body = json.loads(request.content)
        if "include" in body:
            return httpx.Response(400, json={"error": {"message": "Encrypted content is not supported with this model."}})
        seen.append(body)
        first = [reasoning, {"type": "function_call", "id": "f", "call_id": "c", "name": "list_offenses", "arguments": "{}"}]
        return httpx.Response(200, json={"status": "completed", "output": first if len(seen) == 1 else [text]})

    llm = pv.OpenAILLM(lc.LLMSettings(url="https://api.openai.com/v1", model="m", api_key="k", **pv.CLOUD_LIMITS), httpx.MockTransport(handler))
    answer, fake, _ = await two_rounds(llm)
    assert answer == "Listo" and fake.calls == [("list_offenses", {})]
    assert seen[0]["store"] is False and seen[0]["tools"][0]["name"] == "list_offenses"
    assert [i.get("type") or i["role"] for i in seen[1]["input"]] == ["user", "reasoning", "function_call", "function_call_output"]
    assert text in seen[2]["input"]


def claude(replies, seen):
    replies = iter(replies)

    def handler(request):
        seen.append(json.loads(request.content))
        content, stop = next(replies)
        return httpx2.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": "x", "content": content,
                                          "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

    client = anthropic.AsyncAnthropic(api_key="k", base_url="https://api.anthropic.com",
                                      http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    return pv.ClaudeLLM(lc.LLMSettings(url="https://api.anthropic.com", model="claude-opus-5-6", **pv.CLOUD_LIMITS), client)


THINKING = {"type": "thinking", "thinking": "", "signature": "firma"}
USE = {"type": "tool_use", "id": "t", "name": "list_offenses", "input": {}}


async def test_claude_reenvia_su_respuesta_intacta():
    seen = []
    done = ([{"type": "text", "text": "Listo"}], "end_turn")
    answer, fake, messages = await two_rounds(claude([([THINKING, USE], "tool_use"), done, done], seen))
    assert answer == "Listo" and fake.calls == [("list_offenses", {})]
    sent = seen[1]["messages"]
    assert sent[1]["content"] == [THINKING, USE] and sent[2]["content"][0]["tool_use_id"] == "t"
    assert seen[0]["fallbacks"] == "default" and seen[0]["system"] == seen[2]["system"]
    # Al recortar el historial, el razonamiento firmado deja de ser válido y no se reenvía.
    lc.compact(messages, 10)
    assert not any("native" in m for m in messages) and "firma" not in json.dumps(pv.claude_messages(messages[1:]))


async def test_claude_rechazo_y_cambio_de_modelo():
    fake = lc._FakeSession()
    with pytest.raises(lc.LocalChatError, match="filtros"):
        await lc.ask(claude([([], "refusal")], []), fake, fake.tools, lc.new_conversation(), "x")
    text, switch = {"type": "text", "text": "a"}, {"type": "fallback"}
    assert pv._after_fallback([THINKING, text, USE, switch, THINKING, USE]) == [text, switch, THINKING, USE]
