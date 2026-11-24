from __future__ import annotations

import base64
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import require_session_token
from app.auth.human_witnessed import deny_non_human
from src.artifacts.audience import READER_SESSION_KEY
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe

MAX_PEOPLE = 50
SCAN_LIMIT = 500


def require_data_approvals_enabled() -> None:
    from src.artifacts.audience import data_approvals_enabled

    if not data_approvals_enabled():
        raise HTTPException(
            status_code=404,
            detail={"error": "feature_disabled", "message": "data approvals are switched off on this instance"},
        )


router = APIRouter(
    prefix="/api/admin/artifact-data-approvals",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(require_data_approvals_enabled)],
)


def require_data_approver(request: Request, user: Any = Depends(require_admin)) -> dict:
    require_data_approvals_enabled()
    require_session_token(request, user)
    deny_non_human(user, request, what="An artifact data approval")
    if user.get(READER_SESSION_KEY) is not None:
        raise HTTPException(status_code=403, detail={"code": "not_available_to_agent_session"})
    return user


class DataApprovalTable(BaseModel):
    id: str
    name: str


class DataApprovalPerson(BaseModel):
    user_id: str
    name: str | None = None
    email: str | None = None


class ArtifactDataApprovalOut(BaseModel):
    id: str
    artifact_id: str
    artifact_title: str | None = Field(default=None, description="Null when the caller may not read the artifact.")
    person: DataApprovalPerson
    account: DataApprovalPerson = Field(description="The service account whose data the person was allowed to see.")
    tables: list[DataApprovalTable] = Field(description="The tables and views the approval was given for.")
    state: Literal["valid", "not_valid"]
    reason: str | None = Field(
        default=None,
        description="Why it is not valid: revoked | ended | share_ended | access_removed | account_changed | "
        "account_unavailable | owner_changed | trashed | tables_changed | tables_unknown | person_inactive | "
        "artifact_blocked",
    )
    can_revoke: bool
    decided_by: str | None = None
    decided_at: datetime | None = None
    ends_at: datetime | None = None
    closed_at: datetime | None = None
    note: str | None = None


class ArtifactDataApprovalList(BaseModel):
    data: list[ArtifactDataApprovalOut]
    has_more: bool
    next_cursor: str | None = None


class ArtifactDataApprovalCreate(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=64)
    user_ids: list[str] = Field(min_length=1, max_length=MAX_PEOPLE)
    expected_tables: str = Field(
        max_length=64, description="The data_tables.fingerprint of the sharing check the decision was made from."
    )
    ends_at: str | None = Field(
        default=None, max_length=64, description="ISO 8601 instant with an offset; null lasts as long as the share."
    )
    note: str | None = Field(default=None, max_length=500)


class ArtifactDataApprovalGranted(BaseModel):
    id: str
    user_id: str
    ends_at: datetime | None = None
    created: bool = Field(description="False when the same approval already held, so nothing changed.")


class ArtifactDataApprovalCreateResponse(BaseModel):
    approvals: list[ArtifactDataApprovalGranted]


