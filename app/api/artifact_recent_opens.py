from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.artifacts.access import require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts import lifecycle, recent_opens
from src.audit_helpers import log_safe

log = logging.getLogger(__name__)

router = APIRouter(tags=["artifacts"])

_CURSOR_MAX = 400
_ARTIFACT_ID_MAX = 200
_SERVICE_CREDENTIALS = frozenset({"a service token", "a Storage API token"})


class RecentArtifact(BaseModel):
    artifact_id: str
    last_opened_at: datetime
    accessible: bool
    title: str | None = None
    title_seen: str | None = None
    owner_name: str | None = None
    web_url: str | None = None
    reader_url: str | None = None
    status: str | None = None
    updated_at: datetime | None = None
    cover_source: str | None = None
    cover_url: str | None = None
    content_kind: str | None = None
    presentation: str | None = None
    data_mode: str | None = None
    verifiable_numbers: int | None = None
    owner_user_id: str | None = None
    changed_since_opened: bool | None = None


class RecentArtifactsResponse(BaseModel):
    items: list[RecentArtifact]
    next_cursor: str | None = None
    effective_retention_days: int
    source: str = "server"


class RecentArtifactsSettings(BaseModel):
    effective_retention_days: int = Field(
        description="Days your history is kept now: your choice, capped by the server."
    )
    user_retention_days: int | None = Field(description="Your own choice, or null to follow the server.")
    server_retention_days: int = Field(description="The server's limit; your choice can only be shorter.")
    note: str | None = Field(default=None, description="Set when your choice is capped by a lower server limit.")


class RecentArtifactsSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retention_days: Any = Field(
        description="A whole number of days from 1 to the server's limit, or null to follow the server."
    )


class RecentArtifactRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(max_length=_ARTIFACT_ID_MAX)


@dataclass(frozen=True)
class _Caller:
    user_id: str
    user: Any
    agent: bool = False
    scope_ids: list[str] | None = None
    scope_agent_id: str | None = None


def _refuse(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"error": code, "message": message})


def _personal_agent_caller(principal: Any) -> _Caller:
    from app.artifacts.access import restricted_principal_scope
    from src.personal_agent.settings import feature_enabled
    from src.repositories import personal_agents_repo, users_repo

    owner_id = str(principal.owner_user_id or "")
    binding = personal_agents_repo().get_by_agent(str(principal.agent_id))
    if not owner_id or binding is None or str(binding.get("user_id")) != owner_id or not feature_enabled():
        raise _refuse("recent_artifacts_person_only", "Recently opened belongs to a person, not to this agent")
    if principal.caller_user_id and str(principal.caller_user_id) != owner_id:
        raise _refuse("recent_artifacts_person_only", "Recently opened belongs to a person, not to this agent")
    owner = users_repo().get_by_id(owner_id)
    if not owner or owner.get("active") is False or owner.get("deactivated_at"):
        raise _refuse("recent_artifacts_person_only", "Recently opened belongs to a person, not to this agent")
    scope = restricted_principal_scope(principal) or ([], None)
    return _Caller(user_id=owner_id, user=principal, agent=True, scope_ids=list(scope[0]), scope_agent_id=scope[1])


def _personal_agent_conversation(session_id: str, user: dict) -> _Caller | None:
    from app.auth.run_identity import agent_is_paused, session_run_is_yielded
    from src.agent_scope_intersection import resolve_caller_authority
    from src.personal_agent.settings import feature_enabled
    from src.repositories import agents_repo, chat_session_repo, personal_agents_repo

    if not feature_enabled():
        return None
    person_id = str(user["id"])
    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", "") or "") if session is not None else ""
    if not agent_id:
        return None
    if str(getattr(session, "user_email", "") or "").lower() != str(user.get("email") or "").lower():
        return None
    binding = personal_agents_repo().get_by_agent(agent_id)
    if binding is None or str(binding.get("user_id")) != person_id:
        return None
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None or str(agent.get("owner_user_id")) != person_id:
        return None
    if user.get("active") is False or agent_is_paused(agent_id) or session_run_is_yielded(session_id):
        return None
    authority = resolve_caller_authority(agent_id, person_id)
    scope = sorted(authority.get("artifact", frozenset()))
    return _Caller(user_id=person_id, user=user, agent=True, scope_ids=scope, scope_agent_id=agent_id)


