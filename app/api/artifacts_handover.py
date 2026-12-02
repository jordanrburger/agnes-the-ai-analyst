from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.artifacts_admin import handover_details_visible, hide_private_error, transfer_ownership_locked
from app.artifacts.access import effective_levels, human_id
from app.auth.access import require_admin, require_admin_not_agent_token
from src.artifacts.lifecycle import status_enabled, visible_status
from app.auth.super_admin import guard_ownership_transfer
from src.artifacts.handover_warnings import Lookups, safe_handover_warnings, warning_context
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend
from src.workflows.handover import audit as audit_workflow_handover

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/artifacts", tags=["artifacts"])

DRAIN_BATCH = 100
_DEFAULT_BUDGET_S = 20.0
_MAX_BUDGET_S = 60.0
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _repo() -> Any:
    from src.repositories import artifacts_repo

    return artifacts_repo()


class WarningOut(BaseModel):
    code: str
    message: str


class OwnerOut(BaseModel):
    id: str
    email: str | None = None
    name: str | None = None
    active: bool | None = None
    deactivated_at: datetime | None = None


class DeactivatedOwnerOut(BaseModel):
    owner: OwnerOut
    artifact_count: int
    can_reassign: bool


class DeactivatedOwnersResponse(BaseModel):
    data: list[DeactivatedOwnerOut]
    has_more: bool
    next_cursor: str | None = None
    total_owners: int
    total_artifacts: int


class OwnedArtifactOut(BaseModel):
    id: str
    title: str | None = None
    title_hidden: bool = False
    details_hidden: bool = False
    status: str | None = None
    data_mode: str | None = None
    warnings: list[WarningOut] | None = None


class OwnedByResponse(BaseModel):
    data: list[OwnedArtifactOut]
    has_more: bool
    next_cursor: str | None = None
    owner: OwnerOut
    artifact_count: int
    can_reassign: bool
    warning_counts: dict[str, int]
    hidden_count: int


class ReassignBody(BaseModel):
    from_user_id: str = Field(min_length=1)
    new_owner_user_id: str = Field(min_length=1)
    artifact_ids: list[str] | None = Field(default=None, min_length=1, max_length=DRAIN_BATCH)
    after: str | None = None


class ReassignResultOut(BaseModel):
    artifact_id: str
    title: str | None = None
    title_hidden: bool = False
    details_hidden: bool = False
    outcome: str
    error: dict[str, Any] | None = None
    warnings: list[WarningOut] | None = None
    workflow_handover: dict[str, Any] | None = None


class ReassignResponse(BaseModel):
    results: list[ReassignResultOut]
    moved: int
    already_owned: int
    skipped: int
    failed: int
    remaining_owned: int
    next_after: str | None = None


class _Outcome(Exception):
    def __init__(self, outcome: str, error: dict[str, Any] | None = None):
        super().__init__(outcome)
        self.outcome = outcome
        self.error = error


def _error_dict(exc: HTTPException) -> dict[str, Any]:
    detail = exc.detail
    if isinstance(detail, dict):
        return dict(detail)
    return {"error": f"http_{exc.status_code}", "message": str(detail)}


def _is_active(user: dict | None) -> bool:
    return bool(user and user.get("active", True))


def _may_reassign_from(actor: Any, owner_id: str) -> bool:
    try:
        guard_ownership_transfer(actor, owner_id)
    except HTTPException:
        return False
    return True


def _owner_out(user: dict) -> OwnerOut:
    return OwnerOut(
        id=str(user["id"]),
        email=user.get("email"),
        name=user.get("name"),
        active=_is_active(user),
        deactivated_at=user.get("deactivated_at"),
    )


def _budget_s() -> float:
    from app.instance_config import get_value

    try:
        value = float(get_value("artifacts", "handover", "request_budget_s", default=_DEFAULT_BUDGET_S))
    except (TypeError, ValueError):
        return _DEFAULT_BUDGET_S
    return min(value, _MAX_BUDGET_S) if value > 0 else _DEFAULT_BUDGET_S


