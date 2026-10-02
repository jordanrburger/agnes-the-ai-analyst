from __future__ import annotations

from cli.client import api_get
from cli.config import load_config, save_config

CONFIG_KEY = "server_features"
CLAUDE_HTTP_MCP = "claude-http-mcp"
MCP_FAST_START_WINDOWS = "mcp-fast-start-windows"


def fetch_server_features() -> set[str] | None:
    try:
        resp = api_get("/api/health", timeout=10)
        raw = resp.headers.get("X-Agnes-Accepts", "")
    except Exception:  # noqa: BLE001
        return None
    return {token.strip() for token in raw.split(",") if token.strip()}


def cached_server_features() -> set[str]:
    stored = load_config().get(CONFIG_KEY)
    if not isinstance(stored, list):
        return set()
    return {token for token in stored if isinstance(token, str)}


def refresh_server_features() -> set[str]:
    fetched = fetch_server_features()
    if fetched is None:
        return cached_server_features()
    save_config({CONFIG_KEY: sorted(fetched)})
    return fetched