def _caller(request: Request, user: Any, *, agent_allowed: bool, login_allowed: bool = False) -> _Caller:
    from app.auth.dependencies import non_interactive_credential_kind
    from app.auth.session_binding import request_chat_session_id
    from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
    from src.source_access.principal import is_view_as
    from app.auth_context import CREDENTIAL_SESSION, CREDENTIAL_USER_PAT, classify_credential
    from src.artifacts.identity import is_agent_credential

    refused = _refuse("recent_artifacts_person_only", "Recently opened belongs to a person, not to this credential")
    if is_view_as(user):
        raise _refuse("recent_artifacts_view_as", "Recently opened is not shown or changed while viewing as someone")
    if isinstance(user, AgentPrincipal):
        if not agent_allowed:
            raise refused
        return _personal_agent_caller(user)
    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES) or is_agent_credential(user):
        raise refused
    kind = non_interactive_credential_kind(request)
    session_id = request_chat_session_id(request, user)
    if session_id or kind == "a chat-session credential":
        personal = _personal_agent_conversation(session_id, user) if agent_allowed and session_id else None
        if personal is None:
            raise refused
        return personal
    if kind in _SERVICE_CREDENTIALS:
        raise refused
    if kind == "an MCP connector token":
        if user.get("token_type") != "mcp_oauth":
            raise refused
        return _Caller(user_id=str(user["id"]), user=user)
    credential = classify_credential(user)
    own_login = login_allowed and recent_opens.is_own_login(user)
    if credential not in (CREDENTIAL_SESSION, CREDENTIAL_USER_PAT) and not own_login:
        raise refused
    return _Caller(user_id=str(user["id"]), user=user)


def _repo() -> Any:
    from src.repositories import artifact_recent_opens_repo

    return artifact_recent_opens_repo()


def _encode_cursor(at: datetime, artifact_id: str) -> str:
    raw = f"{at.astimezone(UTC).isoformat()}|{artifact_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _invalid_cursor() -> HTTPException:
    return HTTPException(status_code=422, detail={"error": "invalid_cursor", "message": "the cursor is not valid"})


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("utf-8")
        stamp, artifact_id = raw.split("|", 1)
        at = datetime.fromisoformat(stamp)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise _invalid_cursor() from None
    if at.tzinfo is None or not recent_opens.valid_artifact_id(artifact_id):
        raise _invalid_cursor()
    return at, artifact_id


def _readable_rows(caller: _Caller, ids: list[str]) -> dict[str, dict]:
    from app.artifacts import access as pub_access
    from src.brain_pages.access import readable_brain_ids
    from src.repositories import artifacts_repo

    if not ids:
        return {}
    kwargs: dict[str, Any] = {
        "group_ids": pub_access._group_ids(caller.user_id),
        "include_everyone": pub_access._reaches_everyone(caller.user_id),
        "view": "all",
        "is_admin": False,
        "include_trashed": False,
        "artifact_ids": ids,
        "limit": len(ids),
        "brain_ids": readable_brain_ids(caller.user),
        "with_brain": True,
    }
    if caller.scope_ids is not None:
        kwargs["principal_ids"] = caller.scope_ids
        kwargs["principal_agent_id"] = caller.scope_agent_id
    elif not caller.agent and pub_access.admin_sees_every_artifact(caller.user):
        kwargs["view"] = "instance"
        kwargs["is_admin"] = True
    rows, _total = artifacts_repo().list_view(caller.user_id, **kwargs)
    return {str(row["id"]): row for row in rows if row.get("status") != "trashed"}


