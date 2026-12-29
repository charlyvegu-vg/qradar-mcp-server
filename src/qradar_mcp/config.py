"""Configuración leída del entorno (o de un .env local). Nunca contiene valores por defecto secretos."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.mcpserver.exceptions import ToolError


class ConfigError(ToolError):
    pass


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} debe ser un número entero") from exc


def _read_token() -> str:
    token = os.environ.get("QRADAR_TOKEN", "").strip()
    if token:
        return token
    token_file = os.environ.get("QRADAR_TOKEN_FILE", "").strip()
    if token_file:
        path = Path(token_file).expanduser()
        if not path.is_file():
            raise ConfigError(f"QRADAR_TOKEN_FILE apunta a un archivo que no existe: {path}")
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    raise ConfigError("Falta el token: define QRADAR_TOKEN o QRADAR_TOKEN_FILE")


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = field(repr=False)  # nunca se imprime
    api_version: str = "29.0"
    verify_tls: bool = True
    timeout_seconds: int = 30
    max_items: int = 50
    aql_max_rows: int = 1000
    aql_timeout_seconds: int = 60
    aql_timeout_max_seconds: int = 0  # tope que puede pedir una llamada; 0 = el valor anterior
    aql_max_days: int = 7
    aql_max_parallel: int = 2


def load_settings() -> Settings:
    load_dotenv(override=False)
    url = os.environ.get("QRADAR_URL", "").strip().rstrip("/")
    if not url:
        raise ConfigError("Falta QRADAR_URL")
    if url.endswith("/api"):
        url = url[: -len("/api")]
    if not url.startswith("https://"):
        raise ConfigError("QRADAR_URL debe usar https://")
    return Settings(
        url=url,
        token=_read_token(),
        api_version=os.environ.get("QRADAR_API_VERSION", "29.0").strip() or "29.0",
        verify_tls=_bool("QRADAR_VERIFY_TLS", True),
        timeout_seconds=_int("QRADAR_TIMEOUT_SECONDS", 30),
        max_items=_int("QRADAR_MAX_ITEMS", 50),
        aql_max_rows=_int("QRADAR_AQL_MAX_ROWS", 1000),
        aql_timeout_seconds=_int("QRADAR_AQL_TIMEOUT_SECONDS", 60),
        aql_timeout_max_seconds=_int("QRADAR_AQL_TIMEOUT_MAX_SECONDS", 0),
        aql_max_days=_int("QRADAR_AQL_MAX_DAYS", 7),
        aql_max_parallel=_int("QRADAR_AQL_MAX_PARALLEL", 2),
    )
