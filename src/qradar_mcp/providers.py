"""Modelos que puede usar el chat de la interfaz web: local, ChatGPT, Claude u otro servicio compatible.

Todos ofrecen lo mismo que local_chat.LLM (list_models, complete, aclose), así que comparten su bucle de
herramientas. Las respuestas de complete() usan el formato de mensajes de OpenAI; `native` conserva la
respuesta original cuando el servicio exige recibirla intacta en la siguiente llamada.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import anthropic
import httpx

from .local_chat import LLM, LLMSettings, LocalChatError, check_local_model, check_local_url

CLOUD_LIMITS = {"timeout_seconds": 300, "max_result_chars": 30_000, "max_history_chars": 200_000}
MAX_TOKENS = 16_000


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    cloud: bool
    url: str
    key_env: str
    needs_key: bool
    editable_url: bool = False


PROVIDERS = {
    p.id: p
    for p in (
        Provider("local", "Local model", False, "http://127.0.0.1:1234/v1", "QRADAR_LLM_API_KEY", False, True),
        Provider("openai", "ChatGPT (OpenAI)", True, "https://api.openai.com/v1", "OPENAI_API_KEY", True),
        Provider("claude", "Claude (Anthropic)", True, "https://api.anthropic.com", "ANTHROPIC_API_KEY", True),
        Provider("custom", "Other web service", True, "", "QRADAR_CUSTOM_LLM_API_KEY", False, True),
    )
}


def check_cloud_url(url: str) -> str:
    """Exige HTTPS: la clave y los datos de QRadar viajan a ese servicio."""
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query or parts.fragment:
        raise LocalChatError("La dirección debe empezar por https:// y no llevar usuario ni parámetros.")
    return url


class CompatLLM(LLM):
    """Servicio en la nube con la API Chat Completions (Gemini, OpenRouter, Mistral...)."""

    def __init__(self, settings: LLMSettings, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(settings, transport)
        self.host = urlsplit(settings.url).hostname

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._http.request(method, f"{self.settings.url}/{path}", **kwargs)
        except httpx.TimeoutException as exc:
            raise LocalChatError(f"{self.host} no respondió a tiempo.") from exc
        except httpx.HTTPError as exc:
            raise LocalChatError(f"No hay conexión con {self.host} ({type(exc).__name__}).") from exc
        if response.status_code in {401, 403}:
            raise LocalChatError(f"{self.host} rechazó la clave ({response.status_code}).")
        if response.status_code == 429:
            raise LocalChatError(f"{self.host}: límite de uso alcanzado o cuenta sin saldo.")
        if response.status_code != 200:
            raise LocalChatError(f"{self.host} respondió {response.status_code}: {_error_text(response)}")
        try:
            return response.json()
        except ValueError as exc:
            raise LocalChatError(f"{self.host} devolvió una respuesta que no es JSON.") from exc

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        # Sin temperature: varios modelos de razonamiento la rechazan.
        body: dict[str, Any] = {"model": self.model, "messages": messages, "stream": False}
        if tools:
            body["tools"] = tools
        data = await self._request("POST", "chat/completions", json=body)
        try:
            return data["choices"][0]["message"]
        except (KeyError, IndexError) as exc:
            raise LocalChatError("El modelo devolvió una respuesta vacía.") from exc


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        return str(error["message"] if isinstance(error, dict) else error)[:300]
    except (ValueError, KeyError, TypeError):
        return response.text[:300]


# Modelos de OpenAI que no sirven para un chat con herramientas.
_NOT_CHAT_RE = re.compile(
    r"embed|whisper|tts|audio|realtime|transcri|image|dall-e|sora|moderation|search|instruct|babbage|davinci|gpt-3", re.I
)


class OpenAILLM(CompatLLM):
    """ChatGPT con la API Responses, que los modelos recientes exigen para usar herramientas."""

    encrypted_reasoning = True

    async def list_models(self) -> list[str]:
        data = (await self._request("GET", "models")).get("data") or []
        data.sort(key=lambda m: m.get("created") or 0, reverse=True)
        return [m["id"] for m in data if not _NOT_CHAT_RE.search(m["id"])]

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for message in messages[1:]:
            if message["role"] == "tool":
                items.append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": message["content"]})
            elif message.get("native"):
                items += message["native"]
            else:
                if message["content"]:
                    items.append({"role": message["role"], "content": message["content"]})
                for call in message.get("tool_calls") or []:
                    items.append({"type": "function_call", "call_id": call["id"], **call["function"]})
        body = {
            "model": self.model,
            "instructions": messages[0]["content"],
            "input": items,
            "tools": [{"type": "function", "strict": False, **t["function"]} for t in tools],
            "store": False,  # OpenAI no guarda la conversación como objeto recuperable
        }
        if self.encrypted_reasoning:
            body["include"] = ["reasoning.encrypted_content"]
        try:
            data = await self._request("POST", "responses", json=body)
        except LocalChatError as exc:
            # Los modelos sin razonamiento no admiten `include`.
            if not self.encrypted_reasoning or "encrypted" not in str(exc).lower():
                raise
            self.encrypted_reasoning = False
            return await self.complete(messages, tools)
        output = data.get("output") or []
        parts = [c for item in output if item.get("type") == "message" for c in item.get("content") or []]
        text = "".join(c.get("text") or c.get("refusal") or "" for c in parts)
        calls = [
            {"id": i["call_id"], "type": "function", "function": {"name": i["name"], "arguments": i["arguments"]}}
            for i in output
            if i.get("type") == "function_call"
        ]
        if data.get("status") == "incomplete":
            if not text:
                raise LocalChatError("ChatGPT no terminó la respuesta. Prueba con una pregunta más concreta.")
            return {"content": text + "\n\n[Respuesta cortada por longitud.]"}
        return {"content": text, "tool_calls": calls, "native": output}


# Modelos que aceptan que otro Claude responda si su filtro de seguridad rechaza la petición. Las preguntas de
# un SIEM hablan de ataques, así que un falso positivo es posible.
_FALLBACK_MODELS = re.compile(r"claude-(opus-5(-[56])?|sonnet-5-[56]|fable-5(-[12])?)$")
DEFAULT_CLAUDE = "claude-opus-5-6"


class ClaudeLLM:
    def __init__(self, settings: LLMSettings, client: anthropic.AsyncAnthropic | None = None):
        self.settings = settings
        self.model = settings.model
        self._client = client or anthropic.AsyncAnthropic(
            api_key=settings.api_key, base_url=settings.url, timeout=settings.timeout_seconds
        )

    async def aclose(self) -> None:
        await self._client.close()

    async def list_models(self) -> list[str]:
        try:
            names = [m.id async for m in self._client.models.list()]
        except anthropic.APIError as exc:
            raise _claude_error(exc) from exc
        return sorted(names, key=lambda n: n != DEFAULT_CLAUDE)

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if _FALLBACK_MODELS.fullmatch(self.model):
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            response = await self._client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=messages[0]["content"],
                messages=claude_messages(messages[1:]),
                tools=[
                    {"name": f["name"], "description": f["description"], "input_schema": f["parameters"]}
                    for f in (t["function"] for t in tools)
                ],
                cache_control={"type": "ephemeral"},
                **extra,
            )
        except anthropic.APIError as exc:
            raise _claude_error(exc) from exc
        blocks = [b.to_dict() for b in response.content]
        text = "".join(b["text"] for b in blocks if b["type"] == "text")
        if response.stop_reason == "refusal":
            raise LocalChatError("Claude rechazó la petición por sus filtros de seguridad. Reformula la pregunta o usa otro modelo.")
        if response.stop_reason == "max_tokens":
            if not text:
                raise LocalChatError("Claude agotó el límite de respuesta. Prueba con una pregunta más concreta.")
            return {"content": text + "\n\n[Respuesta cortada por longitud.]"}
        blocks = _after_fallback(blocks)
        calls = [
            {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
            for b in blocks
            if b["type"] == "tool_use" and response.stop_reason == "tool_use"
        ]
        return {"content": text, "tool_calls": calls, "native": blocks}


def _after_fallback(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Si otro modelo continuó la respuesta, del primero solo se reenvía el texto."""
    last = max((i for i, b in enumerate(blocks) if b["type"] == "fallback"), default=0)
    return [b for i, b in enumerate(blocks) if i >= last or b["type"] in {"text", "fallback"}]


