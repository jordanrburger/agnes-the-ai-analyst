"""Process-role resolution for the three-plane deployment model.

One image, one entrypoint: ``AGNES_ROLE`` (env, comma-separable) or
``instance.yaml::deployment.role`` selects which planes this process
serves. Default ``all`` keeps today's single-process behavior.
Spec: docs/superpowers/specs/2026-07-16-three-plane-scalable-architecture.md §3.1.
"""

import os
import re
from enum import StrEnum
from functools import lru_cache
from urllib.parse import urlsplit


class Role(StrEnum):
    API = "api"
    GATEWAY = "gateway"
    WORKER = "worker"


_ALL = frozenset({Role.API, Role.GATEWAY, Role.WORKER})

GATEWAY_PATHS: tuple[str, ...] = (
    "/api/chat/*",
    "/api/notifications/ws",
    "/api/slack/*",
    "/api/teams/messages",
    "/api/v1/chat-channel-threads/*/messages",
    "/api/v1/agents/*/sessions",
    "/api/v1/sessions/*",
    "/api/v1/agents/*/responses",
    "/api/v1/agents/*/delegate",
    "/api/v1/agents/*/conversation",
    "/api/artifacts/*/action-runs/*/approval",
    "/api/artifacts/*/presence",
    "/api/me/artifact-live-cursors",
    "/api/broker/anthropic",
    "/api/broker/anthropic/*",
    "/api/kai/*",
    "/api/admin/semantic-auto-draft-sweep",
    "/admin/chat",
    "/admin/chat/*",
    "/api/mcp/sse",
    "/api/mcp/messages/*",
)


def _config_role() -> str | None:
    from app.instance_config import get_value

    return get_value("deployment", "role", default=None)


@lru_cache(maxsize=1)
def active_roles() -> frozenset[Role]:
    raw = os.environ.get("AGNES_ROLE") or _config_role() or "all"
    tokens = [t.strip().lower() for t in raw.split(",") if t.strip()]
    if "all" in tokens:
        return _ALL
    roles: set[Role] = set()
    for tok in tokens:
        try:
            roles.add(Role(tok))
        except ValueError:
            valid = ", ".join([r.value for r in Role] + ["all"])
            raise ValueError(f"Invalid AGNES_ROLE token {tok!r} — valid tokens: {valid}") from None
    return frozenset(roles)


def role_enabled(role: Role) -> bool:
    return role in active_roles()


def is_all_in_one() -> bool:
    return active_roles() == _ALL


def _caddy_pattern(pattern: str) -> re.Pattern[str]:
    head, tail = (pattern[:-1], ".*") if pattern.endswith("*") else (pattern, "")
    return re.compile("".join("[^/]*" if c == "*" else re.escape(c) for c in head) + tail, re.IGNORECASE)


_GATEWAY_MATCHERS = tuple(_caddy_pattern(p) for p in GATEWAY_PATHS)
_AGENT_RESPONSES = _caddy_pattern("/api/v1/agents/*/responses")


def is_gateway_path(path: str) -> bool:
    return any(m.fullmatch(path) for m in _GATEWAY_MATCHERS)


def gateway_origin(path: str) -> str | None:
    if role_enabled(Role.GATEWAY):
        return None
    from app.instance_config import get_public_url, get_value

    configured = _bare_origin(get_value("server", "gateway_url", default=""))
    if configured is None and _AGENT_RESPONSES.fullmatch(path):
        return _bare_origin(get_public_url())
    return configured


def _bare_origin(raw: object) -> str | None:
    try:
        parts = urlsplit(str(raw or "").strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or port == 0:
        return None
    if parts.path.strip("/") or parts.query or parts.fragment:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def reset_roles_cache() -> None:
    active_roles.cache_clear()
