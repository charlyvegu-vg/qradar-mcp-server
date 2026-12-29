"""Utilidades de formato para que las respuestas sean compactas y legibles por el modelo."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_TIME_KEYS = {"start_time", "last_updated_time", "last_persisted_time", "close_time",
              "first_persisted_time", "last_event_time", "creation_time", "modification_time",
              "create_time", "first_seen", "last_seen", "timeout_time", "creation_date",
              "modified_date", "last_updated"}


def ms_to_iso(value: Any) -> Any:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    return value


def tidy(obj: Any) -> Any:
    """Convierte marcas de tiempo epoch-ms a ISO y limpia saltos de línea en descripciones."""
    if isinstance(obj, list):
        return [tidy(x) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _TIME_KEYS:
                v = ms_to_iso(v)
            elif isinstance(v, str) and k in {"description", "name"}:
                v = " ".join(v.split())
            else:
                v = tidy(v)
            out[k] = v
        return out
    return obj


def paged(
    items: Any, total: int | None, offset: int, limit: int, order: str | None = None, capped: bool = False
) -> dict[str, Any]:
    """Página de resultados con aviso explícito si está incompleta.

    - order: criterio por el que QRadar o el servidor ordenó TODOS los elementos, no solo esta página.
    - capped: se alcanzó el tope de lectura, así que ni el total ni el orden cubren todos los elementos.
    El aviso va antes de `items` para que no se pierda si el cliente corta el texto.
    """
    items = items or []
    returned = len(items)
    result: dict[str, Any] = {"returned": returned, "offset": offset}
    if order:
        result["sorted_by"] = order
    if capped:
        result["capped"] = True
    if total is not None:
        result["total"] = total
        more = offset + returned < total
    else:
        more = returned == limit
    if more:
        result["next_offset"] = offset + returned
    if more or offset or capped:
        result["truncated"] = True
        of = f"de {total}" if total is not None else "de un total desconocido"
        shown = f"{offset + 1}-{offset + returned} {of}" if returned else f"0 {of}"
        note = f"Lista parcial: se muestran {shown}"
        note += f", ordenados por {order}." if order else ", sin ordenar."
        if capped:
            note += " QRadar tiene más elementos de los que se leyeron: el total y el orden no son completos."
        if more:
            note += f" Si la pregunta necesita el resto, repite la llamada con offset={offset + returned}."
        note += " Dilo en la respuesta y no deduzcas de esta lista otros máximos ni recuentos."
        result["note"] = note
    result["items"] = tidy(items)
    return result


def quote_filter(value: str) -> str:
    """Escapa un valor de texto para usarlo dentro de un filtro de QRadar."""
    return value.replace("\\", "\\\\").replace('"', '\\"')
