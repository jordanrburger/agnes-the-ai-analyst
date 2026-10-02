"""Local coding-client definitions shared by the web registry and the CLI.

One place says which clients Agnes converges on a user's machine and which
capabilities each supports. Stdlib only — the web app, the CLI and tests all
import it, so it must not pull in ``app``, ``cli`` or other ``src`` modules.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

CAPABILITIES = (
    "instructions",
    "mcp",
    "plugins",
    "hooks",
    "workspace",
    "sessions",
    "launch",
    "cli_access",
)
STATES = ("supported", "degraded", "unsupported")


@dataclass(frozen=True)
class ClientDef:
    id: str
    label: str
    surfaces: tuple[str, ...]
    capabilities: Mapping[str, str]
    notes: Mapping[str, str] = field(default_factory=dict)


CLAUDE_CODE = ClientDef(
    id="claude-code",
    label="Claude Code",
    surfaces=("cli",),
    capabilities={cap: "supported" for cap in CAPABILITIES},
)

CODEX = ClientDef(
    id="codex",
    label="Codex",
    surfaces=("cli", "ide"),
    capabilities={
        **{cap: "supported" for cap in CAPABILITIES},
        "plugins": "degraded",
        "hooks": "degraded",
        "cli_access": "degraded",
    },
    notes={
        "plugins": "IDE extension has no plugins; plugin agents/ are not surfaced",
        "hooks": "user reviews once with /hooks; not on the IDE extension",
        "cli_access": "workspace by default, global opt-in",
    },
)

CLIENTS: tuple[ClientDef, ...] = (CLAUDE_CODE, CODEX)


def client(client_id: str) -> ClientDef:
    """Look up a client definition; ``KeyError`` on an unknown id."""
    for c in CLIENTS:
        if c.id == client_id:
            return c
    raise KeyError(client_id)


def client_ids() -> tuple[str, ...]:
    return tuple(c.id for c in CLIENTS)
