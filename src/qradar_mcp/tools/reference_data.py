from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from mcp.server.mcpserver import MCPServer

from ..context import get_client
from ..guards import clamp_limit
from ..util import paged, tidy

FIELDS = "name,element_type,number_of_elements,timeout_type,time_to_live,creation_time"

# Valor de `sort`: clave, si va de mayor a menor y cómo se describe en `note`. Los empates quedan por nombre.
SORTS = {
    "name": (lambda s: (s.get("name") or "").lower(), False, "nombre"),
    "elements": (lambda s: s.get("number_of_elements") or 0, True, "número de elementos, de mayor a menor"),
    "fewest_elements": (lambda s: s.get("number_of_elements") or 0, False, "número de elementos, de menor a mayor"),
    "newest": (lambda s: s.get("creation_time") or 0, True, "fecha de creación, de la más reciente a la más antigua"),
    "oldest": (lambda s: s.get("creation_time") or 0, False, "fecha de creación, de la más antigua a la más reciente"),
}


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def list_reference_sets(
        sort: Literal["name", "elements", "fewest_elements", "newest", "oldest"] = "name",
        name_contains: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Lista reference sets (nombre, tipo, número de elementos). Requiere la capacidad Reference Data.

        - sort: ordena todos los sets. 'elements' = más elementos primero, 'fewest_elements' = menos elementos,
          'newest' / 'oldest' = creado más / menos recientemente, 'name' = alfabético.
        - name_contains: filtra por texto en el nombre.
        - Para ver el resto, repite con offset=next_offset.
        """
        client = get_client()
        limit = clamp_limit(limit, client.settings.max_items)
        offset = max(offset, 0)
        sets, capped = await client.get_all("reference_data/sets", params={"fields": FIELDS})
        if name_contains:
            needle = name_contains.lower()
            sets = [s for s in sets if needle in (s.get("name") or "").lower()]
        sets.sort(key=lambda s: (s.get("name") or "").lower())
        key, reverse, order = SORTS[sort]
        sets.sort(key=key, reverse=reverse)
        return paged(sets[offset : offset + limit], len(sets), offset, limit, order, capped)

    @mcp.tool()
    async def get_reference_set(
        name: str, contains: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """Contenido de un reference set, en `items`. Requiere la capacidad Reference Data.

        - contains: busca un valor en TODO el set, p. ej. para saber si contiene una IP. `total` cuenta las coincidencias.
        - limit/offset: paginación. Para ver el resto, repite con offset=next_offset.
        """
        client = get_client()
        limit, offset = clamp_limit(limit, client.settings.max_items), max(offset, 0)
        page = await client.get(f"reference_data/sets/{quote(name, safe='')}")
        data = page.items or {}
        elements = data.pop("data", None) or []
        total = max(len(elements), data.get("number_of_elements") or 0)
        if contains:
            needle = contains.lower()
            elements = [e for e in elements if needle in str(e.get("value") or "").lower()]
            total = len(elements)
        return {**tidy(data), **paged(elements[offset : offset + limit], total, offset, limit)}
