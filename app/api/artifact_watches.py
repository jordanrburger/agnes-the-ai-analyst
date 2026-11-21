"""Artifact watches — REST surface (readers subscribe to an artifact's changes).

Two resources, both owned by the calling user and invisible to an artifact's
owner (``src/artifacts/watches.py`` has the model):

- ``/api/me/artifact-watch-channels`` — the user's reusable delivery
  channels (a signed URL, or one of their agents with a standing instruction
  whose answer reaches Agnes, Telegram or Slack), CRUD + a test delivery.
- ``/api/artifacts/{id}/watches`` — route one artifact into one of those
  channels. Gated by ``require_artifact_level("read")``: anyone who may
  read the artifact may watch it (404 for an artifact the caller cannot see
  at all). ``?all=true`` lists every user's watches, for an admin only.
- ``/api/me/artifact-watches`` — everything the caller watches.

A standing channel and a watch are set up by a person, not granted by an
agent's tool call to itself: the mutating routes refuse a restricted
principal (an in-sandbox agent credential) with ``403``, the same line
``app/api/agent_schedules.py`` draws for unattended runs.

Postgres-only (A3): ``_service()`` resolves the PG-only repositories first, so
a DuckDB-backed instance answers the typed ``501``.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.artifacts import AuthHeaderIn, _actor, _service, _translate
from app.api.artifacts_models import (
    ArtifactWatch,
    ArtifactWatchesResponse,
    DeliveryTestResult,
    MyWatchesResponse,
    WatchChannel,
    WatchChannelsResponse,
)
from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES
from src.artifacts import watches as w
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe

router = APIRouter(tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])

_require_read = require_artifact_level("read")

_Event = Literal["version", "comment", "read", "expiry"]


class WatchChannelCreate(BaseModel):
    name: str = Field(max_length=w.MAX_CHANNEL_NAME_CHARS, description="Your label, unique among your channels.")
    target_kind: Literal["url", "agent"]
    url: str | None = Field(default=None, description="url channels: the receiver Agnes POSTs digests to.")
    agent: str | None = Field(
        default=None, description="agent channels: your agent's slug, or the id of an agent shared with you."
    )
    instruction: str | None = Field(
        default=None,
        max_length=w.MAX_INSTRUCTION_CHARS,
        description="agent channels: what the agent does with each digest of changes.",
    )
    deliver_to: Literal["agnes", "telegram", "slack", "google_chat"] = Field(
        default="agnes", description="agent channels: where the agent's answer reaches you."
    )
    digest_minutes: int = Field(
        default=w.DEFAULT_DIGEST_MINUTES,
        ge=0,
        le=w.MAX_DIGEST_MINUTES,
        description="Coalesce changes for this many minutes into one delivery; 0 = every change on its own.",
    )
    is_default: bool = Field(
        default=False,
        description="Make this the default channel a watch without a channel uses (your first channel always is).",
    )
    auth_header: AuthHeaderIn | None = Field(
        default=None,
        description="url channels: one request header added to every delivery and test send "
        "(e.g. Authorization). Needs the server's vault key; the value is never returned.",
    )


class WatchChannelUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=w.MAX_CHANNEL_NAME_CHARS)
    url: str | None = Field(
        default=None,
        description="url channels: a new receiver, checked like a new channel's. The channel keeps its id, its "
        "watches and its signing secret. A channel with an auth header needs auth_header (again, or null) "
        "in the same request (409 auth_header_reentry_required).",
    )
    instruction: str | None = Field(default=None, max_length=w.MAX_INSTRUCTION_CHARS)
    deliver_to: Literal["agnes", "telegram", "slack", "google_chat"] | None = None
    digest_minutes: int | None = Field(default=None, ge=0, le=w.MAX_DIGEST_MINUTES)
    active: bool | None = None
    is_default: bool | None = Field(default=None, description="true = make this your default channel.")
    auth_header: AuthHeaderIn | None = Field(
        default=None,
        description="url channels: omit to keep the header, an object to replace it, null to remove it.",
    )


class WatchUpdate(BaseModel):
    events: list[_Event] = Field(
        min_length=1,
        description="Change kinds to deliver from now on — version, comment, read, expiry. Kinds the watch "
        "already has stay allowed; adding read or expiry needs you to manage the artifact (owner or Editor).",
    )


class WatchCreate(BaseModel):
    channel: str | None = Field(
        default=None,
        description="One of your watch channels, by id or name; omitted = your default channel "
        "(409 no_default_channel when you have none).",
    )
    events: list[_Event] | None = Field(
        default=None,
        description="Change kinds to deliver — version, comment, read, expiry; default new versions. A comment "
        "change reaches you only for comments you may see. read and expiry only while you can manage the "
        "artifact (owner or Editor).",
    )


def _person(user: Any) -> str:
    """The signed-in person behind a watch call — never an agent's own
    sandbox credential. Reads too: a person's channels and watches are
    their own private state, which no principal's intersection covers
    (review #4)."""
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "watch_requires_user_credential",
                "message": "watches and watch channels are set up by a person, not by an agent's own tool call",
            },
        )
    return human_id(user)


