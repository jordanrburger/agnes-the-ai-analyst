from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from fastapi import HTTPException

from src.artifacts.errors import (
    ArtifactError,
    InsufficientLevel,
    MessageTooLong,
    NotFound,
    QuotaExceeded,
    RequestClosed,
    RequestDeclinedRecently,
)

logger = logging.getLogger(__name__)

MESSAGE_MAX = 1000
REQUESTER_DAILY_QUOTA = 150
DECLINE_COOLDOWN = timedelta(days=7)
REQUEST_LEVEL = "read"
PENDING_RENOTIFY_AFTER = timedelta(days=7)
LIST_SCAN_PAGE = 200
ARTIFACT_BINNED = "Artifact moved to the bin"
ARTIFACT_DELETED = "Artifact deleted"
NO_LONGER_NEEDED = "No longer needed"
ALREADY_HAD_ACCESS = "They already had access"


class RequestState(str, Enum):
    FORM = "form"
    PENDING = "pending"
    DECLINED = "declined"
    HAS_ACCESS = "has_access"


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _gate() -> None:
    from app.artifacts.access import ensure_artifacts_enabled

    ensure_artifacts_enabled()


def _repo():
    from src.repositories import artifact_access_requests_repo

    return artifact_access_requests_repo()


def _artifacts():
    from src.repositories import artifacts_repo

    return artifacts_repo()


def _is_person_account(user: Any) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    return not isinstance(user, PRINCIPAL_TYPES) and is_person(user) and user.get("active") is not False


def _view_as_active(user: Any) -> bool:
    from src.source_access.principal import is_view_as

    return is_view_as(user)


def resolve_link(share_id: str) -> dict | None:
    _gate()
    artifact = _artifacts().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        return None
    return artifact


def may_ask_for_access(user: Any) -> bool:
    return _is_person_account(user) and not _view_as_active(user)


def request_eligible(artifact: dict, user: Any) -> bool:
    from app.artifacts.reader_auth import reader_level

    if artifact.get("status") == "trashed":
        return False
    if not may_ask_for_access(user):
        return False
    return reader_level(user, artifact) is None


def _has_access(artifact: dict, requester: dict) -> bool:
    from app.artifacts.reader_auth import reader_level

    return reader_level(requester, artifact) is not None


def _within_cooldown(declined: dict | None) -> bool:
    if declined is None or declined.get("decided_at") is None:
        return False
    return datetime.now(UTC) - declined["decided_at"] < DECLINE_COOLDOWN


def _stale(row: dict) -> bool:
    created = row.get("created_at")
    return created is not None and datetime.now(UTC) - created >= PENDING_RENOTIFY_AFTER


def page_state(artifact: dict, user: Any) -> tuple[RequestState, dict | None]:
    from app.artifacts.access import human_id
    from app.artifacts.reader_auth import reader_level

    if reader_level(user, artifact) is not None:
        return RequestState.HAS_ACCESS, None
    repo = _repo()
    uid = human_id(user)
    pending = repo.pending_for(artifact["id"], uid)
    if pending is not None and not _stale(pending):
        return RequestState.PENDING, pending
    declined = repo.latest_for(artifact["id"], uid, status="declined")
    if _within_cooldown(declined):
        return RequestState.DECLINED, declined
    return RequestState.FORM, None


def create_request(share_id: str, user: Any, message: str, *, notify: bool = True) -> tuple[dict, bool]:
    artifact = resolve_link(share_id)
    if artifact is None or not request_eligible(artifact, user):
        raise NotFound("artifact not found")
    text = (message or "").strip()
    if len(text) > MESSAGE_MAX:
        raise MessageTooLong(f"the message is limited to {MESSAGE_MAX} characters")
    repo = _repo()
    artifacts = _artifacts()
    uid = str(user["id"])
    created: dict | None = None
    replaced: str | None = None
    with artifacts.engine.begin() as conn:
        existing = repo.pending_for(artifact["id"], uid, conn=conn)
        if existing is not None and not _stale(existing):
            return existing, False
        if existing is not None:
            repo.transition(conn, existing["id"], to="cancelled", decided_by=None)
            replaced = existing["id"]
        if _within_cooldown(repo.latest_for(artifact["id"], uid, status="declined", conn=conn)):
            raise RequestDeclinedRecently(
                "this request was declined recently", hint="you can ask again after a few days"
            )
        used = artifacts.bump_counter(conn, "access_requests", uid, _utc_day())
        if used > REQUESTER_DAILY_QUOTA:
            raise QuotaExceeded("too many access requests today", hint="try again tomorrow")
        created = repo.create(conn, artifact_id=artifact["id"], requester_user_id=uid, message=text)
        if created is None:
            existing = repo.pending_for(artifact["id"], uid, conn=conn)
            if existing is None:
                raise RequestClosed("the request could not be created, try again")
            return existing, False
    if replaced:
        resolve_owner_notice(replaced)
    if notify:
        _notify_owner_of(created)
    return created, True


