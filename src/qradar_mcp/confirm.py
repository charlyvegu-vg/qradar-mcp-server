"""Confirmación de la persona antes de cada cambio en QRadar. La exige el programa, no el modelo.

- Con un cliente ajeno (Claude Desktop, Claude Code...) se abre una ventana de Windows en este equipo. No se usa
  la confirmación del protocolo MCP (elicitation) porque el cliente podría no mostrarla o responderla solo.
- La interfaz web y el chat de terminal, que son de este proyecto, sí la reciben por el protocolo y la muestran ellos.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

OWN_CLIENT = "QRADAR_MCP_OWN_CLIENT"  # la definen nuestros clientes al arrancar el servidor
WINDOW_SECONDS = 180
WRITE_TOOLS = {"add_offense_note", "close_offense", "assign_offense"}

_TITLES = {"note": "Agregar una nota a la offense {}", "close": "Cerrar la offense {}", "assign": "Asignar la offense {}"}
_one_at_a_time = asyncio.Lock()


class Confirmation(BaseModel):
    confirm: bool


def _line(value: Any, limit: int = 300) -> str:
    """En una sola línea: un texto que viene de los logs no puede imitar otros campos de la confirmación."""
    text = " ".join(str(value if value not in (None, "") else "–").split())
    return text if len(text) <= limit else text[:limit] + "…"


def describe(change: dict[str, Any]) -> str:
    """Texto de la confirmación, con los datos de la offense leídos de QRadar."""
    offense = change["offense"]
    lines = [
        _TITLES[change["action"]].format(offense["id"]),
        "",
        f"Descripción: {_line(offense.get('description'))}",
        f"Origen: {_line(offense.get('offense_source'))}",
        f"Magnitud: {_line(offense.get('magnitude'))}",
        f"Asignada a: {_line(offense.get('assigned_to') or 'nadie')}",
        "",
    ]
    if change["action"] == "close":
        lines.append(f"Motivo de cierre: {_line(change['reason'])}")
    elif change["action"] == "assign":
        lines.append(f"Nuevo responsable: {_line(change['username'])}")
    else:
        lines += ["Nota:", change["note"]]
    return "\n".join(lines)


async def _ask_window(text: str) -> bool:
    if sys.platform != "win32":
        raise ToolError("Los cambios en QRadar solo se pueden confirmar en Windows, en la interfaz web o en el chat de terminal.")
    # En otro proceso: si la llamada se cancela, la ventana se cierra y ya no se puede aceptar.
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "qradar_mcp.confirm_window", str(WINDOW_SECONDS),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(text.encode("utf-8")), WINDOW_SECONDS + 15)
    except TimeoutError:
        return False
    finally:
        if process.returncode is None:
            process.kill()
    return process.returncode == 0 and out.strip() == b"yes"


async def confirmed(ctx: Context, change: dict[str, Any]) -> bool:
    async with _one_at_a_time:
        if os.environ.get(OWN_CLIENT) != "1":
            return await _ask_window(describe(change))
        answer = await ctx.elicit(json.dumps(change, ensure_ascii=False), Confirmation)
        return answer.action == "accept" and answer.data.confirm is True
