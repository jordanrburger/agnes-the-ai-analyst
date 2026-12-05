"""Client-side web-chat journey timing ingest (#2951 phase 1).

The browser measures four chat journeys (page load, new chat, opening a past
session, first streamed token) and posts them here; the server stores them
(Postgres-only, A3 ratchet) and an admin reads aggregated p50/p75/p95 next to
the other telemetry endpoints (``GET /api/admin/telemetry/web-journeys`` in
``app/api/admin_usage.py``). No PII, no message content, no user id — timings
and journey labels only, which is also why this route is audited as
``exempt:noise`` (``src/audit_posture.py``) rather than logging a per-request
audit row: there is nothing about ONE caller's timing sample an admin needs to
see, only the aggregate the read endpoint already answers.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from app.api.chat import _reject_restricted_principal, require_chat_access
from app.auth.dependencies import get_current_user
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.rate_limit import principal_or_ip_key
from app.switches import switch_value
from src.repositories import RequiresPostgresBackend, use_pg, web_journeys_repo
from src.repositories.web_journeys_pg import route_of

router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])

logger = logging.getLogger(__name__)

#: The four journeys the client is allowed to report — anything else is a
#: 422 (pydantic ``Literal``), never silently stored under a new label.
JourneyName = Literal["chat_load", "chat_new", "chat_open", "chat_first_token"]

_MAX_SAMPLES_PER_REQUEST = 20
_MAX_MS = 600_000.0
_MAX_LONG_TASKS = 10_000
_MAX_LAYOUT_SHIFT = 100.0


class WebJourneySampleIn(BaseModel):
    model_config = {"extra": "forbid"}

    journey: JourneyName
    duration_ms: float = Field(ge=0, le=_MAX_MS)
    long_tasks: int = Field(ge=0, le=_MAX_LONG_TASKS)
    long_task_ms: float = Field(ge=0, le=_MAX_MS)
    layout_shift: float = Field(ge=0, le=_MAX_LAYOUT_SHIFT)


class WebJourneySamplesIn(BaseModel):
    model_config = {"extra": "forbid"}

    samples: list[WebJourneySampleIn] = Field(min_length=1, max_length=_MAX_SAMPLES_PER_REQUEST)


def _web_journeys_pg_gate() -> None:
    """Resolved as a dependency so a DuckDB-backed instance answers the typed
    501 before the body is validated (the next-actions gate's pattern,
    ``app/api/chat.py::_next_actions_pg_gate``). Storage is Postgres-only
    (A3); on the frozen backend nothing could be recorded honestly."""
    if not use_pg():
        raise RequiresPostgresBackend("web journey telemetry")


@router.post("/web-journeys", status_code=204)
@_rate_limiter.limit("30/minute", key_func=principal_or_ip_key)
def ingest_web_journeys(
    request: Request,
    body: WebJourneySamplesIn,
    user: dict = Depends(require_chat_access),
    _pg: None = Depends(_web_journeys_pg_gate),
) -> None:
    """Store a batch of client-measured journey samples.

    A restricted principal (agent-session) is refused like every
    other chat-adjacent write — there is no per-caller meaning to a journey
    timing anyway, but the guard is cheap and consistent. The kill switch
    (``features.web_journey_metrics``) makes this a no-op 204 rather than a
    404/403: the ``/chat`` page only stamps the client instrumentation on
    when the switch is on, but a tab that loaded before an admin flipped it
    off may still have one in-flight request, and that request must not
    error just because the flag changed mid-session.
    """
    _reject_restricted_principal(user, "record web-chat journey telemetry")
    if not switch_value("web_journey_metrics"):
        return
    web_journeys_repo().record([s.model_dump() for s in body.samples])
    return


_MAX_EVENTS_PER_REQUEST = 50
_VISIT_PATTERN = r"^[A-Za-z0-9_-]+$"

EventKind = Literal["pageview", "action", "error", "timing"]


class WebEventIn(BaseModel):
    model_config = {"extra": "forbid"}

    kind: EventKind
    path: str = Field(max_length=300, pattern=r"^/")
    visit: str = Field(min_length=8, max_length=40, pattern=_VISIT_PATTERN)
    id: str | None = Field(default=None, min_length=8, max_length=40, pattern=_VISIT_PATTERN)
    name: str | None = Field(default=None, max_length=120)
    detail: str | None = Field(default=None, max_length=300)
    status: int | None = Field(default=None, ge=0, le=999)
    duration_ms: float | None = Field(default=None, ge=0, le=3_600_000)


class WebEventsIn(BaseModel):
    model_config = {"extra": "forbid"}

    events: list[WebEventIn] = Field(min_length=1, max_length=_MAX_EVENTS_PER_REQUEST)


def _routed_fetch_detail(detail: str | None) -> str | None:
    if not detail:
        return detail
    head, sep, rest = detail.partition(" ")
    if not sep:
        return detail
    target, failed, tail = rest.partition(" failed:")
    try:
        path = urlsplit(target).path or target
    except ValueError:
        path = target if target.startswith("/") else "/"
    routed = _route_for(_bare_path(path))
    return f"{head} {routed}{failed}{tail}"[:300]


def _bare_path(path: str) -> str:
    return path.split("?", 1)[0].split("#", 1)[0] or "/"


@lru_cache(maxsize=4096)
def _route_for(path: str) -> str:
    from app.web.spa import match_spa_route

    try:
        matched = match_spa_route(path)
    except Exception:
        matched = None
    if matched:
        return matched[0].path
    try:
        return route_of(path)
    except Exception:
        return "/"


@router.post("/web-events", status_code=204)
@_rate_limiter.limit("30/minute", key_func=principal_or_ip_key)
def ingest_web_events(
    request: Request,
    body: WebEventsIn,
    user: dict = Depends(get_current_user),
) -> Response:
    """Take the browser's pageviews, actions, errors and timings.

    Every error also becomes an anonymous ``client_error`` log record. The
    events themselves are stored with the caller's user id only on Postgres
    with ``features.web_journey_metrics`` on; otherwise the answer carries
    ``X-Agnes-Web-Events: errors-only`` so the page stops sending the rest.
    """
    _reject_restricted_principal(user, "record browser activity")
    events = [{**e.model_dump(), "path": _bare_path(e.path)} for e in body.events]
    for e in events:
        e["route"] = _route_for(e["path"])
        if e["kind"] == "error" and e["name"] == "fetch":
            e["detail"] = _routed_fetch_detail(e["detail"])
    for e in events:
        if e["kind"] == "error":
            quiet = e["name"] == "fetch" and e["status"] is not None and 400 <= e["status"] < 500
            (logger.info if quiet else logger.warning)(
                "client_error",
                extra={
                    "event": "client_error",
                    "client_error_kind": e["name"],
                    "client_error_message": e["detail"],
                    "client_error_source": None,
                    "client_error_status": e["status"],
                    "client_error_path": e["route"],
                },
            )
    if use_pg() and switch_value("web_journey_metrics"):
        web_journeys_repo().record_events(str(user["id"]), events)
        return Response(status_code=204)
    return Response(status_code=204, headers={"X-Agnes-Web-Events": "errors-only"})
