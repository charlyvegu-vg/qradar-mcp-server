"""Cliente compartido, creado la primera vez que una herramienta lo necesita."""

from __future__ import annotations

from .client import QRadarClient
from .config import Settings, load_settings

_client: QRadarClient | None = None


def get_client() -> QRadarClient:
    global _client
    if _client is None:
        _client = QRadarClient(load_settings())
    return _client


def settings() -> Settings:
    return get_client().settings
