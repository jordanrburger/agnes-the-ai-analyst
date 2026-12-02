from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

SWITCH = "artifact_recently_opened"
PRIVATE_HISTORY_TOOL_NAMES = frozenset(
    {"artifact_recent", "artifact_recent_remove", "artifact_recent_clear", "artifact_recent_settings"}
)
PRIVATE_HISTORY_READ_TOOL_NAMES = frozenset({"artifact_recent"})
AGNES_TOOL_PREFIXES = ("", "mcp__agnes__", "mcp__agnes-foundation__", "agnes-foundation-", "agnes-core-", "mcp__host__")
TITLE_MAX = 300
RECORDED_READER_SOURCES = frozenset({"page", "review"})
INTERACTIVE_ORIGINS = frozenset({"session", "dev"})
_ARTIFACT_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")
_SPECULATIVE_HEADERS = ("sec-purpose", "purpose", "x-purpose", "x-moz")
_SPECULATIVE_WORDS = ("prefetch", "prerender", "preview")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def is_private_history_tool(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    for prefix in AGNES_TOOL_PREFIXES:
        if name.startswith(prefix) and name[len(prefix) :] in PRIVATE_HISTORY_TOOL_NAMES:
            return True
    return False


def valid_artifact_id(value: Any) -> bool:
    return isinstance(value, str) and _ARTIFACT_ID.fullmatch(value) is not None


def clean_title(value: Any) -> str:
    text = _CONTROL.sub(" ", str(value or ""))
    return " ".join(text.split())[:TITLE_MAX]


def speculative_request(headers: Any) -> bool:
    for name in _SPECULATIVE_HEADERS:
        value = str(headers.get(name) or "").lower()
        if value and any(word in value for word in _SPECULATIVE_WORDS):
            return True
    return False


def server_retention_days() -> int:
    from app.instance_config import get_artifact_recent_opens_retention_days

    return get_artifact_recent_opens_retention_days()


def effective_days(user_days: int | None, server_days: int) -> int:
    return min(user_days if user_days is not None else server_days, server_days)


def record(*, user_id: str, artifact_id: str, title: Any, share_id: str | None, opened_at: datetime | None) -> bool:
    if opened_at is None:
        return False
    try:
        if not enabled():
            return False
        from src.repositories import artifact_recent_opens_repo

        return bool(
            artifact_recent_opens_repo().record(
                user_id=str(user_id),
                artifact_id=str(artifact_id),
                title=clean_title(title),
                share_id=share_id,
                opened_at=opened_at,
            )
        )
    except Exception as exc:
        log.warning("recently opened: recording an open failed (%s)", type(exc).__name__)
        return False


def _usable_person(user: Any) -> bool:
    from app.artifacts.access import restricted_principal_scope
    from src.artifacts.identity import is_agent_credential

    if not isinstance(user, dict) or is_agent_credential(user):
        return False
    if restricted_principal_scope(user) is not None:
        return False
    return user.get("active") is not False and not user.get("deactivated_at")


def reader_open_qualifies(ctx: Any, source: str) -> bool:
    if source not in RECORDED_READER_SOURCES:
        return False
    if ctx.actor is None or ctx.read_only or getattr(ctx, "speculative", False):
        return False
    binding = ctx.binding if isinstance(ctx.binding, dict) else {}
    if binding.get("sb") != "cookie":
        return False
    origin = binding.get("org")
    if not isinstance(origin, dict) or origin.get("k") not in INTERACTIVE_ORIGINS:
        return False
    if not ctx.actor.get("id"):
        return False
    return _usable_person(ctx.user)


def record_reader_open(ctx: Any, source: str) -> bool:
    try:
        if getattr(ctx, "opened_at", None) is None or not reader_open_qualifies(ctx, source):
            return False
        return record(
            user_id=str(ctx.actor["id"]),
            artifact_id=ctx.artifact_id,
            title=ctx.artifact.get("title"),
            share_id=ctx.share_id,
            opened_at=getattr(ctx, "opened_at", None),
        )
    except Exception as exc:
        log.warning("recently opened: a reader open could not be checked (%s)", type(exc).__name__)
        return False


def web_open_qualifies(request: Any, user: Any) -> bool:
    from app.auth.dependencies import non_interactive_credential_kind
    from app.auth_context import CREDENTIAL_SESSION, classify_credential
    from src.source_access.principal import is_view_as

    if is_view_as(user):
        return False
    if speculative_request(request.headers):
        return False
    if non_interactive_credential_kind(request) is not None:
        return False
    if not _usable_person(user) or classify_credential(user) != CREDENTIAL_SESSION:
        return False
    return True


def is_own_login(user: Any) -> bool:
    from app.auth_context import CREDENTIAL_STACK_PAT, classify_credential
    from src.service_accounts import is_person

    return (
        isinstance(user, dict)
        and classify_credential(user) == CREDENTIAL_STACK_PAT
        and user.get("pat_kind") == "pat"
        and user.get("pat_scope") == "cli-login"
        and not user.get("token_scopes")
        and is_person(user)
    )


def app_open_qualifies(request: Any, user: Any) -> bool:
    from app.auth.dependencies import non_interactive_credential_kind
    from app.auth.session_binding import request_chat_session_id
    from src.source_access.principal import is_view_as

    if is_view_as(user) or speculative_request(request.headers):
        return False
    if not _usable_person(user) or not is_own_login(user):
        return False
    return non_interactive_credential_kind(request) == "a PAT" and not request_chat_session_id(request, user)


def open_qualifies(request: Any, user: Any) -> bool:
    return web_open_qualifies(request, user) or app_open_qualifies(request, user)
