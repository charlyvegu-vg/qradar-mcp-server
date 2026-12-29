"""Construye la consulta AQL de la vista de logs a partir de sus filtros."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

WINDOWS = {
    "15m": "15 MINUTES", "1h": "1 HOURS", "6h": "6 HOURS", "24h": "24 HOURS", "3d": "3 DAYS", "7d": "7 DAYS",
}
MAX_ROWS = 500
# Sin comillas ni punto y coma: el valor va dentro de un literal AQL.
_TEXT_RE = re.compile(r"[\w\s.@$\\:/\-()\[\],+=#&]{1,100}")

COLUMNS = (
    "DATEFORMAT(starttime,'yyyy-MM-dd HH:mm:ss') AS event_time, QIDNAME(qid) AS event_name, CATEGORYNAME(category) AS category_name, "
    "LOGSOURCENAME(logsourceid) AS log_source, sourceip, destinationip, username, magnitude, eventcount, UTF8(payload) AS payload"
)


def _text(label: str, value: str) -> str:
    if not _TEXT_RE.fullmatch(value):
        raise ValueError(f"{label}: usa hasta 100 letras, números o signos comunes, sin comillas ni punto y coma.")
    return value


def events_aql(filters: dict[str, Any]) -> str:
    window = WINDOWS.get(str(filters.get("window") or "1h"))
    if not window:
        raise ValueError("Periodo no válido.")
    try:
        limit = max(1, min(int(filters.get("limit") or 100), MAX_ROWS))
    except (TypeError, ValueError):
        raise ValueError("El número de filas no es válido.") from None
    where = []
    if ip := str(filters.get("ip") or "").strip():
        try:
            ip = str(ipaddress.ip_address(ip))
        except ValueError:
            raise ValueError("Escribe una dirección IP completa, por ejemplo 192.0.2.10.") from None
        where.append(f"(sourceip='{ip}' OR destinationip='{ip}')")
    for key, column, label in (
        ("name", "QIDNAME(qid)", "Evento"),
        ("user", "username", "Usuario"),
        ("source", "LOGSOURCENAME(logsourceid)", "Fuente"),
    ):
        if value := str(filters.get(key) or "").strip():
            where.append(f"{column} ILIKE '%{_text(label, value)}%'")
    condition = f" WHERE {' AND '.join(where)}" if where else ""
    return f"SELECT {COLUMNS} FROM events{condition} ORDER BY starttime DESC LIMIT {limit} LAST {window}"
