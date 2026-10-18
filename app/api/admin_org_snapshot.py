from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StringConstraints

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, org_snapshot_repo, use_pg, users_repo
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/admin/org-snapshot", tags=["admin-org-snapshot"])

RESOURCE = "org_snapshot"

_MAX_ROWS = 100_000


def _org_snapshot_pg_gate() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("org snapshot")


class OrgSnapshotRowIn(BaseModel):
    """One person in the snapshot, matched to an Agnes user by email (case-insensitive)."""

    email: str = Field(min_length=1, max_length=320)
    manager_email: str | None = Field(default=None, max_length=320)
    manager_name: str | None = Field(default=None, max_length=200)
    tribe: str | None = Field(default=None, max_length=200)
    team: str | None = Field(default=None, max_length=200)
    leader: str | None = Field(default=None, max_length=200, description="The STeam leader the person rolls up to.")
    title: str | None = Field(default=None, max_length=200)


class OrgSnapshotPush(BaseModel):
    """A full org snapshot from one source. It replaces every row an earlier push from the same source stored."""

    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] = Field(
        description="Free-text name of the directory, e.g. `brain`."
    )
    generated_at: datetime = Field(description="When the source produced the snapshot.")
    rows: list[OrgSnapshotRowIn] = Field(max_length=_MAX_ROWS)


class OrgSnapshotHeader(BaseModel):
    source: str
    generated_at: datetime
    imported_at: datetime
    imported_by: str | None
    row_count: int
    matched_count: int
    unmatched_count: int


class OrgSnapshotPushResult(OrgSnapshotHeader):
    unmatched_emails: list[str]


class OrgSnapshotStatus(BaseModel):
    snapshots: list[OrgSnapshotHeader]


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _users_by_email() -> dict[str, str]:
    users = sorted(
        users_repo().list_all(),
        key=lambda u: (u.get("created_at") is None, str(u.get("created_at") or ""), u["id"]),
    )
    by_email: dict[str, str] = {}
    for user in users:
        email = normalize_email(user.get("email"))
        if email:
            by_email.setdefault(email, user["id"])
    return by_email


@router.post("", response_model=OrgSnapshotPushResult)
def push_org_snapshot(
    body: OrgSnapshotPush,
    user: dict = Depends(require_admin),
    _pg: None = Depends(_org_snapshot_pg_gate),
) -> OrgSnapshotPushResult:
    """Replace the org snapshot of `source` with `rows`. Each row is matched to an Agnes user by email; rows that match nobody are counted and listed in `unmatched_emails`, never stored. When a person appears twice, the last row wins and both rows count as matched. A person holds one row across all sources: a push from another source takes them over, and the earlier source's counts stay as they were imported. While any snapshot is stored, even one that matched nobody, the Activity center leaderboard groups people by team, else tribe, else `<Source> org team empty`, instead of by group."""
    by_email = _users_by_email()
    members: dict[str, dict] = {}
    unmatched: list[str] = []
    for row in body.rows:
        email = normalize_email(row.email)
        user_id = by_email.get(email)
        if user_id is None:
            unmatched.append(email)
            continue
        members[user_id] = {
            "user_id": user_id,
            "manager_email": _clean(normalize_email(row.manager_email)),
            "manager_name": _clean(row.manager_name),
            "tribe": _clean(row.tribe),
            "team": _clean(row.team),
            "leader": _clean(row.leader),
            "title": _clean(row.title),
        }
    source = body.source
    header = org_snapshot_repo().replace(
        source=source,
        generated_at=body.generated_at,
        members=list(members.values()),
        row_count=len(body.rows),
        matched_count=len(body.rows) - len(unmatched),
        unmatched_count=len(unmatched),
        imported_by=user.get("id"),
    )
    log_safe(
        user_id=user.get("id"),
        action="org_snapshot.push",
        resource=RESOURCE,
        params={
            "source": source,
            "row_count": header["row_count"],
            "matched_count": header["matched_count"],
            "unmatched_count": header["unmatched_count"],
        },
    )
    return OrgSnapshotPushResult(**header, unmatched_emails=sorted(set(unmatched)))


@router.get("", response_model=OrgSnapshotStatus)
def get_org_snapshot(
    user: dict = Depends(require_admin),
    _pg: None = Depends(_org_snapshot_pg_gate),
) -> OrgSnapshotStatus:
    """The stored org snapshots, one per source: when each was generated and imported, and how many rows matched an Agnes user."""
    snapshots = [OrgSnapshotHeader(**row) for row in org_snapshot_repo().list_snapshots()]
    log_safe(user_id=user.get("id"), action="org_snapshot.read", resource=RESOURCE)
    return OrgSnapshotStatus(snapshots=snapshots)
