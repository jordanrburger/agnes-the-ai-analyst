from __future__ import annotations

from typing import Any

UNKNOWN_SURFACE = "unknown"
CLIENT_SURFACES = frozenset({"iphone", "macos", "web", "cli"})
CLIENT_HEADER = "X-Agnes-Client"


def client_surface(value: Any) -> str:
    if not isinstance(value, str):
        return UNKNOWN_SURFACE
    named = value.strip().lower()
    return named if named in CLIENT_SURFACES else UNKNOWN_SURFACE
