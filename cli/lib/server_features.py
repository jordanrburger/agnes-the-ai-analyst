from __future__ import annotations

from cli.client import api_get
from cli.config import _same_server, get_server_url, load_config, save_config

CONFIG_KEY = "server_features"
CLAUDE_HTTP_MCP = "claude-http-mcp"
MCP_FAST_START_WINDOWS = "mcp-fast-start-windows"
AGNES_PRIVATE_EVERYWHERE = "agnes-private-everywhere"
GROK_BOT_SKILLS = "grok-bot-skills"
TELEMETRY_HONOURS_CONTENT_EXPORT = "telemetry-honours-content-export"
TELEMETRY_OPT_IN = "telemetry-opt-in"


def _current_server() -> str:
    return get_server_url().rstrip("/")


def fetch_server_features() -> set[str] | None:
    try:
        resp = api_get("/api/health", timeout=10)
        raw = resp.headers.get("X-Agnes-Accepts", "")
    except Exception:  # noqa: BLE001
        return None
    if resp.status_code >= 400:
        return None
    return {token.strip() for token in raw.split(",") if token.strip()}


def store_server_features(features: set[str]) -> None:
    save_config({CONFIG_KEY: {"server": _current_server(), "accepts": sorted(features)}})


def cached_server_features() -> set[str]:
    stored = load_config().get(CONFIG_KEY)
    if not isinstance(stored, dict):
        return set()
    server = stored.get("server")
    if not isinstance(server, str) or not _same_server(server, _current_server()):
        return set()
    accepts = stored.get("accepts")
    if not isinstance(accepts, list):
        return set()
    return {token for token in accepts if isinstance(token, str)}


def refresh_server_features() -> set[str]:
    fetched = fetch_server_features()
    if fetched is None:
        return cached_server_features()
    store_server_features(fetched)
    return fetched
