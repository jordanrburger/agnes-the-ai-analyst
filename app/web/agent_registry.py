"""Registry of coding-agent choices for the /home "universal setup prompt",
plus the "try it out" example-prompt builder for that same panel.

The panel (see ``app/web/templates/_agent_setup.jinja``) asks a first-time
visitor "which agent are you using?" and shows either a paste-in prompt
(``commands``-capable agents — they can run a terminal) or a connector URL
(``connector``-capable agents — Claude Desktop / claude.ai / ChatGPT can't
run a terminal, so they connect instead). This module owns the static
registry of agent choices; the actual paste-in prompt content is rendered
by ``GET /llms.txt`` (``app/api/llms_txt.py``) and minted by
``POST /api/me/setup-code`` (``app/api/me.py``) — nothing here talks to
either.

It also drives the connector tab strip on /how-it-works#connect
(``connect_agents()``) and the snippet tabs on /mcp-connect
(``token_snippet_agents()``); see tests/test_agent_registry_single_source.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from src.clients import CLIENTS

# Same directory static files live under for the rest of app/web (mirrors
# `_STATIC_DIR` in app/web/router.py) — used only to decide whether an
# icon file actually ships, never to serve it (that's `static_url()`).
_STATIC_TOOLS_DIR = Path(__file__).resolve().parent / "static" / "img" / "tools"

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _icon_if_exists(filename: str) -> str | None:
    """Return the `static_url()`-relative icon path, or None if the file
    isn't bundled. Keeps the registry honest — a tile never links a 404."""
    return f"img/tools/{filename}" if (_STATIC_TOOLS_DIR / filename).is_file() else None


def _guide_if_exists(agent_id: str) -> str | None:
    """Template partial holding the tool's MCP-connector steps — rendered as
    that tool's tab on /how-it-works#connect. None when the tool has no guide
    yet, so the tab strip never links an empty panel."""
    rel = f"_connect/{agent_id}.html"
    return rel if (_TEMPLATES_DIR / rel).is_file() else None


@dataclass(frozen=True)
class Agent:
    id: str
    label: str
    capability: Literal["commands", "connector"]
    hint: str
    icon: str | None
    # /how-it-works#connect: partial with this tool's connector steps, or None.
    connect_guide: str | None = None
    # /mcp-connect: the page can write a token-bearing config snippet for it.
    token_snippet: bool = False


_CLIENT_TILE_FIELDS: dict[str, dict] = {
    "claude-code": {
        "hint": "Restart Claude Code after the install so hooks and plugins load.",
        "icon": _icon_if_exists("claude-code.ico"),
        "connect_guide": _guide_if_exists("claude-code"),
        "token_snippet": True,
    },
    "codex": {
        "hint": "Codex runs the steps in your terminal session.",
        "icon": None,
        "connect_guide": _guide_if_exists("codex"),
    },
}


def _client_tiles() -> tuple[Agent, ...]:
    return tuple(Agent(c.id, c.label, "commands", **_CLIENT_TILE_FIELDS[c.id]) for c in CLIENTS)


# Order is the display order in the /home agent-tile grid. `commands`
# agents can run a terminal (paste-in prompt); `connector` agents can't
# (Claude Desktop, claude.ai, ChatGPT) and get the MCP connector URL instead.
AGENTS: tuple[Agent, ...] = (
    *_client_tiles(),
    Agent(
        "cursor",
        "Cursor",
        "commands",
        "Use Cursor's agent chat; it can run the install commands.",
        _icon_if_exists("cursor.ico"),
        connect_guide=_guide_if_exists("cursor"),
        token_snippet=True,
    ),
    Agent(
        "gemini-cli",
        "Gemini CLI",
        "commands",
        "Gemini CLI runs the steps in your terminal session.",
        None,
    ),
    Agent(
        "opencode",
        "opencode",
        "commands",
        "opencode runs the steps in your terminal session.",
        None,
    ),
    Agent(
        "vscode-copilot",
        "VS Code (Copilot)",
        "commands",
        "Use Copilot agent mode so it can run commands.",
        _icon_if_exists("vscode.ico"),
        connect_guide=_guide_if_exists("vscode-copilot"),
        token_snippet=True,
    ),
    Agent(
        "claude-desktop",
        "Claude Desktop",
        "connector",
        "Claude Desktop can't run a terminal — connect it with the connector URL instead.",
        _icon_if_exists("claude-desktop.ico"),
        connect_guide=_guide_if_exists("claude-desktop"),
    ),
    Agent(
        "claude-ai",
        "Claude.ai",
        "connector",
        "Claude.ai can't run a terminal — connect it with the connector URL instead.",
        None,
        connect_guide=_guide_if_exists("claude-ai"),
    ),
    Agent(
        "chatgpt",
        "ChatGPT",
        "connector",
        "ChatGPT can't run a terminal — connect it with the connector URL instead.",
        _icon_if_exists("chatgpt.ico"),
        connect_guide=_guide_if_exists("chatgpt"),
    ),
    Agent(
        "other",
        "Other",
        "commands",
        "Any agent that can run shell commands works.",
        None,
    ),
)

AGENTS_BY_ID: dict[str, Agent] = {agent.id: agent for agent in AGENTS}


def get_agent(agent_id: str) -> Agent | None:
    """Look up a registered agent by id, or None if unknown."""
    return AGENTS_BY_ID.get(agent_id)


def connect_agents() -> list[Agent]:
    """Agents with a connector guide — the tab strip on /how-it-works#connect,
    in registry (display) order."""
    return [agent for agent in AGENTS if agent.connect_guide]


def token_snippet_agents() -> list[Agent]:
    """Agents /mcp-connect can write a token-bearing config snippet for."""
    return [agent for agent in AGENTS if agent.token_snippet]


def build_example_prompts(conn, user: dict, brand: str) -> list[str]:
    """Server-built "try it out" example prompts for the /home panel.

    Reuses the SAME RBAC-filtered helpers ``GET /api/welcome`` renders its
    ``tables``/``metrics`` context from (``src/claude_md.py``), so an
    example never names a table or metric the calling user can't actually
    query. Falls back to generic, catalog-independent examples when the
    caller has no accessible tables yet (e.g. a brand-new instance).

    Returns 3-4 short imperative prompts, newest/most-specific first.
    """
    from app.api.metrics import _first_inaccessible_table
    from src.claude_md import _list_tables, _missing_table_excs
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo

    try:
        tables = _list_tables(conn, user=user)
    except _missing_table_excs():
        tables = []

    metric_name: str | None = None
    try:
        rows = metric_repo().list()
        allowed = get_accessible_tables(user, conn)  # None=admin, list=non-admin
        allowed_set = None if allowed is None else set(allowed)
        visible = [r for r in rows if _first_inaccessible_table(r, allowed_set) is None]
        if visible:
            metric_name = visible[0].get("name") or visible[0].get("id")
    except _missing_table_excs():
        metric_name = None

    examples: list[str] = [f"Use {brand} to list which tables I have access to"]
    if tables:
        examples.append(f"Use {brand} to show me the first 5 rows of {tables[0]['name']}")
    if metric_name:
        examples.append(f"Use {brand} to explain the metric {metric_name}")
    if not tables:
        examples.append(f"Use {brand} to list which data packages I can subscribe to")
        examples.append(f"Use {brand} to show me what skills are available")
    return examples[:4]
