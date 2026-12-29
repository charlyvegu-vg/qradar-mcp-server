from mcp.server.mcpserver import MCPServer

from . import ariel, log_sources, offense_changes, offenses, reference_data, system, users


def register_all(mcp: MCPServer) -> None:
    for module in (system, offenses, offense_changes, ariel, log_sources, reference_data, users):
        module.register(mcp)
