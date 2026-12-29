"""La sesión MCP que ve el chat. Hace que quepan más elementos por consulta en el contexto del modelo.

Los modelos pequeños suelen responder con la primera página aunque haya más, así que la primera página debe
traer lo más posible: las listas largas se envían como tabla, solo con los campos principales.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.types import CallToolResult, TextContent

from .tools.log_sources import _status
from .util import paged

# Según si el modelo está en la nube. max_rows es de run_aql; limit, del resto.
LIMITS = {False: {"limit": 50, "max_rows": 50}, True: {"limit": 200, "max_rows": 200}}
FULL_ITEMS = 5  # hasta aquí se envían todos los campos
SORTED_ITEMS = 5  # si el modelo pide un orden y no dice cuántos
COLUMNS = {
    "list_offenses": ("id", "description", "magnitude", "status", "offense_source", "event_count", "start_time", "last_updated_time"),
    "list_log_sources": ("id", "name", "enabled", "status", "last_event_time"),
    "list_reference_sets": ("name", "element_type", "number_of_elements", "creation_time"),
    "get_reference_set": ("value", "last_seen"),
}


def _cell(name: str, item: dict[str, Any], column: str) -> Any:
    if column == "status" and name == "list_log_sources":
        return _status(item)
    value = item.get(column)
    # 2026-01-31T10:20:30+00:00 -> 2026-01-31 10:20 (la tabla indica que es UTC)
    if isinstance(value, str) and (column.endswith("_time") or column == "last_seen") and value.endswith("+00:00"):
        return value[:16].replace("T", " ")
    return value


def _as_table(name: str, data: dict[str, Any], budget: int) -> dict[str, Any]:
    columns, items = COLUMNS[name], data["items"]
    rows = [[_cell(name, i, c) for c in columns] for i in items]
    used, fit = 1_000, 0  # reserva para el aviso y los demás campos
    for row in rows:
        used += len(json.dumps(row, ensure_ascii=False)) + 2
        if used > budget and fit:
            break
        fit += 1
    # Se rehace el aviso: si se recortan filas, el total y el siguiente offset deben seguir siendo exactos.
    page = paged(rows[:fit], data.get("total"), data["offset"], fit if fit < len(rows) or "next_offset" in data else fit + 1,
                 data.get("sorted_by"), data.get("capped", False))
    page.pop("items")
    rest = {k: v for k, v in data.items() if k not in {"items", "note", "next_offset", "truncated", "returned"}}
    return {**rest, **page, "dates": "UTC", "columns": list(columns), "rows": rows[:fit]}


class ChatSession:
    def __init__(self, session: Any, tools: list[dict[str, Any]], limits: dict[str, int], budget: int, aql_timeout: int | None = None):
        self._session, self._budget, self._aql_timeout = session, budget, aql_timeout
        self._limits = {
            t["function"]["name"]: {k: v for k, v in limits.items() if k in t["function"]["parameters"].get("properties", {})}
            for t in tools
        }

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        arguments = dict(arguments)
        if "sort" in arguments and "limit" in self._limits.get(name, {}):
            # Con un orden suele preguntar por los primeros; una tabla larga distrae a los modelos pequeños.
            arguments.setdefault("limit", SORTED_ITEMS)
        for key, maximum in self._limits.get(name, {}).items():
            value = arguments.get(key)
            if value is None or (isinstance(value, int) and not 0 < value <= maximum):
                arguments[key] = maximum
        if name == "run_aql":
            arguments["timeout_seconds"] = self._aql_timeout
        result = await self._session.call_tool(name, arguments)
        if result.is_error or name not in COLUMNS:
            return result
        try:
            data = json.loads("".join(getattr(c, "text", "") for c in result.content))
        except ValueError:
            return result
        if len(data.get("items") or []) <= FULL_ITEMS:
            return result
        text = json.dumps(_as_table(name, data, self._budget), ensure_ascii=False)
        return CallToolResult(content=[TextContent(type="text", text=text)])
