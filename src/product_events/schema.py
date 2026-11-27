from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

SCHEMA_VERSION = 1

SECTIONS = ("users", "chat", "artifacts", "agents", "tools", "data", "sessions", "home", "system")

ACTOR_KINDS = ("person", "schedule", "agent", "system", "anonymous", "guest")

CLIENT_KINDS = (
    "web",
    "cli",
    "mcp",
    "slack",
    "teams",
    "telegram",
    "api",
    "scheduler",
    "agent",
    "broker",
    "webhook",
    "system",
)

CLIENT_ERROR_TYPES = ("tool_error", "timeout", "cancelled", "transport_error", "other")

MAX_ATTR_CHARS = 120

MAX_CLIENT_NAME_CHARS = 60

ATTR_KEYS = frozenset(
    {
        "source",
        "email_sent",
        "by_admin",
        "chat_surface",
        "chars",
        "outcome",
        "turn_id",
        "first_token_ms",
        "tokens_in",
        "tokens_out",
        "cost_usd",
        "model",
        "verdict",
        "data_mode",
        "version_number",
        "route",
        "share_kind",
        "groups_count",
        "people_count",
        "comment_action",
        "auto",
        "agent_id",
        "status",
        "decision",
        "kind",
        "args_hash",
        "driven_by",
        "user_agent",
        "reported_by",
        "turns",
        "tool_calls",
        "tool_errors",
        "mcp_calls",
        "origin",
        "denial_reason",
        "next_step",
        "addable_packages",
        "layout",
        "item",
        "change",
    }
)


@dataclass(frozen=True)
class EventSpec:
    section: str
    attrs: frozenset[str]


def _spec(section: str, *attrs: str) -> EventSpec:
    return EventSpec(section, frozenset(attrs))


EVENTS: dict[str, EventSpec] = {
    "user.created": _spec("users", "source"),
    "user.invited": _spec("users", "email_sent"),
    "user.activated": _spec("users"),
    "user.deactivated": _spec("users", "by_admin"),
    "chat.message_sent": _spec("chat", "chat_surface", "chars", "turn_id"),
    "chat.answer_ended": _spec(
        "chat", "outcome", "chat_surface", "turn_id", "first_token_ms", "tokens_in", "tokens_out", "model"
    ),
    "chat.answer_rated": _spec("chat", "verdict", "turn_id"),
    "artifact.created": _spec("artifacts", "data_mode"),
    "artifact.edited": _spec("artifacts", "version_number", "data_mode"),
    "artifact.opened": _spec("artifacts", "route"),
    "artifact.shared": _spec("artifacts", "share_kind", "groups_count", "people_count"),
    "artifact.commented": _spec("artifacts", "comment_action"),
    "artifact.data_refreshed": _spec("artifacts", "data_mode", "auto"),
    "agent.created": _spec("agents", "origin"),
    "agent.run_ended": _spec("agents", "agent_id", "status", "tokens_in", "tokens_out", "cost_usd"),
    "agent.proposal_decided": _spec("agents", "decision", "kind"),
    "tool.called": _spec("tools", "args_hash", "driven_by", "user_agent", "reported_by", "turn_id"),
    "session.ended": _spec(
        "sessions", "turns", "tool_calls", "tool_errors", "mcp_calls", "model", "origin", "tokens_in", "tokens_out"
    ),
    "data.access_denied": _spec("data", "denial_reason", "next_step", "addable_packages"),
    "home.viewed": _spec("home", "layout"),
    "home.item_opened": _spec("home", "item", "kind"),
    "home.pin_changed": _spec("home", "change", "kind"),
    "product.test": _spec("system"),
}


if frozenset().union(*(spec.attrs for spec in EVENTS.values())) != ATTR_KEYS:
    raise RuntimeError("product_events.schema: ATTR_KEYS must equal the union of the EVENTS attribute keys")

if not {spec.section for spec in EVENTS.values()} <= set(SECTIONS):
    raise RuntimeError("product_events.schema: an event names a section outside SECTIONS")


def _clean_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return None if "@" in value or len(value) > MAX_ATTR_CHARS else value
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def clean_attrs(event: str, attrs: Mapping[str, Any] | None) -> dict[str, Any]:
    spec = EVENTS.get(event)
    if spec is None or not attrs:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in attrs.items():
        if key not in spec.attrs:
            continue
        if value is None:
            cleaned[key] = None
            continue
        kept = _clean_value(value)
        if kept is not None:
            cleaned[key] = kept
    return cleaned


_VERSION_RE = re.compile(r"^[0-9A-Za-z.+-]{1,32}$")

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

_WHITESPACE_RE = re.compile(r"\s+")

_KNOWN_CLIENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("claude_ai", re.compile(r"claude[ ._-]?ai|claude[ ._-]?web")),
    ("claude_desktop", re.compile(r"claude[ ._-]?desktop")),
    ("claude_code", re.compile(r"claude[ ._-]?code")),
    ("cursor", re.compile(r"cursor")),
    ("codex", re.compile(r"codex")),
    ("vscode", re.compile(r"vs[ ._-]?code|visual[ ._-]?studio[ ._-]?code")),
    ("agnes_cli", re.compile(r"^agnes([ ._-]?cli)?([/ ].*)?$")),
)


def _known_client(text: str) -> str | None:
    lowered = text.strip().lower()
    for canonical, pattern in _KNOWN_CLIENTS:
        if pattern.search(lowered):
            return canonical
    return None


def _other_client(text: str) -> str | None:
    cleaned = _WHITESPACE_RE.sub(" ", _CONTROL_RE.sub("", text)).strip().lower()
    if not cleaned or "@" in cleaned:
        return None
    return f"other:{cleaned[:MAX_CLIENT_NAME_CHARS]}"


def normalise_client(name: str | None, user_agent: str | None = None) -> str | None:
    if isinstance(name, str) and name.strip():
        if name.strip().lower().startswith("other:"):
            return _other_client(name.strip()[len("other:") :])
        return _known_client(name) or _other_client(name)
    if isinstance(user_agent, str) and user_agent.strip():
        return _known_client(user_agent)
    return None


def normalise_client_version(version: str | None) -> str | None:
    if isinstance(version, str) and _VERSION_RE.fullmatch(version):
        return version
    return None


_SURFACE_CLIENT_KINDS = {
    "web": "web",
    "slack_dm": "slack",
    "slack_thread": "slack",
    "slack_routed": "slack",
    "teams_dm": "teams",
    "teams_thread": "teams",
    "mcp": "mcp",
    "api": "api",
}


def client_kind_for_surface(surface: str) -> str:
    return _SURFACE_CLIENT_KINDS.get(surface, "web")