def _public_link_rows(entries: list[dict]) -> dict[str, dict]:
    from app.artifacts.access import public_link_active
    from app.instance_config import artifacts_config
    from src.artifacts.secrets import password_active
    from src.repositories import artifacts_repo

    if artifacts_config().get("external_access") == "deny":
        return {}
    wanted = {str(e["artifact_id"]): e["opened_share_id"] for e in entries if e.get("opened_share_id")}
    if not wanted:
        return {}
    found = artifacts_repo().get_many(sorted(wanted))
    out: dict[str, dict] = {}
    for artifact_id, artifact in found.items():
        if artifact.get("status") == "trashed" or artifact.get("import_state"):
            continue
        if str(artifact.get("share_id") or "") != str(wanted[artifact_id]):
            continue
        if public_link_active(artifact) and not password_active(artifact):
            out[artifact_id] = artifact
    return out


def _reader_url(share_id: str) -> str | None:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for

    return reader_urls_for({"share_id": share_id}, artifacts_config()).get("url")


def _cover(readable: dict, artifact_id: str) -> dict[str, str]:
    from src.artifacts import covers, previews

    if str(readable.get("id") or "") != artifact_id:
        return {}
    return covers.cover_fields(previews.apply_rendered(dict(readable), audience=previews.MEMBER))


def _verifiable_numbers(readable: dict) -> int:
    from app import instance_config

    return int(readable.get("verifiable_numbers") or 0) if instance_config.get_metric_governance_enabled() else 0


def _mark_changed(repo: Any, user_id: str, items: list[dict]) -> list[dict]:
    ids = [item["artifact_id"] for item in items if item.get("accessible")]
    changed = repo.changed_by_others(user_id, ids) if ids else set()
    for item in items:
        if item.get("accessible"):
            item["changed_since_opened"] = item["artifact_id"] in changed
    return items


def _item(entry: dict, readable: dict | None, public: dict | None, *, status_on: bool) -> dict:
    base = {
        "artifact_id": str(entry["artifact_id"]),
        "last_opened_at": entry["last_opened_at"],
    }
    if readable is not None:
        return {
            **base,
            "accessible": True,
            "title": readable.get("title"),
            "owner_name": readable.get("owner_name") or readable.get("owner_email"),
            "web_url": "/artifacts/" + quote(str(entry["artifact_id"]), safe=""),
            "reader_url": _reader_url(str(readable["share_id"])) if readable.get("share_id") else None,
            "status": lifecycle.visible_status(readable.get("status"), enabled=status_on),
            "updated_at": readable.get("updated_at"),
            "owner_user_id": str(readable["owner_user_id"]) if readable.get("owner_user_id") else None,
            "content_kind": readable.get("content_kind"),
            "presentation": readable.get("presentation"),
            "data_mode": readable.get("data_mode"),
            "verifiable_numbers": _verifiable_numbers(readable),
            **_cover(readable, str(entry["artifact_id"])),
        }
    if public is not None:
        return {
            **base,
            "accessible": True,
            "title": public.get("title"),
            "reader_url": _reader_url(str(entry["opened_share_id"])),
            "status": lifecycle.visible_status(public.get("status"), enabled=status_on),
            "updated_at": public.get("updated_at"),
        }
    return {**base, "accessible": False, "title_seen": entry["title_seen"]}


def _settings_body(user_days: int | None) -> dict:
    server = recent_opens.server_retention_days()
    effective = recent_opens.effective_days(user_days, server)
    note = None
    if user_days is not None and user_days > server:
        note = (
            f"Your choice of {user_days} days is capped at the server's {server} days. It applies again "
            "if the server limit is raised."
        )
    return {
        "effective_retention_days": effective,
        "user_retention_days": user_days,
        "server_retention_days": server,
        "note": note,
    }