def _notify_owner_of(row: dict) -> None:
    from src.artifacts import access_request_notify

    access_request_notify.notify_owner(row["id"])


_OUTCOME = {
    "approved": "Approved by {who}",
    "declined": "Declined by {who}",
    "resolved": ALREADY_HAD_ACCESS,
    "cancelled": NO_LONGER_NEEDED,
}


def _decider_name(decider: Any) -> str:
    if not decider:
        return "someone"
    return str(decider.get("name") or decider.get("email") or "someone")


def resolve_owner_notice(request_id: str, decider: Any = None) -> None:
    from app.notifications import resolve_notifications

    outcome = None
    by_user_id = None
    try:
        row = _repo().get(request_id)
        template = _OUTCOME.get(str(row.get("status"))) if row else None
        if decider is None and row and row.get("decided_by"):
            from src.repositories import users_repo

            decider = users_repo().get_by_id(row["decided_by"])
        outcome = template.format(who=_decider_name(decider)) if template else None
        if decider and decider.get("id") is not None:
            by_user_id = str(decider["id"])
    except Exception:
        logger.warning("access-request: could not describe how %s ended", request_id, exc_info=True)
    resolve_notifications(f"access_request:{request_id}:created", outcome, by_user_id=by_user_id)


def _notice_key(request_id: str) -> str:
    return f"access_request:{request_id}:created"


def _stranded_reason(artifact: dict | None, requester: dict | None) -> str | None:
    if artifact is None:
        return ARTIFACT_DELETED
    if artifact.get("status") == "trashed":
        return ARTIFACT_BINNED
    if requester is None or requester.get("active") is False:
        return NO_LONGER_NEEDED
    if _has_access(artifact, requester):
        return ALREADY_HAD_ACCESS
    return None


def reconcile_open_notices(*, artifact_id: str | None = None, requester_user_id: str | None = None) -> int:
    from app.notifications import resolve_notifications
    from src.repositories import RequiresPostgresBackend, users_repo

    closed = 0
    try:
        artifacts = _artifacts()
        users = users_repo()
        after = None
        while True:
            rows = _repo().with_open_notice(artifact_id=artifact_id, requester_user_id=requester_user_id, after=after)
            for row in rows:
                if row["status"] != "pending":
                    resolve_owner_notice(row["id"])
                    closed += 1
                    continue
                reason = _stranded_reason(artifacts.get(row["artifact_id"]), users.get_by_id(row["requester_user_id"]))
                if reason == ALREADY_HAD_ACCESS:
                    with artifacts.engine.begin() as conn:
                        _repo().transition(conn, row["id"], to="resolved", decided_by=None)
                if reason is not None:
                    resolve_notifications(_notice_key(row["id"]), reason)
                    closed += 1
            if len(rows) < 500:
                break
            after = (rows[-1]["created_at"], rows[-1]["id"])
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("access-request: could not reconcile open notices", exc_info=True)
    return closed


def pending_request_ids(artifact_id: str) -> list[str]:
    try:
        return [row["id"] for row in _repo().pending_in_scope(artifact_id=artifact_id)]
    except Exception:
        logger.warning("access-request: could not list pending requests for %s", artifact_id, exc_info=True)
        return []


def resolve_notices_for_gone_artifact(artifact_id: str, reason: str, request_ids: list[str] | None = None) -> None:
    from app.notifications import resolve_notifications

    ids = request_ids if request_ids is not None else pending_request_ids(artifact_id)
    for request_id in ids:
        resolve_notifications(_notice_key(request_id), reason)


def rearm_notices_after_restore(artifact_id: str) -> None:
    from app.notifications import reopen_notification

    try:
        artifact = _artifacts().get(artifact_id)
        if artifact is None:
            return
        for row in _repo().pending_in_scope(artifact_id=artifact_id):
            if _effective_pending(row, artifact):
                reopen_notification(_notice_key(row["id"]), ARTIFACT_BINNED)
    except Exception:
        logger.warning("access-request: could not re-arm notices for artifact %s", artifact_id, exc_info=True)


def _notify_requester_declined(row: dict) -> None:
    from src.artifacts import access_request_notify

    access_request_notify.notify_declined(row)


def _is_admin(user: Any) -> bool:
    from app.auth.elevation import admin_reach

    return admin_reach(user)


