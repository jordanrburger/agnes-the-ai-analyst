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

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.chat import _reject_restricted_principal, require_chat_access
from app.auth.rate_limit import limiter as _rate_limiter
from app.switches import switch_value
from src.repositories import RequiresPostgresBackend, use_pg, web_journeys_repo

router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])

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
@_rate_limiter.limit("60/minute")
async def ingest_web_journeys(
    request: Request,
    body: WebJourneySamplesIn,
    user: dict = Depends(require_chat_access),
    _pg: None = Depends(_web_journeys_pg_gate),
) -> None:
    """Store a batch of client-measured journey samples.

    A restricted principal (co-session / agent-session) is refused like every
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
