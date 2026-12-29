"""Cambios en offenses: nota, cierre y asignación. Cada uno espera la confirmación de la persona (confirm.py)."""

from __future__ import annotations

import re
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ..client import QRadarError
from ..confirm import confirmed
from ..context import get_client

MAX_NOTE = 2_000  # QRadar recibe la nota en la dirección de la petición, que tiene un largo limitado
MAX_NOTE_LINES = 30  # para que la ventana de confirmación quepa en la pantalla
OFFENSE_FIELDS = "id,description,status,magnitude,offense_source,assigned_to"
PERMISSIONS = {
    "note": "Offenses",
    "close": "Offenses",
    "assign": "Offenses > Assign Offenses to Users",
}


async def _offense(offense_id: int) -> dict[str, Any]:
    page = await get_client().get(f"siem/offenses/{int(offense_id)}", params={"fields": OFFENSE_FIELDS})
    return page.items


async def _reasons() -> list[dict[str, Any]]:
    items, _ = await get_client().get_all("siem/offense_closing_reasons", params={"fields": "id,text"})
    return items


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def match_reason(wanted: str, reasons: list[dict[str, Any]]) -> dict[str, Any]:
    """Busca el motivo por id, por texto exacto o por una parte del texto que solo tenga uno."""
    key = _key(str(wanted))
    exact = [r for r in reasons if key and key in (str(r["id"]), _key(r["text"]))]
    found = exact or [r for r in reasons if key and key in _key(r["text"])]
    if len(found) != 1:
        options = "; ".join(r["text"] for r in reasons)
        raise ToolError(f"Motivo de cierre no reconocido. Pregunta a la persona cuál quiere. Opciones: {options}")
    return found[0]


async def _apply(ctx: Context, change: dict[str, Any], path: str, params: dict[str, Any], message: str) -> dict[str, Any]:
    offense_id = change["offense"]["id"]
    if not await confirmed(ctx, change):
        return {"done": False, "message": f"Cambio no confirmado: no se modificó nada en la offense {offense_id}.",
                "next": "La persona no lo aceptó. No lo repitas salvo que lo pida de nuevo."}
    try:
        await get_client().post(path, params=params)
    except QRadarError as exc:
        if exc.status == 403:
            raise ToolError(f"QRadar rechazó el cambio: el rol del token necesita el permiso {PERMISSIONS[change['action']]}.") from exc
        raise
    # Los modelos pequeños suelen parar tras el primer cambio aunque se pidieran varios.
    return {"done": True, "message": message, "next": "Si la persona pidió otro cambio en la misma pregunta, llama ahora a su herramienta antes de responder."}


def register(mcp: MCPServer) -> None:
    writes = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

    @mcp.tool()
    async def list_closing_reasons() -> dict[str, Any]:
        """Motivos con los que se puede cerrar una offense (para close_offense)."""
        return {"items": await _reasons()}

    @mcp.tool(annotations=writes)
    async def add_offense_note(offense_id: int, note: str, ctx: Context) -> dict[str, Any]:
        """Agrega una nota a una offense. Úsala solo si la persona lo pidió para esa offense.

        El programa muestra la offense y la nota a la persona y espera su confirmación. Solo se hizo si `done` es true.
        """
        note = note.strip()
        if not note or len(note) > MAX_NOTE or len(note.splitlines()) > MAX_NOTE_LINES:
            raise ToolError(f"La nota debe tener entre 1 y {MAX_NOTE} caracteres, en {MAX_NOTE_LINES} líneas como máximo.")
        offense = await _offense(offense_id)
        return await _apply(ctx, {"action": "note", "offense": offense, "note": note},
                            f"siem/offenses/{offense['id']}/notes", {"note_text": note, "fields": "id"},
                            f"Nota agregada a la offense {offense['id']}.")

    @mcp.tool(annotations=writes)
    async def close_offense(offense_id: int, closing_reason: str, ctx: Context) -> dict[str, Any]:
        """Cierra una offense. Úsala solo si la persona lo pidió para esa offense.

        - closing_reason: el motivo que dijo la persona (texto o id de list_closing_reasons). Si no lo dijo, pregúntaselo: no lo elijas tú.
        El programa muestra la offense y el motivo a la persona y espera su confirmación. Solo se cerró si `done` es true.
        """
        offense = await _offense(offense_id)
        if offense.get("status") == "CLOSED":
            raise ToolError(f"La offense {offense['id']} ya está cerrada.")
        reason = match_reason(closing_reason, await _reasons())
        return await _apply(ctx, {"action": "close", "offense": offense, "reason": reason["text"]},
                            f"siem/offenses/{offense['id']}",
                            {"status": "CLOSED", "closing_reason_id": reason["id"], "fields": "id,status"},
                            f"Offense {offense['id']} cerrada con el motivo {reason['text']}.")

    @mcp.tool(annotations=writes)
    async def assign_offense(offense_id: int, username: str, ctx: Context) -> dict[str, Any]:
        """Asigna una offense a un usuario de QRadar. Úsala solo si la persona lo pidió para esa offense.

        - username: el nombre de usuario de QRadar tal como lo dijo la persona. Si no lo dijo, pregúntaselo: no lo inventes.
          Si solo dio una parte del nombre, búscalo con list_users.
        El programa muestra la offense y el usuario a la persona y espera su confirmación. Solo se asignó si `done` es true.
        """
        username = username.strip()
        if not username or len(username) > 255 or not username.isprintable():
            raise ToolError("El nombre de usuario no es válido.")
        offense = await _offense(offense_id)
        if offense.get("assigned_to") == username:
            raise ToolError(f"La offense {offense['id']} ya está asignada a {username}.")
        return await _apply(ctx, {"action": "assign", "offense": offense, "username": username},
                            f"siem/offenses/{offense['id']}", {"assigned_to": username, "fields": "id,assigned_to"},
                            f"Offense {offense['id']} asignada a {username}.")
