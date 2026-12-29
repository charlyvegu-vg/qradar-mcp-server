"""Interfaz web local: ofensas, logs, fuentes y reference sets, con un chat que usa el modelo que elijas.

    python -m qradar_mcp.web          # con tu QRadar (configuración de .env)
    python -m qradar_mcp.web --demo   # con datos ficticios

Solo escucha en 127.0.0.1. Las claves que se escriben en la página quedan en memoria y se pierden al cerrar.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import secrets
import socket
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, AsyncIterator

import anyio
import uvicorn
from dotenv import dotenv_values
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import ElicitResult
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .. import local_chat as lc
from ..chat_session import LIMITS, ChatSession
from ..confirm import OWN_CLIENT, WRITE_TOOLS
from ..providers import PROVIDERS, Provider, build_llm
from .events import events_aql
from .i18n import LANGUAGE_REMINDER, PROMPTS, translate, translate_answer

STATIC = Path(__file__).parent / "static"
MAX_QUESTION = 8_000
MIN_TIMEOUT, MAX_TIMEOUT = 10, 1_800  # segundos de una búsqueda de logs
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class State:
    def __init__(self, params: StdioServerParameters, demo: bool, values: dict[str, str | None]):
        self.params = params
        self.demo = demo
        self.session: Any = None
        self.tools: list[dict[str, Any]] = []
        self.urls = {p.id: p.url for p in PROVIDERS.values()}
        self.urls["local"] = values.get("QRADAR_LLM_URL") or self.urls["local"]
        self.urls["custom"] = values.get("QRADAR_CUSTOM_LLM_URL") or ""
        self.keys = {p.id: (values.get(p.key_env) or "").strip() for p in PROVIDERS.values()}
        raw = (values.get("QRADAR_AQL_TIMEOUT_SECONDS") or "").strip()
        self.aql_timeout = min(max(int(raw), MIN_TIMEOUT), MAX_TIMEOUT) if raw.isdigit() else 60
        self.local_model = values.get("QRADAR_LLM_MODEL") or ""
        self.provider: Provider | None = None
        self.llm: Any = None
        self.messages: list[dict[str, Any]] = []
        self.busy = False
        self.report: Any = None  # envía un paso a la página mientras el chat responde
        self.pending: tuple[str, asyncio.Future[bool]] | None = None  # cambio que espera a la persona

    async def confirm(self, context: Any, params: Any) -> ElicitResult:
        """El servidor MCP pide confirmar un cambio: se muestra en el chat y se espera al botón."""
        if not self.report:
            return ElicitResult(action="decline")
        change_id, future = secrets.token_urlsafe(16), asyncio.get_running_loop().create_future()
        self.pending = change_id, future
        self.report({"type": "confirm", "id": change_id, "change": json.loads(params.message)})
        try:
            return ElicitResult(action="accept", content={"confirm": await future})
        finally:
            self.pending = None

    def end_chat(self) -> None:
        """Al terminar o detener el chat, un cambio sin confirmar queda rechazado."""
        self.report = None
        if self.pending and not self.pending[1].done():
            self.pending[1].set_result(False)

    def public(self) -> dict[str, Any]:
        """Estado para la página. De las claves solo se dice si existen."""
        return {
            "demo": self.demo,
            "providers": [
                {"id": p.id, "label": p.label, "cloud": p.cloud, "url": self.urls[p.id], "editable_url": p.editable_url,
                 "needs_key": p.needs_key, "has_key": bool(self.keys[p.id]), "key_env": p.key_env}
                for p in PROVIDERS.values()
            ],
            "local_model": self.local_model,
            "aql_timeout": self.aql_timeout,
            "llm": {"provider": self.provider.id, "label": self.provider.label, "cloud": self.provider.cloud, "model": self.llm.model}
            if self.provider
            else None,
        }

    def candidate(self, body: dict[str, Any]) -> tuple[Provider, Any]:
        provider = PROVIDERS.get(str(body.get("provider")))
        if not provider:
            raise lc.LocalChatError("Proveedor no válido.")
        url = str(body.get("url") or "").strip().rstrip("/") if provider.editable_url else ""
        url = url or self.urls[provider.id]
        key = str(body.get("key") or "").strip()
        if not key and url == self.urls[provider.id].rstrip("/"):
            key = self.keys[provider.id]  # una clave guardada nunca se envía a otra dirección
        if not (key.isascii() and key.isprintable()):
            raise lc.LocalChatError("La clave contiene caracteres no válidos.")
        llm = build_llm(provider, url, str(body.get("model") or ""), key)
        self.urls[provider.id], self.keys[provider.id] = url, key
        return provider, llm


def tool_data(result: Any) -> Any:
    text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
    if result.is_error:
        raise lc.LocalChatError(re.sub(r"^Error executing tool \w+:\s*", "", text) or "La consulta falló.")
    try:
        return json.loads(text)
    except ValueError:
        structured = result.structured_content or {}
        return structured.get("result", structured)


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise lc.LocalChatError("Petición no válida.")
    return body


def language(request: Request) -> str:
    return "es" if request.headers.get("x-qradar-lang") == "es" else "en"


async def cancel(task: asyncio.Task[Any]) -> None:
    """Cancela la tarea y espera a que avise al servidor MCP, para que la búsqueda se detenga en QRadar.

    Sin el escudo, la desconexión del navegador volvería a cancelar la tarea antes de que envíe ese aviso.
    """
    task.cancel()
    with anyio.CancelScope(shield=True):
        await asyncio.gather(task, return_exceptions=True)


def aql_timeout(state: State, body: dict[str, Any]) -> int:
    """Segundos elegidos en la página, o los de .env si no se eligió nada."""
    value = body.get("timeout")
    if value is None:
        return state.aql_timeout
    if type(value) is not int or not MIN_TIMEOUT <= value <= MAX_TIMEOUT:
        raise lc.LocalChatError(f"El tiempo máximo debe estar entre {MIN_TIMEOUT} y {MAX_TIMEOUT} segundos.")
    return value


async def status(request: Request) -> Response:
    return JSONResponse(request.app.state.ui.public())


async def tool(request: Request) -> Response:
    """Ejecuta una herramienta de lectura del servidor MCP. Los cambios solo se hacen desde el chat."""
    state, body = request.app.state.ui, await _json(request)
    name, arguments = body.get("name"), body.get("arguments") or {}
    if name not in {t["function"]["name"] for t in state.tools} or not isinstance(arguments, dict):
        raise lc.LocalChatError("Consulta no válida.")
    if name in WRITE_TOOLS:
        raise lc.LocalChatError("Los cambios se piden en el chat.")
    return JSONResponse(tool_data(await state.session.call_tool(name, arguments)))


async def events(request: Request) -> Response:
    state, body = request.app.state.ui, await _json(request)
    try:
        query = str(body.get("query") or "").strip() or events_aql(body)
    except ValueError as exc:
        raise lc.LocalChatError(str(exc)) from exc
    arguments = {"query": query, "max_rows": 500, "timeout_seconds": aql_timeout(state, body)}
    lang = language(request)

    async def stream() -> AsyncIterator[str]:
        # Espacios mientras se espera: el navegador no corta la petición y, si se abandona, se cancela en QRadar.
        task = asyncio.create_task(state.session.call_tool("run_aql", arguments))
        try:
            yield " "
            while not (await asyncio.wait({task}, timeout=5))[0]:
                yield " "
            try:
                yield json.dumps(tool_data(task.result()), ensure_ascii=False)
            except lc.LocalChatError as exc:
                yield json.dumps({"error": translate(str(exc), lang)}, ensure_ascii=False)
            except Exception as exc:
                yield json.dumps({"error": translate(f"Error inesperado ({type(exc).__name__}).", lang)})
        finally:
            await cancel(task)

    return StreamingResponse(stream(), media_type="application/json")


async def models(request: Request) -> Response:
    _, llm = request.app.state.ui.candidate(await _json(request))
    try:
        return JSONResponse({"models": await llm.list_models()})
    finally:
        await llm.aclose()


async def select_llm(request: Request) -> Response:
    state, body = request.app.state.ui, await _json(request)
    if state.busy:
        raise lc.LocalChatError("Espera a que termine la respuesta actual.")
    provider = PROVIDERS.get(str(body.get("provider")))
    if provider and provider.cloud and body.get("accept_cloud") is not True:
        raise lc.LocalChatError("Confirma que aceptas enviar datos de QRadar a este servicio.")
    if not str(body.get("model") or "").strip():
        raise lc.LocalChatError("Elige un modelo.")
    provider, llm = state.candidate(body)
    old, state.provider, state.llm = state.llm, provider, llm
    # Conversación nueva: lo hablado con un modelo no se envía a otro.
    state.messages = lc.new_conversation(PROMPTS[language(request)])
    if old:
        await old.aclose()
    return JSONResponse(state.public())


async def confirm(request: Request) -> Response:
    """Respuesta de la persona a un cambio. El id es de un solo uso: no vale para otro cambio."""
    state, body = request.app.state.ui, await _json(request)
    if not state.pending or state.pending[0] != body.get("id") or state.pending[1].done():
        raise lc.LocalChatError("Esa confirmación ya no está pendiente.")
    state.pending[1].set_result(body.get("accept") is True)
    return JSONResponse({"ok": True})


async def reset(request: Request) -> Response:
    state = request.app.state.ui
    if state.busy:
        raise lc.LocalChatError("Espera a que termine la respuesta actual.")
    state.messages = lc.new_conversation(PROMPTS[language(request)])
    return JSONResponse({"ok": True})


async def chat(request: Request) -> Response:
    state, body = request.app.state.ui, await _json(request)
    question = str(body.get("question") or "").strip()
    if not question or len(question) > MAX_QUESTION:
        raise lc.LocalChatError(f"Escribe una pregunta de hasta {MAX_QUESTION} caracteres.")
    if not state.llm:
        raise lc.LocalChatError("Elige primero un modelo.")
    lang, timeout = language(request), aql_timeout(state, body)
    prompt = question + LANGUAGE_REMINDER if lang == "en" else question
    if len(state.messages) == 1 and not state.busy:  # sin preguntas aún: usa el idioma actual de la página
        state.messages = lc.new_conversation(PROMPTS[lang])

    async def stream() -> AsyncIterator[str]:
        if state.busy:
            yield json.dumps({"type": "error", "text": translate("Espera a que termine la respuesta actual.", lang)}) + "\n"
            return
        state.busy = True
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        session = ChatSession(
            state.session, state.tools, LIMITS[state.provider.cloud], state.llm.settings.max_result_chars, timeout
        )

        def report(step: dict[str, Any]) -> None:
            if step["type"] in {"tool_error", "change"}:
                step = {**step, "text": translate(step["text"], lang)[:300]}
            queue.put_nowait(step)

        state.report = report

        async def work() -> None:
            before = list(state.messages)
            done = False
            try:
                answer = await lc.ask(state.llm, session, state.tools, state.messages, prompt, report)
                done = True
                queue.put_nowait({"type": "answer", "text": translate_answer(answer, lang), "summary": translate(lc.tools_used(state.messages), lang)})
            except lc.LocalChatError as exc:
                queue.put_nowait({"type": "error", "text": translate(str(exc), lang)})
            except Exception as exc:
                queue.put_nowait({"type": "error", "text": translate(f"Error inesperado ({type(exc).__name__}).", lang)})
            finally:
                if not done:
                    state.messages = before
                queue.put_nowait(None)

        task = asyncio.create_task(work())
        try:
            while (step := await queue.get()) is not None:
                yield json.dumps(step, ensure_ascii=False) + "\n"
        finally:  # también si se pulsa Detener o se cierra la página
            state.end_chat()
            await cancel(task)
            state.busy = False

    return StreamingResponse(stream(), media_type="application/x-ndjson")


async def known_error(request: Request, exc: Exception) -> Response:
    return JSONResponse({"error": translate(str(exc), language(request))}, status_code=400)


class LocalOnly:
    """Rechaza peticiones de otras páginas web: exige el Host local y, en la API, el token de esta sesión."""

    def __init__(self, app: Any, hosts: set[str], token: str):
        self.app, self.hosts, self.token = app, hosts, token

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        token = request.headers.get("x-qradar-token", "")
        if request.headers.get("host") not in self.hosts:
            return await Response("Address not allowed", 403)(scope, receive, send)
        if scope["path"].startswith("/api/") and not secrets.compare_digest(token.encode(), self.token.encode()):
            return await JSONResponse({"error": translate("La sesión caducó. Recarga la página.", language(request))}, 403)(scope, receive, send)

        async def send_with_headers(message: Any) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(state: State, port: int) -> Any:
    token = secrets.token_urlsafe(32)
    page = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{token}}", token)

    # Se leen al arrancar: actualizar el código no afecta a una interfaz que ya está abierta.
    types = {".js": "text/javascript", ".css": "text/css"}
    files = {f.name: (f.read_bytes(), types[f.suffix]) for f in STATIC.iterdir() if f.suffix in types}

    async def index(request: Request) -> Response:
        return HTMLResponse(page)

    async def static(request: Request) -> Response:
        found = files.get(request.path_params["name"])
        return Response(found[0], media_type=found[1]) if found else Response(status_code=404)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with stdio_client(state.params) as (read, write), ClientSession(read, write, elicitation_callback=state.confirm) as session:
            await session.initialize()
            state.session = session
            state.tools = [lc.to_openai_tool(t) for t in (await session.list_tools()).tools]
            try:
                yield
            finally:
                if state.llm:
                    await state.llm.aclose()

    app = Starlette(
        routes=[
            Route("/", index),
            Route("/api/status", status),
            *(Route(f"/api/{name}", handler, methods=["POST"]) for name, handler in (
                ("tool", tool), ("events", events), ("models", models), ("llm", select_llm), ("reset", reset), ("chat", chat), ("confirm", confirm))),
            Route("/static/{name}", static),
        ],
        exception_handlers={lc.LocalChatError: known_error},
        lifespan=lifespan,
    )
    app.state.ui = state
    return LocalOnly(app, {f"127.0.0.1:{port}", f"localhost:{port}"}, token)


def server_params(demo: bool) -> StdioServerParameters:
    module = "qradar_mcp.demo_server" if demo else "qradar_mcp.server"
    env = {"QRADAR_MAX_ITEMS": "500", "QRADAR_AQL_TIMEOUT_MAX_SECONDS": str(MAX_TIMEOUT), **os.environ, OWN_CLIENT: "1"}
    return StdioServerParameters(
        command=sys.executable, args=["-m", module], env=env, cwd=lc.ROOT
    )


def port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Interfaz web local para QRadar")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="usa datos ficticios, sin conectarse a QRadar")
    parser.add_argument("--no-browser", action="store_true", help="no abre el navegador")
    args = parser.parse_args()
    if port_in_use(args.port):  # si no, el navegador abriría la interfaz anterior
        parser.exit(1, f"""El puerto {args.port} ya está en uso, probablemente por otra interfaz abierta.
Ciérrala con Ctrl+C en su terminal, o con este comando de PowerShell, y vuelve a intentarlo:
  Stop-Process -Id (Get-NetTCPConnection -LocalPort {args.port} -State Listen).OwningProcess
También puedes usar otro puerto, por ejemplo: --port {args.port + 1}
""")
    state = State(server_params(args.demo), args.demo, {**dotenv_values(lc.ROOT / ".env"), **os.environ})
    url = f"http://127.0.0.1:{args.port}"
    print(f"Interfaz de QRadar en {url} (Ctrl+C para cerrar)", flush=True)
    if not args.no_browser:
        timer = threading.Timer(3, webbrowser.open, [url])
        timer.daemon = True
        timer.start()
    # Sin log de accesos. Solo loopback: la interfaz no se ofrece a la red.
    uvicorn.run(create_app(state, args.port), host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
