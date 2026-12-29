from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from ..context import get_client
from ..util import tidy


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def qradar_connection_check() -> dict[str, Any]:
        """Comprueba la conexión y el token con QRadar y devuelve la versión de API más reciente disponible
        y la versión que usa este servidor."""
        client = get_client()
        page = await client.get("help/versions")
        versions = [v for v in (page.items or []) if not v.get("deprecated")]
        latest = max((float(v["version"]) for v in versions if v.get("version")), default=None)
        return {
            "ok": True,
            "url": client.settings.url,
            "api_version_used": client.settings.api_version,
            "latest_api_version": latest,
            "tls_verification": client.settings.verify_tls,
        }

    @mcp.tool()
    async def qradar_system_info() -> dict[str, Any]:
        """Información del sistema QRadar (versión del producto, release). Requiere la capacidad System en el token."""
        page = await get_client().get("system/about")
        return tidy(page.items)
