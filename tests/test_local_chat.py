"""Pruebas del chat local con un modelo simulado y datos ficticios: no se conectan a QRadar ni a un LLM."""

import json
import sys

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from qradar_mcp import local_chat as lc


def fake_llm(replies, seen=None, **settings):
    replies = iter(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "modelo-prueba"}, {"id": "text-embed"}]})
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": next(replies)}]})

    return lc.LLM(lc.LLMSettings(url="http://127.0.0.1:1234/v1", **settings), httpx.MockTransport(handler))


def call(name, arguments, id="c1"):
    return {"content": None, "tool_calls": [
        {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}]}


@pytest.mark.parametrize("url", ["http://127.0.0.1:1234/v1", "http://localhost:11434/v1/", "http://[::1]:1234/v1"])
def test_loopback_permitido(url):
    assert lc.check_local_url(url) == url.rstrip("/")


@pytest.mark.parametrize("url", [
    "http://192.0.2.8:1234/v1", "https://api.openai.com/v1", "http://127.0.0.1.evil.com/v1",
    "http://127.0.0.1@evil.com/v1", "http://localhost.evil.com/v1", "http://0.0.0.0:1234/v1", "",
])
def test_direccion_no_local_rechazada(url):
    with pytest.raises(lc.LocalChatError):
        lc.check_local_url(url)


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "glm-5.4:cloud"])
def test_modelo_en_la_nube_rechazado(model):
    with pytest.raises(lc.LocalChatError):
        lc.check_local_model(model)


def test_no_usa_proxy_del_entorno(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    llm = lc.LLM(lc.LLMSettings(url="http://127.0.0.1:1234/v1"))
    assert llm._http.trust_env is False
    assert not llm._http._mounts


async def test_check_con_datos_ficticios():
    llm = fake_llm([call("list_offenses", '{"min_magnitude": 5}'), {"content": "La offense 90.417."},
                    call("run_aql", '{"query": "SELECT sourceip FROM events WHERE starttime > now() - 24h"}'),
                    call("run_aql", '{"query": "SELECT sourceip FROM events LAST 24 HOURS"}'),
                    {"content": "192.0.2.77"}])
    assert await lc.check(llm) is True


@pytest.mark.parametrize("query", [
    "SELECT * FROM events WHERE starttime > now() - 24h",
    "SELECT * FROM events WHERE starttime > NOW() - INTERVAL '24 hours' LAST 1 HOURS",
    "SELECT * FROM events WHERE starttime > CURRENT_TIMESTAMP",
])
def test_aql_con_tiempo_de_otro_sql_recibe_ayuda(query):
    assert "LAST 24 HOURS" in lc.aql_hint(query)


def test_aql_valido_no_recibe_ayuda():
    assert lc.aql_hint("SELECT sourceip FROM events WHERE starttime > NOW() - 3600000 START '2026-01-01' STOP '2026-01-02'") is None
    assert lc.aql_hint("SELECT sourceip FROM events WHERE starttime > NOW() - 3600000 LIMIT 5 LAST 2 HOURS") is None


def test_los_ejemplos_del_prompt_pasan_las_guardas():
    examples = [line for line in lc.SYSTEM_PROMPT.splitlines() if line.startswith("SELECT ")]
    assert len(examples) == 3
    for example in examples:
        assert lc.sanitize_aql(example, 50, 7) == example
        assert lc.aql_hint(example) is None


async def test_check_falla_si_el_modelo_no_usa_la_herramienta():
    assert await lc.check(fake_llm([{"content": "No hay offenses."}] * 2)) is False


async def test_errores_del_modelo_vuelven_como_resultado():
    seen = []
    llm = fake_llm([call("borrar_todo", "{}"), call("list_offenses", "{mal"), {"content": "ok"}], seen)
    fake = lc._FakeSession()
    assert await lc.ask(llm, fake, fake.tools, lc.new_conversation(), "hola") == "ok"
    results = [m["content"] for m in seen[-1]["messages"] if m["role"] == "tool"]
    assert "no existe la herramienta" in results[0] and "JSON" in results[1]
    assert fake.calls == []


async def test_se_detiene_si_no_termina():
    fake = lc._FakeSession()
    llm = fake_llm([call("list_offenses", "{}")] * lc.MAX_ROUNDS)
    assert "Me detuve" in await lc.ask(llm, fake, fake.tools, lc.new_conversation(), "hola")


def test_compact_conserva_sistema_y_ultima_pregunta():
    messages = [{"role": "system", "content": "s"}]
    for i in range(4):
        messages += [{"role": "user", "content": f"p{i}"}, {"role": "tool", "tool_call_id": "a", "content": "x" * 500},
                     {"role": "tool", "tool_call_id": "b", "content": "y" * 500}]
    lc.compact(messages, 900)
    assert [m["role"] for m in messages] == ["system", "user", "tool", "tool"]
    assert messages[1]["content"] == "p3"
    assert messages[2]["content"].startswith("[Resultado anterior omitido")
    assert messages[3]["content"] == "y" * 500


def test_resultado_largo_avisa_del_corte():
    assert "RESULTADO CORTADO" in lc.shorten("x" * 100, 10)
    assert lc.shorten("x" * 10, 10) == "x" * 10


async def test_con_un_servidor_mcp_real_y_datos_ficticios(tmp_path):
    script = tmp_path / "servidor.py"
    script.write_text(
        "from mcp.server.mcpserver import MCPServer\n"
        "mcp = MCPServer('ficticio')\n"
        "@mcp.tool()\n"
        "async def suma(a: int, b: int) -> int:\n    'Suma'\n    return a + b\n"
        "mcp.run()\n", encoding="utf-8")
    seen = []
    llm = fake_llm([call("suma", '{"a": 2, "b": 40}'), call("suma", '{"a": "x"}', "c2"), {"content": "42"}], seen)
    async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(script)])) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = [lc.to_openai_tool(t) for t in (await session.list_tools()).tools]
            assert tools[0]["function"]["parameters"]["required"] == ["a", "b"]
            assert await lc.ask(llm, session, tools, lc.new_conversation(), "¿2+40?") == "42"
    results = [m["content"] for m in seen[-1]["messages"] if m["role"] == "tool"]
    assert results[0] == "42" and results[1].startswith("ERROR")


async def test_el_resumen_dice_que_se_consulto_de_verdad():
    fake, messages = lc._FakeSession(), lc.new_conversation()
    llm = fake_llm([call("list_offenses", "{}"), {"content": "Revisé los eventos."}, {"content": "Hola."}])
    await lc.ask(llm, fake, fake.tools, messages, "triage")
    assert lc.tools_used(messages) == "[Consultado: list_offenses. No se consultaron eventos (run_aql).]"
    await lc.ask(llm, fake, fake.tools, messages, "hola")
    assert "Sin consultas" in lc.tools_used(messages)