@router.get(
    "/api/me/recent-artifacts",
    response_model=RecentArtifactsResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(require_artifacts_enabled)],
)
def list_recent_artifacts(
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=_CURSOR_MAX),
    user: Any = Depends(get_current_user),
) -> dict:
    """Your own Recently opened artifacts, newest first; only you see it.

    An open is you opening an artifact in a browser (the reader page or the
    artifact page) or in an iPhone app version that counts them.
    CLI and agent reads never count, and opens within about a minute
    of each other count once, so the order is approximate within a
    minute. Each item has ``artifact_id``, ``last_opened_at`` and
    ``accessible``. An accessible item adds ``title``, ``owner_name``,
    ``web_url``, ``reader_url``, ``status``, ``updated_at``, ``cover_source``
    and ``cover_url`` (the same card cover the artifact list shows),
    ``content_kind``, ``presentation``, ``data_mode``, ``verifiable_numbers``,
    ``owner_user_id`` and
    ``changed_since_opened`` (someone else published a change more than a
    minute after your last open); one you can no
    longer open carries only ``title_seen``, the title it had when you opened
    it. Pass ``next_cursor`` back as ``cursor`` for the next page. Your own
    personal artifact agent sees only the items within its reach. The sign-in of
    ``agnes auth login`` and of the iPhone app reads this list with the surface
    it has, and changes nothing in it. Answers ``404 recent_artifacts_disabled``
    while the feature is off.
    """
    caller = _caller(request, user, agent_allowed=True, login_allowed=True)
    if not recent_opens.enabled():
        raise HTTPException(
            status_code=404,
            detail={"error": "recent_artifacts_disabled", "message": "Recently opened is not turned on here"},
        )
    after = _decode_cursor(cursor) if cursor else None
    repo = _repo()
    days = recent_opens.effective_days(repo.user_retention_days(caller.user_id), recent_opens.server_retention_days())
    try:
        repo.prune_user(caller.user_id, recent_opens.server_retention_days())
    except Exception as exc:
        log.warning("recently opened: pruning on read failed (%s)", type(exc).__name__)
    if caller.agent:
        items, last = _agent_page(caller, repo, days=days, limit=limit, after=after)
    else:
        items, last = _person_page(caller, repo, days=days, limit=limit, after=after)
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "items": items,
        "next_cursor": _encode_cursor(last["last_opened_at"], str(last["artifact_id"])) if last else None,
        "effective_retention_days": days,
        "source": "server",
    }


def _person_page(
    caller: _Caller, repo: Any, *, days: int, limit: int, after: tuple[datetime, str] | None
) -> tuple[list[dict], dict | None]:
    entries = repo.page(caller.user_id, days=days, limit=limit + 1, after=after)
    more = len(entries) > limit
    entries = entries[:limit]
    readable = _readable_rows(caller, [str(e["artifact_id"]) for e in entries])
    public = _public_link_rows([e for e in entries if str(e["artifact_id"]) not in readable])
    status_on = lifecycle.status_enabled()
    items = _mark_changed(
        repo,
        caller.user_id,
        [
            _item(e, readable.get(str(e["artifact_id"])), public.get(str(e["artifact_id"])), status_on=status_on)
            for e in entries
        ],
    )
    return items, (entries[-1] if more and entries else None)


def _agent_page(
    caller: _Caller, repo: Any, *, days: int, limit: int, after: tuple[datetime, str] | None
) -> tuple[list[dict], dict | None]:
    from app.artifacts import access as pub_access
    from src.brain_pages.access import readable_brain_ids

    entries = repo.page_visible(
        caller.user_id,
        days=days,
        limit=limit + 1,
        after=after,
        group_ids=pub_access._group_ids(caller.user_id),
        include_everyone=pub_access._reaches_everyone(caller.user_id),
        principal_ids=caller.scope_ids or [],
        principal_agent_id=caller.scope_agent_id,
        brain_ids=readable_brain_ids(caller.user),
    )
    more = len(entries) > limit
    entries = entries[:limit]
    status_on = lifecycle.status_enabled()
    items = _mark_changed(repo, caller.user_id, [_item(entry, entry, None, status_on=status_on) for entry in entries])
    return items, (entries[-1] if more and entries else None)


