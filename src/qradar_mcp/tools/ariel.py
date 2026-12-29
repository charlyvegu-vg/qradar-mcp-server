from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any
from urllib.parse import quote

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ..client import QRadarError
from ..context import get_client
from ..guards import applied_limit, sanitize_aql
from ..util import tidy

_DONE = {"COMPLETED", "CANCELED", "ERROR"}


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def run_aql(query: str, max_rows: int = 100, timeout_seconds: int | None = None) -> dict[str, Any]:
        """Ejecuta una consulta AQL (Ariel) de solo lectura y devuelve sus filas.

        Reglas que aplica el servidor:
        - Solo SELECT, una sentencia.
        - Ventana de tiempo obligatoria: 'LAST n MINUTES|HOURS|DAYS' (máx. QRADAR_AQL_MAX_DAYS) o START '...' STOP '...'.
        - LIMIT obligatorio; si falta se añade (máx. QRADAR_AQL_MAX_ROWS).
        - Si tarda más de QRADAR_AQL_TIMEOUT_SECONDS se cancela. timeout_seconds lo cambia para esta consulta, hasta
          QRADAR_AQL_TIMEOUT_MAX_SECONDS.

        Ejemplo: SELECT sourceip, COUNT(*) AS total FROM events GROUP BY sourceip ORDER BY total DESC LIMIT 10 LAST 24 HOURS
        Usa get_ariel_fields para conocer los campos disponibles.
        """
        client = get_client()
        s = client.settings
        max_rows = max(1, min(int(max_rows), s.aql_max_rows))
        # El LIMIT de la consulta se acota a max_rows: QRadar no calcula filas que no se van a devolver.
        aql = sanitize_aql(query, max_rows, s.aql_max_days)

        timeout = s.aql_timeout_seconds
        if timeout_seconds is not None:
            timeout = max(1, min(int(timeout_seconds), max(s.aql_timeout_max_seconds, s.aql_timeout_seconds)))

        async with client.aql_slots:
            created = await client.post("ariel/searches", params={"query_expression": aql})
            search_id = created.items["search_id"]
            path = f"ariel/searches/{quote(search_id, safe='')}"
            try:
                deadline = time.monotonic() + timeout
                status = created.items.get("status")
                info: dict[str, Any] = created.items
                delay = 0.5
                while status not in _DONE:
                    if time.monotonic() > deadline:
                        raise ToolError(
                            f"La búsqueda AQL superó {timeout} s y se canceló. "
                            "Reduce la ventana de tiempo o agrega filtros."
                        )
                    await asyncio.sleep(delay)
                    delay = min(delay * 1.5, 3)
                    info = (await client.get(path)).items
                    status = info.get("status")

                if status != "COMPLETED":
                    errors = [e.get("message") for e in info.get("error_messages") or []]
                    raise ToolError(f"La búsqueda terminó con estado {status}: {'; '.join(filter(None, errors))}")

                results = await client.get(f"{path}/results", count=max_rows)
            finally:
                # Se borra siempre, también si el cliente abandona la consulta: si no, seguiría corriendo en QRadar.
                with anyio.CancelScope(shield=True), contextlib.suppress(QRadarError):
                    await client.delete(path)

        data = results.items or {}
        key = next(iter(data), None)
        rows = data.get(key, []) if key else []
        result: dict[str, Any] = {
            "query": aql,
            "search_id": search_id,
            "record_count": info.get("record_count"),
            "returned": len(rows),
        }
        limit = applied_limit(aql)
        if rows and (len(rows) >= max_rows or (limit is not None and len(rows) >= limit)):
            result["truncated"] = True
            result["note"] = (
                f"Se alcanzó el límite de {len(rows)} filas: puede haber más. No uses el número de filas como recuento; "
                "para contar, usa COUNT(*) o UNIQUECOUNT(campo)."
            )
        result["rows"] = tidy(rows)
        return result

    @mcp.tool()
    async def list_ariel_databases() -> list[str]:
        """Bases de datos de Ariel disponibles para AQL (por ejemplo events y flows)."""
        page = await get_client().get("ariel/databases")
        return page.items or []

    @mcp.tool()
    async def get_ariel_fields(database: str = "events", contains: str | None = None) -> dict[str, Any]:
        """Campos (columnas) de una base de Ariel, para escribir consultas AQL.
        - contains: filtra por texto en el nombre del campo (p. ej. 'ip', 'user')."""
        page = await get_client().get(f"ariel/databases/{quote(database, safe='')}")
        columns = (page.items or {}).get("columns", [])
        if contains:
            needle = contains.lower()
            columns = [c for c in columns if needle in (c.get("name") or "").lower()]
        fields = [
            {"name": c.get("name"), "type": c.get("argument_type"), "indexed": c.get("indexable")}
            for c in columns
        ]
        result: dict[str, Any] = {"database": database, "count": len(fields)}
        if len(fields) > 300:
            result["truncated"] = True
            result["note"] = f"Se muestran 300 de {len(fields)} campos. Usa contains para buscar los demás."
        result["fields"] = fields[:300]
        return result