# ---------------------------------------------------------------------------
# channels
# ---------------------------------------------------------------------------


@router.get("/api/me/artifact-watch-channels", response_model=WatchChannelsResponse, response_model_exclude_unset=True)
def list_watch_channels(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """Your channels, your default (``default_channel_id``), the surfaces an
    agent channel can deliver to right now (``surfaces``) and why one is not
    (``surface_status``: ``ready`` / ``not_linked`` / ``not_reachable`` /
    ``not_configured``; ``google_chat`` only while Google Chat is on),
    and the per-user channel cap."""
    return w.list_channels(_person(user))


@router.post(
    "/api/me/artifact-watch-channels", status_code=201, response_model=WatchChannel, response_model_exclude_unset=True
)
def create_watch_channel(
    body: WatchChannelCreate, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> dict:
    """Create a channel. A URL channel's ``secret`` is shown ONCE."""
    uid = _person(user)
    try:
        row = w.create_channel(uid, **body.model_dump())
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=uid,
        action="artifact.watch_channel.create",
        resource=row["id"],
        params={
            "target_kind": row["target_kind"],
            "deliver_to": row.get("deliver_to"),
            "digest": row["digest_minutes"],
            "is_default": bool(row.get("is_default")),
            "auth_header_name": row.get("auth_header_name"),
        },
    )
    return row


@router.patch(
    "/api/me/artifact-watch-channels/{channel_id}", response_model=WatchChannel, response_model_exclude_unset=True
)
def update_watch_channel(
    channel_id: str, body: WatchChannelUpdate, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> dict:
    """Rename, retune, point a URL channel at a new receiver, switch a channel
    on/off or make it your default (``channel_id`` may be its name). A new URL
    starts a fresh delivery record (failure streak, last status) and is refused
    with ``409 watch_channel_edit_disabled`` while the ``watch_channel_edit``
    switch is off."""
    uid = _person(user)
    fields = body.model_dump(exclude_unset=True)
    try:
        row = w.update_channel(uid, channel_id, **fields)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    params: dict[str, Any] = {"fields": sorted(fields), "auth_header_name": row.get("auth_header_name")}
    if "url" in fields:
        params["url_sha256"] = hashlib.sha256(str(row.get("url") or "").encode()).hexdigest()
    log_safe(user_id=uid, action="artifact.watch_channel.update", resource=row["id"], params=params)
    return row


@router.delete("/api/me/artifact-watch-channels/{channel_id}", status_code=204)
def delete_watch_channel(channel_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> None:
    """Delete a channel and every watch that used it."""
    uid = _person(user)
    try:
        gone = w.delete_channel(uid, channel_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=uid, action="artifact.watch_channel.delete", resource=gone["id"], params={})


@router.post(
    "/api/me/artifact-watch-channels/{channel_id}/test",
    response_model=DeliveryTestResult,
    response_model_exclude_unset=True,
)
def test_watch_channel(channel_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """Send one test through the channel. URL: a signed POST now, answered
    with ``{ok, status_code, error, duration_ms}``. Agent: one real run of the
    agent (``{ok, job_id, run_id}``) whose answer is relayed like a real one."""
    uid = _person(user)
    try:
        channel = w.get_channel(uid, channel_id)
        result = w.test_channel(uid, channel["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=uid,
        action="artifact.watch_channel.test",
        resource=channel["id"],
        params={"target_kind": channel["target_kind"], "ok": result.get("ok")},
    )
    return result


# ---------------------------------------------------------------------------
# owner webhooks: "Send test" before the webhook exists
# ---------------------------------------------------------------------------

_require_manage = require_artifact_level("manage")


class WebhookTestUrl(BaseModel):
    url: str = Field(max_length=2048, description="The receiver to try — it need not be a saved webhook yet.")
    auth_header: AuthHeaderIn | None = Field(
        default=None,
        description="One request header added to the test send. Nothing is stored.",
    )


@router.post(
    "/api/artifacts/{artifact_id}/webhooks/test-url",
    response_model=DeliveryTestResult,
    response_model_exclude_unset=True,
)
def send_webhook_test_url(
    body: WebhookTestUrl, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    """Send one signed ``kinds: ["test"]`` delivery to a URL before saving it
    as a webhook (manage). ``200`` with ``{status_code, ok, error,
    duration_ms}`` whatever the receiver answered; ``400`` for a URL the SSRF
    rules refuse; ``429`` past ``max_webhook_tests_per_hour``."""
    user, pub, level = ctx
    try:
        result = svc.send_test_url(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            url=body.url,
            auth_header=body.auth_header.model_dump() if body.auth_header is not None else None,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    # The URL is the caller's content, not ours to keep: only the outcome.
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.test_url",
        resource=pub["id"],
        params={"ok": result["ok"], "status_code": result["status_code"]},
    )
    return result


# ---------------------------------------------------------------------------
# watches
# ---------------------------------------------------------------------------


@router.get("/api/me/artifact-watches", response_model=MyWatchesResponse, response_model_exclude_unset=True)
def list_my_watches(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """Every artifact you watch, with its channel and last delivery status."""
    from app.artifacts.access import effective_level

    uid = _person(user)
    rows = svc.watches.list_watches_for_user(uid)
    titles: dict[str, Any] = {}
    hidden: set[str] = set()
    for row in rows:
        pid = row["artifact_id"]
        if pid not in titles and pid not in hidden:
            pub = svc.repo.get(pid)
            # A trashed artifact is invisible to everyone but its owner and
            # Admins (PR #2969 decision 4) — its watch row, title included.
            if pub and pub.get("status") == "trashed" and effective_level(user, pub) is None:
                hidden.add(pid)
                continue
            titles[pid] = (pub or {}).get("title")
        if pid in hidden:
            continue
        row["artifact_title"] = titles[pid]
    return {"data": [row for row in rows if row["artifact_id"] not in hidden]}


@router.get(
    "/api/artifacts/{artifact_id}/watches", response_model=ArtifactWatchesResponse, response_model_exclude_unset=True
)
def list_watches(
    all_users: bool = Query(False, alias="all"),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Your watches on this artifact. ``?all=true``: every user's — admin only,
    for support; an owner or manager never sees who watches their artifact."""
    from app.auth.elevation import admin_reach

    user, pub, level = ctx
    if all_users:
        if not admin_reach(user, rolling_out=True):
            raise HTTPException(status_code=403, detail={"error": "admin_only", "message": "?all=true is for admins"})
        rows = svc.list_all_watches(pub["id"])
        log_safe(
            user_id=human_id(user),
            action="artifact.watch.list_all",
            resource=pub["id"],
            params={"count": len(rows)},
        )
        return {"data": rows, "scope": "all"}
    _person(user)
    try:
        rows = svc.list_watches(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"data": rows, "scope": "own"}


@router.post(
    "/api/artifacts/{artifact_id}/watches",
    status_code=201,
    response_model=ArtifactWatch,
    response_model_exclude_unset=True,
)
def create_watch(body: WatchCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Watch this artifact through one of your channels (your default one
    when ``channel`` is omitted)."""
    user, pub, level = ctx
    uid = _person(user)
    try:
        row = svc.create_watch(
            actor=_actor(user, level=level), artifact_id=pub["id"], channel=body.channel, events=body.events
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=uid,
        action="artifact.watch.create",
        resource=pub["id"],
        params={"watch_id": row["id"], "channel_id": row["channel_id"], "events": row["events"]},
    )
    return row


@router.patch(
    "/api/artifacts/{artifact_id}/watches/{watch_id}",
    response_model=ArtifactWatch,
    response_model_exclude_unset=True,
)
def update_watch(
    watch_id: str, body: WatchUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Change which kinds of change one of your watches delivers. The watch
    keeps its id and anything already queued for its channel's next digest.
    Kinds the watch already has stay allowed; a kind it gains passes the same
    check as a new watch (read and expiry only while you can manage the
    artifact)."""
    user, pub, level = ctx
    uid = _person(user)
    try:
        row = svc.update_watch(
            actor=_actor(user, level=level), artifact_id=pub["id"], watch_id=watch_id, events=body.events
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=uid,
        action="artifact.watch.update",
        resource=pub["id"],
        params={"watch_id": watch_id, "events": row["events"]},
    )
    return row


@router.delete("/api/artifacts/{artifact_id}/watches/{watch_id}", status_code=204)
def delete_watch(watch_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    uid = _person(user)
    try:
        svc.delete_watch(actor=_actor(user, level=level), artifact_id=pub["id"], watch_id=watch_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=uid, action="artifact.watch.delete", resource=pub["id"], params={"watch_id": watch_id})


__all__ = ["router"]
