from __future__ import annotations

import time
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from ..context import get_client
from ..guards import clamp_limit
from ..util import paged, quote_filter, tidy

_BASE = "config/event_sources/log_source_management"
FIELDS = "id,name,description,type_id,enabled,status,last_event_time,creation_date,modified_date"

# Valor de `sort`: clave, si va de mayor a menor y cómo se describe en `note`.
SORTS = {
    "id": (lambda i: i.get("id") or 0, False, "id"),
    "name": (lambda i: (i.get("name") or "").lower(), False, "nombre"),
    "oldest_event": (lambda i: i.get("last_event_time") or 0, False, "último evento, del más antiguo al más reciente"),
    "newest_event": (lambda i: i.get("last_event_time") or 0, True, "último evento, del más reciente al más antiguo"),
    "newest": (lambda i: i.get("creation_date") or 0, True, "fecha de creación, de la más reciente a la más antigua"),
    "oldest": (lambda i: i.get("creation_date") or 0, False, "fecha de creación, de la más antigua a la más reciente"),
}


def _status(item: dict[str, Any]) -> str:
    # QRadar devuelve un objeto {"status": "ERROR", "messages": [...], ...}; se acepta también un texto.
    value = item.get("status")
    if isinstance(value, dict):
        value = value.get("status")
    return str(value or "NA").upper().replace("WARNING", "WARN")


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def list_log_sources(
        name_contains: str | None = None,
        enabled: bool | None = None,
        status: Literal["SUCCESS", "WARN", "ERROR", "NA"] | None = None,
        silent_hours: int | None = None,
        sort: Literal["id", "name", "oldest_event", "newest_event", "newest", "oldest"] = "id",
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Lista log sources de QRadar. Requiere la capacidad Log Sources en el token.

        - status: solo los que están en ese estado, p. ej. ERROR.
        - silent_hours: solo los que llevan al menos N horas sin enviar eventos (incluye los que nunca enviaron).
        - sort: 'oldest_event' pone primero los que llevan más tiempo sin enviar eventos y 'newest_event' los que enviaron
          hace menos. 'newest' y 'oldest' ordenan por fecha de creación.
        - Los filtros y el orden se aplican a todos los log sources. Para ver el resto, repite con offset=next_offset.
        """
        client = get_client()
        limit = clamp_limit(limit, client.settings.max_items)
        filters = []
        if name_contains:
            filters.append(f'name ILIKE "%{quote_filter(name_contains)}%"')
        if enabled is not None:
            filters.append(f"enabled={'true' if enabled else 'false'}")
        offset = max(offset, 0)
        items, capped = await client.get_all(
            f"{_BASE}/log_sources", params={"fields": FIELDS, "filter": " and ".join(filters)}
        )
        if status:
            items = [i for i in items if _status(i) == status]
        if silent_hours is not None:
            since = (time.time() - int(silent_hours) * 3600) * 1000
            items = [i for i in items if (i.get("last_event_time") or 0) <= since]
        key, reverse, order = SORTS[sort]
        items.sort(key=key, reverse=reverse)
        return paged(items[offset : offset + limit], len(items), offset, limit, order, capped)

    @mcp.tool()
    async def get_log_source(log_source_id: int) -> dict[str, Any]:
        """Detalle de un log source por id. Requiere la capacidad Log Sources en el token."""
        page = await get_client().get(f"{_BASE}/log_sources/{int(log_source_id)}", params={"fields": FIELDS})
        return tidy(page.items)