def _title_view(
    repo: Any, actor: Any, artifact_ids: list[str], *, leavers: bool = True
) -> dict[str, tuple[str | None, bool]]:
    from app.auth.super_admin import is_protected_account, owner_is_deactivated

    pubs = repo.get_many(artifact_ids)
    levels = effective_levels(actor, pubs, repo=repo)
    leaver: dict[str, bool] = {}

    def of_a_leaver(owner: str) -> bool:
        if owner not in leaver:
            leaver[owner] = owner_is_deactivated(owner) and not is_protected_account(owner)
        return leaver[owner]

    return {
        aid: (
            (pub.get("title"), False)
            if levels.get(aid) is not None or (leavers and of_a_leaver(str(pub.get("owner_user_id") or "")))
            else (None, True)
        )
        for aid, pub in pubs.items()
    }


def _encode_owner_cursor(row: dict[str, Any]) -> str:
    when = row.get("deactivated_at") or _EPOCH
    return f"{when.isoformat()}|{row['id']}"


def _decode_owner_cursor(raw: str | None) -> tuple[datetime | None, str] | None:
    if not raw:
        return None
    stamp, sep, owner_id = raw.partition("|")
    if not sep or not owner_id:
        raise HTTPException(status_code=422, detail={"error": "invalid_cursor", "message": "invalid after cursor"})
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        raise HTTPException(
            status_code=422, detail={"error": "invalid_cursor", "message": "invalid after cursor"}
        ) from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when, owner_id


@router.get("/deactivated-owners", response_model=DeactivatedOwnersResponse)
def deactivated_owners(
    limit: int = Query(100, ge=1, le=500),
    cursor: str | None = Query(None),
    user: Any = Depends(require_admin),
    repo: Any = Depends(_repo),
) -> DeactivatedOwnersResponse:
    """Deactivated people who still own at least one artifact, newest
    deactivation first, with how many. Trashed and importing artifacts are not
    counted. ``can_reassign`` is false for an owner only a super admin may move.
    Page with ``next_cursor``."""
    rows = repo.inactive_owner_summary(after=_decode_owner_cursor(cursor), limit=limit + 1)
    page = rows[:limit]
    totals = repo.inactive_owner_totals()
    return DeactivatedOwnersResponse(
        data=[
            DeactivatedOwnerOut(
                owner=OwnerOut(
                    id=str(r["id"]),
                    email=r.get("email"),
                    name=r.get("name"),
                    active=False,
                    deactivated_at=r.get("deactivated_at"),
                ),
                artifact_count=int(r["artifact_count"]),
                can_reassign=_may_reassign_from(user, str(r["id"])),
            )
            for r in page
        ],
        has_more=len(rows) > limit,
        next_cursor=_encode_owner_cursor(page[-1]) if len(rows) > limit and page else None,
        total_owners=totals["owners"],
        total_artifacts=totals["artifacts"],
    )


def _warning_counts(repo: Any, actor: Any, owner_id: str, lookups: Lookups) -> tuple[dict[str, int], int]:
    counts: dict[str, int] = {}
    hidden = 0
    cursor: str | None = None
    while True:
        rows = repo.owned_artifact_rows(owner_id, after=cursor, limit=1000)
        views = _title_view(repo, actor, [r["id"] for r in rows])
        for row in rows:
            if views.get(row["id"], (None, True))[1]:
                hidden += 1
                continue
            for warning in safe_handover_warnings(row, lookups):
                counts[warning["code"]] = counts.get(warning["code"], 0) + 1
        if len(rows) < 1000:
            return counts, hidden
        cursor = rows[-1]["id"]


@router.get("/owned-by/{user_id}", response_model=OwnedByResponse)
def owned_by(
    user_id: str,
    limit: int = Query(200, ge=1, le=500),
    cursor: str | None = Query(None),
    user: Any = Depends(require_admin),
    repo: Any = Depends(_repo),
) -> OwnedByResponse:
    """The artifacts one person owns (any account, active or not), ordered by
    id, with the warnings a handover to someone else would raise.
    ``warning_counts`` covers every readable artifact the person owns, not just
    this page. An artifact the caller cannot read is listed by id only
    (``details_hidden``) and counted in ``hidden_count``. Page with
    ``next_cursor``."""
    from src.repositories import users_repo

    owner = users_repo().get_by_id(user_id)
    if owner is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such user"})
    rows = repo.owned_artifact_rows(user_id, after=cursor, limit=limit + 1)
    page = rows[:limit]
    lookups = Lookups()
    titles = _title_view(repo, user, [r["id"] for r in page])
    status_on = status_enabled()
    artifacts = []
    for row in page:
        title, hidden = titles.get(row["id"], (None, True))
        if hidden:
            artifacts.append(OwnedArtifactOut(id=row["id"], title_hidden=True, details_hidden=True))
            continue
        artifacts.append(
            OwnedArtifactOut(
                id=row["id"],
                title=title,
                status=visible_status(row["status"], enabled=status_on) or "",
                data_mode=row.get("data_mode") or "none",
                warnings=safe_handover_warnings(row, lookups),
            )
        )
    counts, hidden_count = _warning_counts(repo, user, user_id, lookups)
    return OwnedByResponse(
        data=artifacts,
        has_more=len(rows) > limit,
        next_cursor=page[-1]["id"] if len(rows) > limit and page else None,
        owner=_owner_out(owner),
        artifact_count=repo.count_owned_live(user_id),
        can_reassign=_may_reassign_from(user, user_id),
        warning_counts=counts,
        hidden_count=hidden_count,
    )


