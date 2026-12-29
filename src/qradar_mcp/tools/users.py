"""Usuarios a los que se puede asignar una offense. Solo se piden los nombres de usuario."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from ..client import QRadarError
from ..context import get_client

PARTIAL = (
    "Lista parcial: el token no es de administrador y QRadar no le muestra todos los usuarios. "
    "Estos son los que ya tuvieron o cerraron alguna offense visible para el token; alguno puede no existir ya. "
    "Si falta el que busca la persona, pídele el nombre exacto."
)


async def find_users(client: Any) -> dict[str, Any]:
    try:
        deployed, _ = await client.get_all("config/access/users", params={"fields": "username"})
    except QRadarError as exc:
        if exc.status != 403:
            raise
        deployed = []
    names = {u["username"] for u in deployed if u.get("username")}
    # Sin permiso de administrador, QRadar no da un error: devuelve solo el usuario propio, o ninguno.
    if len(names) > 1:
        return {"total": len(names), "items": sorted(names, key=str.casefold)}
    offenses, _ = await client.get_all("siem/offenses", params={"fields": "id,assigned_to,closing_user", "sort": "-id"})
    names = {o[k] for o in offenses for k in ("assigned_to", "closing_user") if o.get(k)}
    return {"note": PARTIAL, "items": sorted(names, key=str.casefold)}


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def list_users() -> dict[str, Any]:
        """Nombres de usuario de QRadar, para saber a quién se puede asignar una offense con assign_offense."""
        return await find_users(get_client())
