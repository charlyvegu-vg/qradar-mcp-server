"""Restricciones centrales: lista blanca de endpoints y validación de AQL.

Toda llamada a QRadar pasa por aquí. Ninguna herramienta habla con la API sin estas guardas.
"""

from __future__ import annotations

import re

from mcp.server.mcpserver.exceptions import ToolError


class GuardError(ToolError, ValueError):
    """La petición viola una restricción del servidor MCP."""


_SEG = r"[^/]+"

# Rutas permitidas (relativas a /api/), por método. Los únicos cambios en QRadar son los de _WRITES.
_ALLOWED: dict[str, list[re.Pattern[str]]] = {
    "GET": [
        re.compile(p)
        for p in (
            r"help/versions",
            r"system/about",
            r"siem/offenses",
            r"siem/offenses/\d+",
            r"siem/offenses/\d+/notes",
            r"siem/offense_types",
            r"siem/offense_closing_reasons",
            r"siem/source_addresses",
            r"siem/local_destination_addresses",
            r"ariel/databases",
            rf"ariel/databases/{_SEG}",
            rf"ariel/searches/{_SEG}",
            rf"ariel/searches/{_SEG}/results",
            r"config/event_sources/log_source_management/log_sources",
            r"config/event_sources/log_source_management/log_sources/\d+",
            r"config/event_sources/log_source_management/log_source_types",
            r"reference_data/sets",
            rf"reference_data/sets/{_SEG}",
            r"analytics/rules",
            r"config/access/users",
            r"analytics/rules/\d+",
        )
    ],
    # Crear una búsqueda AQL no modifica datos de QRadar.
    "POST": [re.compile(p) for p in (r"ariel/searches", r"siem/offenses/\d+", r"siem/offenses/\d+/notes")],
    # Borrar (cancelar) una búsqueda AQL creada por este servidor.
    "DELETE": [re.compile(rf"ariel/searches/{_SEG}")],
}

# Parámetros exactos de cada cambio permitido: cerrar con motivo, asignar y agregar una nota.
_WRITES: list[tuple[re.Pattern[str], set[str]]] = [
    (re.compile(r"siem/offenses/\d+"), {"status", "closing_reason_id"}),
    (re.compile(r"siem/offenses/\d+"), {"assigned_to"}),
    (re.compile(r"siem/offenses/\d+/notes"), {"note_text"}),
]


def is_write(method: str, path: str) -> bool:
    return method.upper() == "POST" and path.startswith("siem/")


def check_write(path: str, params: dict[str, object]) -> None:
    """Un cambio en una offense solo puede ser uno de los previstos, sin parámetros de más."""
    names = params.keys() - {"fields"}
    if not any(p.fullmatch(path) and names == allowed for p, allowed in _WRITES) or params.get("status", "CLOSED") != "CLOSED":
        raise GuardError("Cambio no permitido en la offense")


def check_request(method: str, path: str) -> str:
    """Valida método + ruta contra la lista blanca. Devuelve la ruta normalizada."""
    method = method.upper()
    norm = path.strip().lstrip("/")
    if norm.startswith("api/"):
        norm = norm[4:]
    if ".." in norm or "?" in norm or "#" in norm:
        raise GuardError(f"Ruta no válida: {path}")
    patterns = _ALLOWED.get(method)
    if not patterns:
        raise GuardError(f"Método {method} no permitido")
    if not any(p.fullmatch(norm) for p in patterns):
        raise GuardError(f"Endpoint no permitido: {method} /api/{norm}")
    return norm


def clamp_limit(requested: int | None, maximum: int) -> int:
    if requested is None or requested <= 0:
        return maximum
    return min(requested, maximum)


# --- AQL -----------------------------------------------------------------------------------

_LAST_RE = re.compile(r"\bLAST\s+(\d+)\s+(MINUTES?|HOURS?|DAYS?)\b", re.IGNORECASE)
_START_RE = re.compile(r"\bSTART\s+'[^']*'", re.IGNORECASE)
_STOP_RE = re.compile(r"\bSTOP\s+'[^']*'", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)\b", re.IGNORECASE)
_SELECT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)

_UNIT_DAYS = {"MINUTE": 1 / 1440, "HOUR": 1 / 24, "DAY": 1}


def sanitize_aql(query: str, max_rows: int, max_days: int) -> str:
    """Aplica las reglas de AQL del plan y devuelve la consulta lista para enviar.

    - Debe ser un SELECT de una sola sentencia.
    - Ventana de tiempo obligatoria: LAST n MINUTES|HOURS|DAYS (<= max_days) o START ... STOP ...
    - LIMIT obligatorio y acotado a max_rows (se añade si falta).
    """
    q = " ".join(query.strip().rstrip(";").split())
    if not q:
        raise GuardError("La consulta AQL está vacía")
    if ";" in q:
        raise GuardError("Solo se permite una sentencia AQL")
    if not _SELECT_RE.match(q):
        raise GuardError("Solo se permiten consultas SELECT")

    last = _LAST_RE.search(q)
    start = _START_RE.search(q)
    if last:
        amount = int(last.group(1))
        unit = last.group(2).upper().rstrip("S")
        if amount * _UNIT_DAYS[unit] > max_days:
            raise GuardError(f"La ventana de tiempo supera el máximo de {max_days} días")
        time_pos = last.start()
    elif start and _STOP_RE.search(q):
        time_pos = start.start()
    else:
        raise GuardError(
            "Falta la ventana de tiempo: añade p. ej. 'LAST 24 HOURS' o START '...' STOP '...'"
        )

    limit = _LIMIT_RE.search(q)
    if limit:
        if int(limit.group(1)) > max_rows:
            q = q[: limit.start(1)] + str(max_rows) + q[limit.end(1):]
    else:
        q = f"{q[:time_pos].rstrip()} LIMIT {max_rows} {q[time_pos:]}"
    return q


def applied_limit(aql: str) -> int | None:
    """LIMIT de una consulta que ya pasó por sanitize_aql."""
    limit = _LIMIT_RE.search(aql)
    return int(limit.group(1)) if limit else None