def _transfer_one(
    repo: Any, actor: Any, artifact_id: str, from_user_id: str, new_owner: str
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    from app.auth.access import is_user_admin
    from src.repositories import users_repo

    seen: dict[str, Any] = {}

    def precheck() -> None:
        if not _is_active(users_repo().get_by_id(new_owner)):
            raise _Outcome(
                "new_owner_inactive",
                {"error": "new_owner_inactive", "message": "the new owner is no longer an active account"},
            )
        if not is_user_admin(human_id(actor)):
            raise HTTPException(status_code=403, detail={"error": "forbidden", "message": "admin access required"})

    def check(pub: dict) -> None:
        seen["pub"] = pub
        seen["unreadable"] = not handover_details_visible(actor, pub)
        try:
            seen["context"] = warning_context(repo, artifact_id)
        except Exception:
            log.exception("artifact handover: could not read warning context for %s", artifact_id)
        if pub.get("status") == "trashed":
            raise _Outcome("trashed", {"error": "trashed", "message": "the artifact is in the trash"})
        owner = str(pub.get("owner_user_id") or "")
        if owner == new_owner:
            raise _Outcome("already_owned")
        if owner != from_user_id:
            raise _Outcome(
                "owner_changed",
                {"error": "owner_changed", "message": "the artifact is no longer owned by the source person"},
            )
        guard_ownership_transfer(actor, owner)

    try:
        handover = transfer_ownership_locked(repo, artifact_id, new_owner, precheck=precheck, check=check)
    except _Outcome as exc:
        return exc.outcome, exc.error, None, seen
    except RequiresPostgresBackend:
        raise
    except HTTPException as exc:
        error = _error_dict(exc)
        if error.get("error") == "artifact_trashed":
            outcome = "trashed"
        else:
            outcome = "forbidden" if exc.status_code == 403 else "failed"
        return outcome, error, None, seen
    except Exception:
        log.exception("artifact handover: unexpected failure moving %s", artifact_id)
        return "failed", {"error": "internal", "message": "unexpected error; the artifact was not moved"}, None, seen
    return "moved", None, handover or None, seen


def _select_drain(repo: Any, from_user_id: str, after: str | None) -> tuple[list[str], bool]:
    rows = repo.owned_artifact_rows(from_user_id, after=after, limit=DRAIN_BATCH + 1)
    return [r["id"] for r in rows[:DRAIN_BATCH]], len(rows) > DRAIN_BATCH


@router.post("/reassign", response_model=ReassignResponse)
def reassign(
    body: ReassignBody, user: Any = Depends(require_admin_not_agent_token), repo: Any = Depends(_repo)
) -> ReassignResponse:
    """Move artifacts from one person to another owner, one artifact at a time.

    Give ``artifact_ids`` (1 to 100) to move exactly those, or leave it out to
    drain: the next up to 100 artifacts the source still owns, after the
    ``after`` cursor, in id order; continue with ``next_after`` until it is
    null. Answers ``200`` with a per-artifact outcome even when some failed.
    A retry of explicit ids reports the moved ones as ``already_owned`` without
    writing again; a retried drain selects only what the source still owns.
    The request stops starting new artifacts once its time budget is used.
    """
    from src.repositories import users_repo

    users = users_repo()
    if body.artifact_ids is not None and body.after is not None:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_request", "message": "after applies to a drain, not to artifact_ids"},
        )
    if users.get_by_id(body.from_user_id) is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such source user"})
    new_owner = body.new_owner_user_id
    target = users.get_by_id(new_owner)
    if target is None:
        raise HTTPException(status_code=422, detail={"error": "new_owner_not_found", "message": "no such new owner"})
    if not _is_active(target):
        raise HTTPException(
            status_code=422, detail={"error": "new_owner_inactive", "message": "the new owner is not active"}
        )
    if new_owner == body.from_user_id:
        raise HTTPException(
            status_code=422,
            detail={"error": "same_owner", "message": "the new owner is the person the artifacts come from"},
        )

    drain = body.artifact_ids is None
    more_after_batch = False
    if drain:
        ids, more_after_batch = _select_drain(repo, body.from_user_id, body.after)
    else:
        ids = list(dict.fromkeys(body.artifact_ids or []))

    titles = _title_view(repo, user, ids, leavers=False)
    deadline = time.monotonic() + _budget_s()
    lookups = Lookups()
    results: list[ReassignResultOut] = []
    counts = {"moved": 0, "already_owned": 0, "skipped": 0, "failed": 0}
    last_attempted: str | None = None
    stopped_early = False
    inactive_stop = False

    def add(
        artifact_id: str,
        outcome: str,
        error: dict[str, Any] | None = None,
        locked_hidden: bool | None = None,
        locked_title: str | None = None,
        **extra: Any,
    ) -> None:
        title, hidden = titles.get(artifact_id, (None, True))
        if locked_hidden is not None:
            hidden = locked_hidden
            title = None if hidden else (locked_title if locked_title is not None else title)
        if hidden:
            extra = {"warnings": None, "workflow_handover": None}
            error = hide_private_error(error)
        results.append(
            ReassignResultOut(
                artifact_id=artifact_id,
                title=title,
                title_hidden=hidden,
                details_hidden=hidden,
                outcome=outcome,
                error=error,
                **extra,
            )
        )

    for index, artifact_id in enumerate(ids):
        if inactive_stop:
            add(
                artifact_id,
                "new_owner_inactive",
                {"error": "new_owner_inactive", "message": "the new owner is no longer an active account"},
            )
            counts["failed"] += 1
            continue
        if last_attempted is not None and time.monotonic() >= deadline:
            stopped_early = True
            if not drain:
                for rest in ids[index:]:
                    add(rest, "not_attempted")
                    counts["skipped"] += 1
            break
        last_attempted = artifact_id
        outcome, error, handover, seen = _transfer_one(repo, user, artifact_id, body.from_user_id, new_owner)
        warnings = safe_handover_warnings(seen.get("context"), lookups) if "pub" in seen else None
        if outcome == "moved":
            counts["moved"] += 1
            add(
                artifact_id,
                "moved",
                None,
                seen.get("unreadable"),
                (seen.get("pub") or {}).get("title"),
                warnings=warnings,
                workflow_handover=handover,
            )
            log_safe(
                user_id=human_id(user),
                action="artifact.ownership.transfer",
                resource=artifact_id,
                params={
                    "new_owner_user_id": new_owner,
                    "from_user_id": body.from_user_id,
                    "bulk": True,
                    "actor_is_admin": True,
                },
            )
            audit_workflow_handover(
                actor_user_id=human_id(user),
                artifact_id=artifact_id,
                new_owner_user_id=new_owner,
                outcome=handover or {},
                by="admin_bulk",
            )
            continue
        unmoved = [w for w in warnings if w.get("code") != "workflow"] if warnings is not None else None
        add(artifact_id, outcome, error, seen.get("unreadable"), (seen.get("pub") or {}).get("title"), warnings=unmoved)
        if outcome == "already_owned":
            counts["already_owned"] += 1
        elif outcome in ("owner_changed", "trashed"):
            counts["skipped"] += 1
        else:
            counts["failed"] += 1
        if outcome == "new_owner_inactive":
            inactive_stop = True

    remaining = repo.count_owned_live(body.from_user_id)
    next_after: str | None = None
    if drain and not inactive_stop and last_attempted is not None and (more_after_batch or stopped_early):
        next_after = last_attempted
    elif drain and stopped_early and last_attempted is None:
        next_after = body.after
    log_safe(
        user_id=human_id(user),
        action="artifact.ownership.bulk_reassign",
        resource=body.from_user_id,
        params={
            "from_user_id": body.from_user_id,
            "new_owner_user_id": new_owner,
            "moved": counts["moved"],
            "already_owned": counts["already_owned"],
            "skipped": counts["skipped"],
            "failed": counts["failed"],
            "mode": "drain" if drain else "explicit",
        },
    )
    return ReassignResponse(results=results, remaining_owned=remaining, next_after=next_after, **counts)