class ArtifactDataApprovalRevoke(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class ArtifactDataApprovalRevoked(BaseModel):
    id: str
    changed: bool = Field(description="False when it had already been revoked.")


def http_error(exc: ArtifactError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


def parse_approval_end(value: str | None) -> datetime | None:
    from datetime import UTC

    from src.artifacts.access_ends import end_in_past, parse_access_end

    if value is None:
        return None
    moment = parse_access_end(value)
    if moment <= datetime.now(UTC):
        raise end_in_past()
    return moment


def _encode(row: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(f"{row['created_at'].isoformat()}|{row['id']}".encode()).decode()


def _decode(raw: str | None) -> tuple[datetime, str] | None:
    if not raw:
        return None
    try:
        stamp, _, approval_id = base64.urlsafe_b64decode(raw.encode()).decode().partition("|")
        return datetime.fromisoformat(stamp), approval_id
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_cursor", "message": "invalid cursor"}) from exc


def _covered(artifact: dict, groups: dict[str, list[str]]) -> bool:
    from src.artifacts.audience import audience_covers, live_reach
    from src.request_memo import memoized

    artifact_id = str(artifact["id"])
    return memoized(
        ("artifact_part_covers", artifact_id),
        lambda: audience_covers(artifact, **live_reach(artifact, groups.get(artifact_id, []), [])),
    )


def _why(artifact: dict | None, row: dict[str, Any], groups: dict[str, list[str]]) -> str | None:
    from src.artifacts.data_approvals import BLOCKED, holds

    if row["why"] is not None or artifact is None:
        return row["why"] or "trashed"
    reason = holds(artifact, row)
    if reason is not None:
        return reason
    return None if _covered(artifact, groups) else BLOCKED


def _share_groups(artifact_ids: list[str]) -> dict[str, list[str]]:
    from src.repositories import artifact_data_approvals_repo, resource_grants_repo

    out = artifact_data_approvals_repo().grant_groups(artifact_ids)
    wanted = set(artifact_ids)
    for grant in resource_grants_repo().list_all(resource_type="artifact"):
        if grant.get("resource_id") in wanted and grant.get("group_id"):
            out.setdefault(str(grant["resource_id"]), []).append(str(grant["group_id"]))
    return out


def _prepare(artifacts: dict[str, dict]) -> None:
    from src.artifacts.audience import prefetch_ended_targets
    from src.artifacts.data_approvals import tables_read
    from src.artifacts.live_data import MANIFEST_PREFETCH_WORKERS, live_data_service

    prefetch_ended_targets(artifacts)
    live = live_data_service()
    shared = [a for a in artifacts.values() if a.get("data_mode") == "shared"]
    for start in range(0, len(shared), MANIFEST_PREFETCH_WORKERS):
        batch = shared[start : start + MANIFEST_PREFETCH_WORKERS]
        with live.prefetch_manifests(batch):
            for artifact in batch:
                tables_read(artifact)


def _out(row: dict[str, Any], why: str | None, title: str | None, names: dict[str, str]) -> ArtifactDataApprovalOut:
    return ArtifactDataApprovalOut(
        id=row["id"],
        artifact_id=row["artifact_id"],
        artifact_title=title,
        person=DataApprovalPerson(user_id=row["user_id"], name=row["person_name"], email=row["person_email"]),
        account=DataApprovalPerson(
            user_id=row["identity_user_id"], name=row["account_name"], email=row["account_email"]
        ),
        tables=[DataApprovalTable(id=t, name=names.get(t, t)) for t in row["tables"]],
        state="valid" if why is None else "not_valid",
        reason=why,
        can_revoke=row["status"] == "approved",
        decided_by=row["decided_by_name"] or row["decided_by_email"],
        decided_at=row["decided_at"],
        ends_at=row["ends_at"],
        closed_at=row["closed_at"],
        note=row["reason"],
    )


def _matches(row: dict[str, Any], q: str, titles: dict[str, tuple[str | None, bool]]) -> bool:
    title = (titles.get(row["artifact_id"]) or (None, True))[0]
    seen = " ".join(str(v).lower() for v in (row["person_name"], row["person_email"], title) if v)
    return all(word in seen for word in q.lower().split())


@router.get("", response_model=ArtifactDataApprovalList)
def list_artifact_data_approvals(
    artifact_id: str | None = Query(None, max_length=64),
    user_id: str | None = Query(None, max_length=64),
    q: str | None = Query(
        None, max_length=200, description="Part of the person's name or email, or of the artifact's title."
    ),
    state: Literal["valid", "not_valid"] | None = Query(None),
    limit: int = Query(50, ge=1, le=50),
    cursor: str | None = Query(None, max_length=400),
    user: dict = Depends(require_admin),
) -> ArtifactDataApprovalList:
    """Who an admin allowed the live data of which artifact, newest first, with whether each approval still
    holds and why not. A page can be shorter than ``limit`` while ``has_more`` is true."""
    from app.api.artifacts_handover import _title_view
    from src.artifacts.data_approvals import table_labels
    from src.repositories import artifact_data_approvals_repo, artifacts_repo
    from src.request_memo import ensure_request_memo

    repo = artifact_data_approvals_repo()
    before = _decode(cursor)
    found: list[tuple[dict[str, Any], str | None]] = []
    titles: dict[str, tuple[str | None, bool]] = {}
    scanned = 0
    more = True
    with ensure_request_memo():
        while more and len(found) <= limit and scanned < SCAN_LIMIT:
            rows = repo.page(artifact_id=artifact_id, user_id=user_id, q=q, before=before, limit=limit + 1)
            more = len(rows) > limit
            artifact_ids = sorted({str(r["artifact_id"]) for r in rows})
            artifacts = artifacts_repo().get_many(artifact_ids)
            groups = _share_groups(artifact_ids)
            judged = {str(r["artifact_id"]) for r in rows if r["why"] is None}
            _prepare({aid: a for aid, a in artifacts.items() if aid in judged})
            titles.update(_title_view(artifacts_repo(), user, artifact_ids))
            for row in rows:
                before = (row["created_at"], row["id"])
                if q and not _matches(row, q, titles):
                    continue
                why = _why(artifacts.get(row["artifact_id"]), row, groups)
                if state is None or (why is None) == (state == "valid"):
                    found.append((row, why))
            scanned += len(rows)
    page = found[:limit]
    has_more = len(found) > limit or more
    last = page[-1][0] if len(found) > limit else ({"created_at": before[0], "id": before[1]} if before else None)
    names = {t["id"]: t["name"] for t in table_labels(sorted({t for r, _ in page for t in r["tables"]}))}
    return ArtifactDataApprovalList(
        data=[_out(row, why, (titles.get(row["artifact_id"]) or (None, True))[0], names) for row, why in page],
        has_more=has_more,
        next_cursor=_encode(last) if has_more and last is not None else None,
    )


@router.post(
    "",
    response_model=ArtifactDataApprovalCreateResponse,
    responses={201: {"model": ArtifactDataApprovalCreateResponse, "description": "At least one approval was made."}},
)
def create_artifact_data_approvals(
    body: ArtifactDataApprovalCreate,
    background: BackgroundTasks,
    response: Response,
    user: dict = Depends(require_data_approver),
) -> ArtifactDataApprovalCreateResponse:
    """Allow people the artifact is already shared with to see its service-account live data in their browser.

    Admins only, from a browser session. ``409 data_tables_changed`` when what the artifact reads moved since
    the list of tables was shown; ``422 approval_without_access`` for a person without a direct share. Repeating
    the same decision changes nothing (``200``).
    """
    from app.api.sharing import _admin_shares_for_others
    from src.artifacts import data_approvals
    from src.repositories import artifact_data_approvals_repo, artifacts_repo

    artifact_data_approvals_repo()
    if len(set(body.user_ids)) != len(body.user_ids):
        raise HTTPException(
            status_code=422, detail={"error": "duplicate_person", "message": "a person is named more than once"}
        )
    repo = artifacts_repo()
    try:
        ends_at = parse_approval_end(body.ends_at)
        with repo.reach_lock(body.artifact_id):
            artifact = repo.get(body.artifact_id)
            owner_id = (artifact or {}).get("owner_user_id")
            if artifact is None or not (
                str(owner_id) == str(user["id"])
                or _admin_shares_for_others(user, "artifact", body.artifact_id, owner_id)
            ):
                raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
            if artifact.get("status") == "trashed":
                raise HTTPException(status_code=409, detail={"error": "artifact_trashed"})
            found = data_approvals.expected_tables(artifact, body.expected_tables)
            data_approvals.require_needed(artifact, body.user_ids)
            with repo.engine.begin() as conn:
                data_approvals.lock_people(conn, [*body.user_ids, str(artifact["data_identity_user_id"])])
                granted = data_approvals.grant_in(
                    conn,
                    artifact,
                    {uid: ends_at for uid in body.user_ids},
                    found,
                    decided_by=str(user["id"]),
                    reason=body.note,
                )
    except ArtifactError as exc:
        raise http_error(exc) from exc
    created = [g["user_id"] for g in granted if g["created"]]
    if created:
        response.status_code = 201
        background.add_task(data_approvals.notify_granted, artifact, created, user)
    else:
        _log_repeat(user, artifact["id"], [g["id"] for g in granted])
    return ArtifactDataApprovalCreateResponse(approvals=[ArtifactDataApprovalGranted(**g) for g in granted])


def _log_repeat(user: dict, artifact_id: str, approval_ids: list[str]) -> None:
    log_safe(
        user_id=user.get("id"),
        action="artifact.data_approval.repeat",
        resource=f"artifact:{artifact_id}",
        params={"approval_ids": approval_ids},
    )


@router.post("/{approval_id}/revoke", response_model=ArtifactDataApprovalRevoked)
def revoke_artifact_data_approval(
    approval_id: str,
    body: ArtifactDataApprovalRevoke,
    background: BackgroundTasks,
    user: dict = Depends(require_data_approver),
) -> ArtifactDataApprovalRevoked:
    """Take one approval away. The person keeps the document and stops seeing the numbers on the next call.
    ``409 approval_not_active`` for one that has already lapsed."""
    import sqlalchemy as sa

    from src.artifacts import data_approvals
    from src.repositories import artifact_data_approvals_repo

    repo = artifact_data_approvals_repo()
    row = repo.get(approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such approval"})
    with repo.engine.begin() as conn:
        conn.execute(sa.text("SELECT id FROM artifacts WHERE id = :a FOR NO KEY UPDATE"), {"a": row["artifact_id"]})
        changed = repo.revoke_in(conn, approval_id, by=str(user["id"]), reason=body.reason)
        current = repo.get(approval_id, conn=conn)
    if not changed:
        if current is None or current["status"] != "revoked":
            raise HTTPException(
                status_code=409,
                detail={"error": "approval_not_active", "message": "this approval is no longer active"},
            )
        _log_repeat(user, row["artifact_id"], [approval_id])
    else:
        background.add_task(data_approvals.notify_revoked, row, user)
    return ArtifactDataApprovalRevoked(id=approval_id, changed=changed)
