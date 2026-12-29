from __future__ import annotations

import time
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from ..context import get_client
from ..guards import clamp_limit
from ..util import paged, tidy

LIST_FIELDS = (
    "id,description,status,magnitude,severity,credibility,relevance,offense_type,"
    "offense_source,event_count,flow_count,start_time,last_updated_time,assigned_to,categories"
)
DETAIL_FIELDS = (
    LIST_FIELDS + ",follow_up,protected,close_time,closing_reason_id,source_count,"
    "local_destination_count,source_address_ids,local_destination_address_ids,"
    "log_sources(id,name,type_name),rules(id,type),domain_id,username_count,device_count"
)

# Valor de `sort`: orden que se pide a QRadar y cómo se describe en `note`.
# QRadar no ordena por event_count: esos dos se ordenan aquí, tras leer la lista completa.
SORTS = {
    "last_updated": ("-last_updated_time", "última actualización, de la más reciente a la más antigua"),
    "oldest_update": ("+last_updated_time", "última actualización, de la más antigua a la más reciente"),
    "newest": ("-start_time", "fecha de creación, de la más reciente a la más antigua"),
    "oldest": ("+start_time", "fecha de creación, de la más antigua a la más reciente"),
    "magnitude": ("-magnitude", "magnitud, de mayor a menor"),
    "lowest_magnitude": ("+magnitude", "magnitud, de menor a mayor"),
    "event_count": ("-last_updated_time", "número de eventos, de mayor a menor"),
    "fewest_events": ("-last_updated_time", "número de eventos, de menor a mayor"),
    "id": ("-id", "id, de mayor a menor"),
}


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def list_offenses(
        status: Literal["OPEN", "HIDDEN", "CLOSED", "ANY"] = "OPEN",
        min_magnitude: int | None = None,
        updated_last_hours: int | None = None,
        created_last_hours: int | None = None,
        text: str | None = None,
        sort: Literal[
            "last_updated", "oldest_update", "newest", "oldest", "magnitude", "lowest_magnitude",
            "event_count", "fewest_events", "id",
        ] = "last_updated",
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Lista offenses de QRadar con filtros.

        - status: OPEN (por defecto), HIDDEN, CLOSED o ANY.
        - min_magnitude: magnitud mínima (1-10).
        - updated_last_hours / created_last_hours: solo las actualizadas / creadas en las últimas N horas.
        - text: filtra por texto en la descripción, sobre todas las offenses que cumplen los demás filtros.
        - sort: ordena TODAS las offenses, no solo la página. 'newest' = última creada, 'oldest' = más antigua (primera creada),
          'last_updated' = última actualizada (no es lo mismo que creada), 'oldest_update' = más tiempo sin actualizarse,
          'magnitude' / 'lowest_magnitude' = mayor / menor magnitud, 'event_count' / 'fewest_events' = más / menos eventos.
        - Para "la última" o "la más antigua" incluyendo cerradas, usa status ANY.
        - limit/offset: paginación. `total` cuenta todas las que cumplen los filtros. Para ver el resto, repite con offset=next_offset.
        """
        client = get_client()
        limit = clamp_limit(limit, client.settings.max_items)
        filters = []
        if status != "ANY":
            filters.append(f'status="{status}"')
        if min_magnitude is not None:
            filters.append(f"magnitude>={int(min_magnitude)}")
        if updated_last_hours is not None:
            since = int((time.time() - int(updated_last_hours) * 3600) * 1000)
            filters.append(f"last_updated_time>{since}")
        if created_last_hours is not None:
            since = int((time.time() - int(created_last_hours) * 3600) * 1000)
            filters.append(f"start_time>{since}")
        offset = max(offset, 0)
        sort_param, order = SORTS[sort]
        by_events = sort in {"event_count", "fewest_events"}
        params = {"fields": LIST_FIELDS, "filter": " and ".join(filters), "sort": sort_param}
        if not text and not by_events:
            page = await client.get("siem/offenses", params=params, start=offset, count=limit)
            return paged(page.items, page.total, offset, limit, order)
        items, capped = await client.get_all("siem/offenses", params=params)
        if text:
            needle = " ".join(text.lower().split())
            items = [o for o in items if needle in " ".join((o.get("description") or "").lower().split())]
        if by_events:
            items.sort(key=lambda o: o.get("event_count") or 0, reverse=sort == "event_count")
        return paged(items[offset : offset + limit], len(items), offset, limit, order, capped)

    @mcp.tool()
    async def get_offense(offense_id: int) -> dict[str, Any]:
        """Detalle de una offense: magnitud, origen, categorías, log sources, reglas que dispararon, etc."""
        page = await get_client().get(f"siem/offenses/{int(offense_id)}", params={"fields": DETAIL_FIELDS})
        return tidy(page.items)

    @mcp.tool()
    async def list_offense_notes(offense_id: int, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """Notas de los analistas sobre una offense. Si hay más, repite con offset=next_offset."""
        client = get_client()
        limit, offset = clamp_limit(limit, client.settings.max_items), max(offset, 0)
        page = await client.get(
            f"siem/offenses/{int(offense_id)}/notes",
            params={"fields": "id,create_time,username,note_text"},
            start=offset,
            count=limit,
        )
        return paged(page.items, page.total, offset, limit)

    @mcp.tool()
    async def list_offense_types() -> dict[str, Any]:
        """Tipos de offense (para interpretar el campo offense_type: IP de origen, usuario, etc.)."""
        page = await get_client().get("siem/offense_types", params={"fields": "id,name,property_name"})
        return {"items": tidy(page.items)}
