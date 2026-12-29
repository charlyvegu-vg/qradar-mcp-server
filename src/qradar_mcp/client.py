"""Cliente HTTP de QRadar. Todas las peticiones pasan por guards.check_request."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError

from .config import Settings
from .guards import check_request, check_write, is_write

log = logging.getLogger("qradar_mcp")

_RETRY_STATUS = {429, 502, 503, 504}

# Lectura completa de una lista para ordenarla o filtrarla aquí. Al modelo solo llega una página.
SCAN_PAGE = 500
SCAN_MAX = 10_000


class QRadarError(ToolError):
    def __init__(self, status: int, message: str):
        super().__init__(f"QRadar respondió {status}: {message}")
        self.status = status


@dataclass
class Page:
    items: Any
    total: int | None  # total de elementos según Content-Range, si QRadar lo envía


def _parse_total(content_range: str | None) -> int | None:
    # Formato: "items 0-49/123"
    if not content_range or "/" not in content_range:
        return None
    tail = content_range.rsplit("/", 1)[1].strip()
    return int(tail) if tail.isdigit() else None


def _error_message(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        msg = body.get("message") or body.get("http_response", {}).get("message")
        if msg:
            return str(msg)
    except Exception:
        pass
    return resp.reason_phrase or "error desconocido"


class QRadarClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        if not settings.verify_tls:
            log.warning("Verificación TLS DESACTIVADA (QRADAR_VERIFY_TLS=false). Úsalo solo en laboratorio.")
        self._http = httpx.AsyncClient(
            base_url=f"{settings.url}/api/",
            verify=settings.verify_tls,
            timeout=settings.timeout_seconds,
            headers={
                "SEC": settings.token,
                "Version": settings.api_version,
                "Accept": "application/json",
            },
        )
        self.aql_slots = asyncio.Semaphore(settings.aql_max_parallel)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        start: int | None = None,
        count: int | None = None,
    ) -> Page:
        path = check_request(method, path)
        headers = {}
        if count is not None:
            first = max(start or 0, 0)
            headers["Range"] = f"items={first}-{first + count - 1}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        write = is_write(method, path)
        if write:
            check_write(path, clean_params)

        for attempt in range(4):
            t0 = time.monotonic()
            try:
                resp = await self._http.request(method, path, params=clean_params, headers=headers)
            except httpx.HTTPError as exc:
                log.warning("%s /api/%s -> error de red: %s", method, path, type(exc).__name__)
                if write and not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                    raise QRadarError(0, "se perdió la conexión y el cambio pudo aplicarse o no; compruébalo en QRadar") from exc
                raise QRadarError(0, f"no se pudo conectar con QRadar ({type(exc).__name__})") from exc
            ms = int((time.monotonic() - t0) * 1000)
            # Log de auditoría: sin cuerpos ni token.
            log.info("%s /api/%s -> %s (%d ms)", method, path, resp.status_code, ms)
            # Un cambio no se repite tras un 5xx: pudo aplicarse, y una nota quedaría duplicada.
            if resp.status_code in ({429} if write else _RETRY_STATUS) and attempt < 3:
                await asyncio.sleep(2**attempt)
                continue
            break

        if resp.status_code >= 400:
            msg = _error_message(resp)
            if resp.status_code == 403:
                msg += " (el token no tiene la capacidad necesaria para este endpoint)"
            raise QRadarError(resp.status_code, msg)
        items = resp.json() if resp.content else None
        return Page(items=items, total=_parse_total(resp.headers.get("Content-Range")))

    async def get(self, path: str, **kw: Any) -> Page:
        return await self.request("GET", path, **kw)

    async def get_all(self, path: str, *, params: dict[str, Any] | None = None) -> tuple[list[Any], bool]:
        """Lee todas las páginas de una lista, hasta SCAN_MAX elementos. El segundo valor dice si se alcanzó el tope."""
        items: list[Any] = []
        while len(items) < SCAN_MAX:
            page = await self.get(path, params=params, start=len(items), count=SCAN_PAGE)
            batch = page.items or []
            items += batch
            if not batch or (len(items) >= page.total if page.total is not None else len(batch) < SCAN_PAGE):
                return items, False
        return items[:SCAN_MAX], True

    async def post(self, path: str, **kw: Any) -> Page:
        return await self.request("POST", path, **kw)

    async def delete(self, path: str, **kw: Any) -> Page:
        return await self.request("DELETE", path, **kw)