def claude_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}
            if message["content"].startswith("ERROR"):
                block["is_error"] = True
            # Todos los resultados de una misma ronda van en un único mensaje.
            if result and result[-1]["role"] == "user" and isinstance(result[-1]["content"], list):
                result[-1]["content"].append(block)
            else:
                result.append({"role": "user", "content": [block]})
        elif message["role"] == "user":
            result.append({"role": "user", "content": message["content"]})
        elif message.get("native"):
            result.append({"role": "assistant", "content": message["native"]})
        else:
            blocks: list[dict[str, Any]] = [{"type": "text", "text": message["content"]}] if message["content"] else []
            for call in message.get("tool_calls") or []:
                function = call["function"]
                blocks.append({"type": "tool_use", "id": call["id"], "name": function["name"],
                               "input": json.loads(function["arguments"])})
            result.append({"role": "assistant", "content": blocks or "(sin texto)"})
    return result


def _claude_error(exc: anthropic.APIError) -> LocalChatError:
    if isinstance(exc, anthropic.AuthenticationError):
        return LocalChatError("Anthropic rechazó la clave.")
    if isinstance(exc, anthropic.PermissionDeniedError):
        return LocalChatError("La clave de Anthropic no tiene permiso para esto.")
    if isinstance(exc, anthropic.NotFoundError):
        return LocalChatError("Ese modelo de Claude no existe o tu cuenta no lo tiene.")
    if isinstance(exc, anthropic.RateLimitError):
        return LocalChatError("Anthropic: límite de uso alcanzado. Espera un poco.")
    if isinstance(exc, anthropic.APIStatusError):
        return LocalChatError(f"Anthropic respondió {exc.status_code}: {exc.message[:300]}")
    if isinstance(exc, anthropic.APITimeoutError):
        return LocalChatError("Anthropic no respondió a tiempo.")
    return LocalChatError("No hay conexión con Anthropic.")


def build_llm(provider: Provider, url: str, model: str, key: str) -> Any:
    if provider.needs_key and not key:
        raise LocalChatError(f"Falta la clave de {provider.label}.")
    if provider.id == "local":
        return LLM(LLMSettings(url=check_local_url(url), model=check_local_model(model), api_key=key))
    settings = LLMSettings(url=check_cloud_url(url), model=model.strip(), api_key=key, **CLOUD_LIMITS)
    return {"openai": OpenAILLM, "claude": ClaudeLLM, "custom": CompatLLM}[provider.id](settings)
