from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SECTION = "mcp_edge_identity"
SWITCH = "mcp_edge_identity"
EDGE_CLIENT_ID = "agnes-edge-identity"
DEFAULT_HEADER = "Cf-Access-Jwt-Assertion"
DEFAULT_REQUEST_ID_HEADER = "Cf-Ray"
STATE_KEY = "agnes_edge_identity"
TOKEN_TTL_SECONDS = 300


@dataclass(frozen=True)
class EdgeIdentityConfig:
    header: str
    request_id_header: str
    jwks_url: str
    issuer: str
    audience: str
    allowed_email_domains: tuple[str, ...]
    tool_allowlist: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return bool(self.header and self.jwks_url and self.issuer and self.audience and self.allowed_email_domains)


@dataclass(frozen=True)
class EdgeIdentity:
    subject: str
    email: str
    user_id: str
    request_id: str


def _items(raw: object) -> tuple[str, ...]:
    values = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list | tuple) else []
    seen: dict[str, None] = {}
    for value in values:
        text = str(value).strip()
        if text:
            seen.setdefault(text)
    return tuple(seen)


def load() -> EdgeIdentityConfig:
    from app import instance_config

    def text(key: str, default: str = "") -> str:
        return str(instance_config.get_value(SECTION, key, default=default) or default).strip()

    return EdgeIdentityConfig(
        header=text("header", DEFAULT_HEADER),
        request_id_header=text("request_id_header", DEFAULT_REQUEST_ID_HEADER),
        jwks_url=text("jwks_url"),
        issuer=text("issuer").rstrip("/"),
        audience=text("audience"),
        allowed_email_domains=tuple(
            d.lower().lstrip("@")
            for d in _items(instance_config.get_value(SECTION, "allowed_email_domains", default=[]))
        ),
        tool_allowlist=_items(instance_config.get_value(SECTION, "tool_allowlist", default=[])),
    )


def switched_on() -> bool:
    from app.switches import switch_value

    return switch_value(SWITCH) is True


def active_config() -> EdgeIdentityConfig | None:
    if not switched_on():
        return None
    cfg = load()
    return cfg if cfg.complete else None


def is_edge_client(client_id: object) -> bool:
    return client_id == EDGE_CLIENT_ID


def current_call_is_edge() -> bool:
    from mcp.server.auth.middleware.auth_context import get_access_token

    access = get_access_token()
    return is_edge_client(getattr(access, "client_id", None))


def identity_from_scope(scope: Any) -> EdgeIdentity | None:
    state = scope.get("state") if isinstance(scope, dict) else None
    value = state.get(STATE_KEY) if isinstance(state, dict) else None
    return value if isinstance(value, EdgeIdentity) else None