def _may_decide(artifact: dict, decider: Any) -> bool:
    if not _is_person_account(decider):
        return False
    return str(artifact.get("owner_user_id")) == str(decider["id"]) or _is_admin(decider)


def _effective_pending(row: dict, artifact: dict) -> bool:
    from src.repositories import users_repo

    if artifact.get("status") == "trashed":
        return False
    requester = users_repo().get_by_id(row["requester_user_id"])
    if requester is None or requester.get("active") is False:
        return False
    return not _has_access(artifact, requester)


def list_requests(
    user: Any,
    *,
    artifact_id: str | None = None,
    request_id: str | None = None,
    status: str = "pending",
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    _gate()
    if not _is_person_account(user) or _view_as_active(user):
        raise InsufficientLevel("this action needs a signed-in person")
    admin = _is_admin(user)
    owner_filter: str | None = None if admin else str(user["id"])
    if artifact_id is not None:
        artifact = _artifacts().get(artifact_id)
        if artifact is None or not _may_decide(artifact, user):
            raise NotFound("artifact not found")
    repo = _repo()
    if status != "pending" and request_id is None:
        return repo.list(owner_user_id=owner_filter, artifact_id=artifact_id, status=status, limit=limit, offset=offset)
    from src.repositories import users_repo

    if status != "pending":
        raise ArtifactError("invalid_filter", 422, "request_id finds pending requests only.")
    users = users_repo()
    live: list[dict] = []
    skipped = 0
    cursor = 0
    while len(live) < limit:
        rows = repo.list(
            owner_user_id=owner_filter, artifact_id=artifact_id, status=status, limit=LIST_SCAN_PAGE, offset=cursor
        )
        for row in rows:
            if request_id is not None and row["id"] != request_id:
                continue
            if not _row_actionable(row, users):
                continue
            if skipped < offset:
                skipped += 1
                continue
            live.append(row)
            if len(live) == limit:
                break
        if len(rows) < LIST_SCAN_PAGE:
            break
        cursor += LIST_SCAN_PAGE
    return live


def _row_actionable(row: dict, users: Any) -> bool:
    if row.get("artifact_status") == "trashed" or row.get("requester_active") is False:
        return False
    artifact = _artifacts().get(row["artifact_id"])
    requester = users.get_by_id(row["requester_user_id"])
    return artifact is not None and requester is not None and not _has_access(artifact, requester)


def _load_for_decision(request_id: str, decider: Any) -> tuple[dict, dict]:
    _gate()
    row = _repo().get(request_id)
    if row is None:
        raise NotFound("request not found")
    artifact = _artifacts().get(row["artifact_id"])
    if artifact is None or not _may_decide(artifact, decider):
        raise NotFound("request not found")
    if _view_as_active(decider):
        raise InsufficientLevel("a view-as session cannot decide access requests")
    if row["status"] != "pending":
        raise RequestClosed("this request was already answered")
    return row, artifact


def _close(request_id: str, to: str, decider: Any) -> dict:
    repo = _repo()
    with _artifacts().engine.begin() as conn:
        if not repo.transition(conn, request_id, to=to, decided_by=str(decider["id"])):
            raise RequestClosed("this request was already answered")
    resolve_owner_notice(request_id, decider)
    return repo.get(request_id)


def _reconcile(row: dict, artifact: dict, decider: Any) -> dict | None:
    from src.repositories import users_repo

    requester = users_repo().get_by_id(row["requester_user_id"])
    if artifact.get("status") == "trashed" or requester is None or requester.get("active") is False:
        _close(row["id"], "cancelled", decider)
        raise RequestClosed("this request is no longer open")
    if _has_access(artifact, requester):
        return _close(row["id"], "resolved", decider)
    return None


def _as_artifact_error(exc: HTTPException) -> ArtifactError:
    detail = exc.detail
    if isinstance(detail, dict):
        extra = {k: v for k, v in detail.items() if k not in ("error", "message", "hint")}
        return ArtifactError(
            str(detail.get("error") or "error"),
            exc.status_code,
            str(detail.get("message") or detail.get("error") or ""),
            hint=detail.get("hint"),
            extra=extra,
        )
    return ArtifactError(str(detail), exc.status_code, str(detail))


def quick_share_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_quick_share"))


def approval_level(raw: str | None) -> str:
    from app.artifacts.access import normalize_level

    if raw is None:
        return REQUEST_LEVEL
    level = normalize_level(raw)
    if level is None:
        raise ArtifactError("invalid_level", 422, "The role must be Reader, Commenter or Editor.", extra={"level": raw})
    if level != REQUEST_LEVEL and not quick_share_enabled():
        raise ArtifactError("level_not_available", 422, "An access request can only be approved as Reader.")
    return level


def _may_grant(artifact: dict, user: Any) -> bool:
    from app.api.sharing import _admin_shares_for_others

    owner = artifact.get("owner_user_id")
    if str(owner) == str(user["id"]):
        return True
    return _admin_shares_for_others(user, "artifact", str(artifact["id"]), owner)


def get_for_decider(request_id: str, user: Any) -> dict:
    from src.repositories import users_repo

    _gate()
    repo = _repo()
    if not quick_share_enabled() or not _is_person_account(user) or _view_as_active(user):
        raise NotFound("request not found")
    row = repo.get(request_id)
    if row is None:
        raise NotFound("request not found")
    artifact = _artifacts().get(row["artifact_id"])
    if artifact is None or not _may_decide(artifact, user) or not _may_grant(artifact, user):
        raise NotFound("request not found")
    requester = users_repo().get_by_id(row["requester_user_id"]) or {}
    return {
        **row,
        "artifact_title": artifact.get("title"),
        "requester_name": requester.get("name"),
        "requester_email": requester.get("email"),
    }


def data_outcomes(rows: list[dict], user: Any) -> dict[str, dict]:
    from src.artifacts.share_plan import prospective_reader_outcomes

    asking: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("status") == "pending":
            asking.setdefault(str(row["artifact_id"]), []).append(row)
    out: dict[str, dict] = {}
    for artifact_id, requests in asking.items():
        artifact = _artifacts().get(artifact_id)
        if artifact is None or not _may_grant(artifact, user):
            continue
        outcomes = prospective_reader_outcomes(artifact, [str(r["requester_user_id"]) for r in requests])
        out.update({r["id"]: outcomes[str(r["requester_user_id"])] for r in requests})
    return out


def approve(request_id: str, decider: Any, level: str = REQUEST_LEVEL) -> dict:
    from app.api.sharing import add_artifact_user_grant
    from src.repositories import users_repo

    row, artifact = _load_for_decision(request_id, decider)
    resolved = _reconcile(row, artifact, decider)
    if resolved is not None:
        return resolved
    repo = _repo()
    requester = users_repo().get_by_id(row["requester_user_id"]) or {}

    def _still_needed(current: dict) -> bool:
        return not _has_access(current, requester)

    def _mark_resolved(conn) -> None:
        if not repo.transition(conn, request_id, to="resolved", decided_by=str(decider["id"])):
            raise RequestClosed("this request was already answered")

    def _mark_approved(conn) -> None:
        if not repo.transition(conn, request_id, to="approved", decided_by=str(decider["id"]), granted_level=level):
            raise RequestClosed("this request was already answered")

    try:
        diff = add_artifact_user_grant(
            artifact["id"],
            row["requester_user_id"],
            level,
            actor=decider,
            in_transaction=_mark_approved,
            should_grant=_still_needed,
            on_skip=_mark_resolved,
            reopen_ended=True,
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            raise NotFound("request not found") from exc
        if exc.detail == "artifact_trashed":
            _close(request_id, "cancelled", decider)
            raise RequestClosed("this request is no longer open") from exc
        raise _as_artifact_error(exc) from exc
    resolve_owner_notice(request_id, decider)
    updated = repo.get(request_id)
    try:
        from src.artifacts.share_notify import notify_new_grantees

        notify_new_grantees(_artifacts().get(artifact["id"]) or artifact, diff, sharer=decider)
    except Exception:
        logger.warning("access-request: grantee notification failed for %s", request_id, exc_info=True)
    return updated


def decline(request_id: str, decider: Any, *, notify: bool = True) -> dict:
    row, artifact = _load_for_decision(request_id, decider)
    resolved = _reconcile(row, artifact, decider)
    if resolved is not None:
        return resolved
    declined = _close(request_id, "declined", decider)
    if notify:
        _notify_requester_declined(declined)
    return declined


def request_page_state(share_id: str, user: Any) -> tuple[RequestState, dict | None, dict]:
    artifact = resolve_link(share_id)
    if artifact is None or not _is_person_account(user) or _view_as_active(user):
        raise NotFound("artifact not found")
    state, request = page_state(artifact, user)
    return state, request, artifact


def page_context(artifact: dict) -> dict:
    from src.artifacts import original_dates
    from src.repositories import users_repo

    owner_id = artifact.get("owner_user_id")
    owner = users_repo().get_by_id(str(owner_id)) if owner_id else None
    name = ((owner or {}).get("name") or "").strip()
    return {
        "owner_name": name if name and "@" not in name else None,
        "recipient": "owner" if owner is not None and _is_person_account(owner) else "admins",
        "updated_at": original_dates.effective_updated(artifact),
    }
