"""Punto de entrada del servidor MCP de QRadar (transporte stdio)."""

from __future__ import annotations

import logging
import sys

from mcp.server.mcpserver import MCPServer

from .tools import register_all

mcp = MCPServer(
    "qradar",
    instructions=(
        "Herramientas para IBM QRadar SIEM: offenses, búsquedas AQL (Ariel), log sources y reference sets. "
        "Solo add_offense_note, close_offense y assign_offense modifican algo: úsalas cuando la persona lo pida "
        "para una offense concreta. El programa le pide confirmar cada cambio en una ventana de su equipo. "
        "Para AQL, usa siempre una ventana de tiempo (LAST n HOURS) "
        "y consulta get_ariel_fields si no conoces los nombres de campo."
    ),
)
register_all(mcp)


def main() -> None:
    # stdout está reservado para el protocolo MCP: los logs van a stderr.
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run()


if __name__ == "__main__":
    main()