@router.delete("/api/me/recent-artifacts", status_code=204)
def clear_recent_artifacts(request: Request, user: Any = Depends(get_current_user)) -> Response:
    """Clear your whole Recently opened history at once.

    Works whether or not the feature is turned on. An open that was already
    on its way when you cleared is not added back.
    """
    caller = _caller(request, user, agent_allowed=False)
    removed = _repo().clear(caller.user_id, cleared_at=datetime.now(UTC))
    log_safe(
        user_id=caller.user_id,
        action="artifact.recent.clear",
        resource="recent-artifacts",
        params={"count": int(removed)},
    )
    return Response(status_code=204)


@router.post("/api/me/recent-artifacts/remove", status_code=204)
def remove_recent_artifact(
    request: Request,
    body: RecentArtifactRemove = Body(...),
    user: Any = Depends(get_current_user),
) -> Response:
    """Remove one artifact from your Recently opened history.

    Opening it again adds it back. An id that is not in your history changes
    nothing. Works whether or not the feature is turned on.
    """
    caller = _caller(request, user, agent_allowed=False)
    if not recent_opens.valid_artifact_id(body.artifact_id):
        raise HTTPException(
            status_code=422, detail={"error": "invalid_artifact_id", "message": "artifact_id is not a valid id"}
        )
    _repo().remove(caller.user_id, body.artifact_id)
    return Response(status_code=204)


@router.get("/api/me/recent-artifacts/settings", response_model=RecentArtifactsSettings)
def get_recent_artifacts_settings(request: Request, user: Any = Depends(get_current_user)) -> dict:
    """How long your Recently opened history is kept: your choice, the server's limit and the effective days."""
    caller = _caller(request, user, agent_allowed=False)
    return _settings_body(_repo().user_retention_days(caller.user_id))


def _valid_days(value: Any, server: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_retention_days", "message": "retention_days is a whole number of at least 1"},
        )
    if value > server:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "retention_above_server",
                "message": f"retention_days cannot be longer than the server's {server} days",
                "server_retention_days": server,
            },
        )
    return value


@router.put("/api/me/recent-artifacts/settings", response_model=RecentArtifactsSettings)
def update_recent_artifacts_settings(
    request: Request,
    body: RecentArtifactsSettingsUpdate = Body(...),
    user: Any = Depends(get_current_user),
) -> dict:
    """Choose how long your Recently opened history is kept.

    ``retention_days`` is a whole number from 1 to the server's limit, or
    ``null`` to follow the server. A shorter time deletes older entries at
    once; they do not come back if you choose a longer time later. Works
    whether or not the feature is turned on.
    """
    caller = _caller(request, user, agent_allowed=False)
    server = recent_opens.server_retention_days()
    days = _valid_days(body.retention_days, server)
    _repo().set_retention(caller.user_id, days, server_days=server)
    log_safe(
        user_id=caller.user_id,
        action="artifact.recent.settings_update",
        resource="recent-artifacts",
        params={"retention_days": days},
    )
    return _settings_body(days)


@router.post(
    "/api/artifacts/{artifact_id}/opened",
    status_code=204,
    dependencies=[Depends(require_artifacts_enabled)],
)
def artifact_opened(
    request: Request,
    access: tuple = Depends(require_artifact_level("read")),
) -> Response:
    """Record that you opened this artifact, for your own Recently opened history.

    The web app calls it for its artifact page and an iPhone app version that
    counts opens when a document is shown; nothing else should. Answers 204
    in every case. It records for a browser session and for the sign-in of the iPhone app (a
    ``cli-login`` token with the stack surface), and nothing for another
    token, an agent, view-as, or while the feature is off.
    """
    from src.audit_context import request_started_at

    user, artifact, _level = access
    started = request_started_at()
    try:
        if started is not None and recent_opens.enabled() and recent_opens.open_qualifies(request, user):
            recent_opens.record(
                user_id=str(user["id"]),
                artifact_id=str(artifact["id"]),
                title=artifact.get("title"),
                share_id=None,
                opened_at=started,
            )
    except Exception as exc:
        log.warning("recently opened: a web open could not be recorded (%s)", type(exc).__name__)
    return Response(status_code=204)
