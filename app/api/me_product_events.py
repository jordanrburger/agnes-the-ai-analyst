from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from app.api.admin_product_events import bump_hourly_counter, repo_dependency
from app.artifacts.access import human_id
from app.auth.dependencies import bearer_token, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES, ChannelPrincipal
from src.audit_events import names_owner_only_tool
from src.product_events import client_names, emit
from src.product_events.schema import CLIENT_ERROR_TYPES, normalise_client, normalise_client_version

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/me", tags=["product-events"])

QUOTA_SCOPE = "product_events_client_record"
MAX_RECORDS_PER_HOUR = 2000
MAX_DURATION_MS = 3_600_000

_stdio_tool_names: frozenset[str] | None = None


class ProductEventsClientRecord(BaseModel):
    event: Literal["tool.called"]
    tool_name: Annotated[str, StringConstraints(max_length=120)]
    ok: bool = True
    error_type: Annotated[str, StringConstraints(max_length=40)] | None = None
    duration_ms: int | None = None
    client_name: Annotated[str, StringConstraints(max_length=120)] | None = None
    client_version: Annotated[str, StringConstraints(max_length=64)] | None = None


def stdio_tool_names() -> frozenset[str]:
    global _stdio_tool_names
    if _stdio_tool_names is None:
        try:
            from cli.mcp.server import TOOL_DOCS

            _stdio_tool_names = frozenset(TOOL_DOCS)
        except Exception:
            logger.warning("product events: the stdio bridge's tool names are unavailable", exc_info=True)
            return frozenset()
    return _stdio_tool_names


def served_tool_names(request: Request) -> frozenset[str]:
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    names: set[str] = set(FOUNDATION_TOOL_NAMES)
    manager = getattr(getattr(request.app.state, "mcp_streamable_instance", None), "_tool_manager", None)
    try:
        if manager is not None:
            names.update(tool.name for tool in manager.list_tools())
        names.update(row["exposed_name"] for row in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True))
    except Exception:
        logger.warning("product events: the served MCP tool names are unavailable", exc_info=True)
    return frozenset(names)


def known_tool_names(request: Request) -> frozenset[str]:
    return served_tool_names(request) | stdio_tool_names()


def _subject_id(user: Any) -> str:
    if isinstance(user, ChannelPrincipal):
        return str(user.actor_user_id)
    return human_id(user)


def _error_type(value: str | None) -> str | None:
    if not value:
        return None
    return value if value in CLIENT_ERROR_TYPES else "other"


@router.post("/product-events", status_code=204)
def record_client_tool_call(
    body: ProductEventsClientRecord,
    request: Request,
    user: Any = Depends(get_current_user),
    _repo: Any = Depends(repo_dependency),
) -> None:
    """Record one tool call a local MCP client served itself. The server stamps
    the time, the person and the section; the tool must be one the MCP server
    or the local bridge offers, an unknown error type becomes `other`, the
    duration is capped at one hour and the client name and version are
    normalised. A client-reported call never counts toward an active person.
    2000 per user per hour."""
    if not emit.enabled():
        return
    subject = _subject_id(user)
    if bump_hourly_counter(QUOTA_SCOPE, f"{QUOTA_SCOPE}:{subject}") > MAX_RECORDS_PER_HOUR:
        raise HTTPException(status_code=429, detail={"error": "quota_exceeded"})
    if body.tool_name not in known_tool_names(request):
        raise HTTPException(status_code=422, detail={"error": "unknown_tool"})
    if names_owner_only_tool(body.tool_name):
        return
    client_name = normalise_client(body.client_name)
    if client_name is not None and client_name.startswith("other:"):
        client_name = None
    client_version = normalise_client_version(body.client_version)
    raw_token = bearer_token(request.headers.get("authorization") or "")
    if client_name and raw_token:
        client_names.remember(
            credential_key=client_names.credential_key_for_token(raw_token),
            client_name=client_name,
            client_version=client_version,
            user_agent=request.headers.get("user-agent"),
        )
    emit.record(
        "tool.called",
        actor=user,
        tool_name=body.tool_name,
        object_id=body.tool_name,
        ok=body.ok,
        error_type=_error_type(body.error_type),
        duration_ms=None if body.duration_ms is None else min(body.duration_ms, MAX_DURATION_MS),
        occurred_at=datetime.now(UTC),
        client_kind="mcp",
        client_name=client_name,
        attrs={"reported_by": "client"},
        source_ref=("tool_call", f"{subject}:{body.tool_name}:{time.time_ns()}"),
    )


HOME_QUOTA_SCOPE = "product_events_home"
MAX_HOME_RECORDS_PER_HOUR = 600
HOME_VIEW_WINDOW_S = 900

HomeItemKind = Literal[
    "artifact",
    "metric",
    "usage",
    "check",
    "approval",
    "question",
    "finding",
    "task",
    "review",
    "mention",
    "access",
    "agent",
    "meeting",
    "signal",
    "other",
]


class HomeEventRecord(BaseModel):
    event: Literal["home.viewed", "home.item_opened"]
    layout: Literal["focus", "classic"] | None = None
    item: Literal["number", "needs_you"] | None = None
    kind: HomeItemKind | None = None


@router.post("/home-events", status_code=204)
def record_home_event(body: HomeEventRecord, user: Any = Depends(get_current_user)) -> None:
    """Record that a person opened Home, or opened a number or a Needs you item
    from it. The server stamps the time and the person; only the layout, what
    was opened and its kind travel, never a title, an id or a value. Opening Home
    again in the same quarter of an hour counts once. Credentials that are not a
    person's are ignored, and so is every call where product events are off
    (including an instance without Postgres). 600 per user per hour."""
    if not emit.enabled():
        return
    if isinstance(user, PRINCIPAL_TYPES) or not emit.is_person(user):
        return
    if body.event == "home.item_opened" and body.item is None:
        raise HTTPException(status_code=422, detail={"error": "item_required"})
    subject = _subject_id(user)
    if bump_hourly_counter(HOME_QUOTA_SCOPE, f"{HOME_QUOTA_SCOPE}:{subject}") > MAX_HOME_RECORDS_PER_HOUR:
        raise HTTPException(status_code=429, detail={"error": "quota_exceeded"})
    if body.event == "home.viewed":
        attrs: dict[str, Any] = {"layout": body.layout}
        source_ref = ("home_view", f"{subject}:{int(time.time() // HOME_VIEW_WINDOW_S)}")
    else:
        attrs = {"item": body.item, "kind": body.kind}
        source_ref = ("home_open", f"{subject}:{time.time_ns()}")
    emit.record(
        body.event,
        actor=user,
        occurred_at=datetime.now(UTC),
        client_kind="web",
        attrs=attrs,
        source_ref=source_ref,
    )
