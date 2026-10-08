from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.auth.access import require_admin
from app.worker.kinds_client_session_projection import enqueue_projections
from src.audit_helpers import log_safe
from src.repositories import client_sessions_repo, users_repo
from src.service_accounts import HUMAN_KIND

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry-ingest"])


class AssignIdentityRequest(BaseModel):
    user: str


class SessionCounts(BaseModel):
    total: int
    last_24h: int


class IdentityCounts(BaseModel):
    total: int
    unassigned: int


class IngestStatusResponse(BaseModel):
    last_received_at: datetime | None
    sessions: SessionCounts
    batches_last_24h: int
    unassigned_sessions: int
    claimed_sessions: int
    identities: IdentityCounts
    duplicate_summaries: int


class ClientIdentityRow(BaseModel):
    id: str
    kind: str
    value: str
    user_id: str | None
    user_email: str | None
    assigned_by: str | None
    assigned_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    sessions: int


class ClientIdentityList(BaseModel):
    identities: list[ClientIdentityRow]


class AssignedIdentityResponse(ClientIdentityRow):
    reowned_sessions: int


@router.get("/ingest", response_model=IngestStatusResponse)
def ingest_status(admin: dict = Depends(require_admin)) -> dict:
    """Session telemetry ingest: last batch, session and batch counts, unassigned and claimed sessions, identities."""
    status = client_sessions_repo().ingest_status()
    log_safe(user_id=admin["id"], action="telemetry.ingest_status.read", resource="telemetry:ingest", params={})
    return status


@router.get("/identities", response_model=ClientIdentityList)
def list_identities(
    unassigned: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    admin: dict = Depends(require_admin),
) -> dict:
    """Client identities seen through shared tokens, with the account each is assigned to."""
    rows = client_sessions_repo().list_identities(unassigned_only=unassigned, limit=limit)
    emails = users_repo().get_by_ids([r["user_id"] for r in rows if r["user_id"]])
    for r in rows:
        r["user_email"] = emails.get(r["user_id"]) if r["user_id"] else None
    log_safe(
        user_id=admin["id"],
        action="telemetry.identities.read",
        resource="telemetry:identities",
        params={"unassigned": unassigned},
    )
    return {"identities": rows}


def _assignable_user(ref: str) -> dict:
    users = users_repo()
    user = users.get_by_id(ref) or users.get_by_email_ci(ref)
    if not user:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    if not user.get("active") or (user.get("kind") or HUMAN_KIND) != HUMAN_KIND:
        raise HTTPException(status_code=422, detail={"code": "user_not_assignable"})
    return user


@router.put("/identities/{identity_id}", response_model=AssignedIdentityResponse)
def assign_identity(identity_id: str, payload: AssignIdentityRequest, admin: dict = Depends(require_admin)) -> dict:
    """Assign a client identity to an account; its unassigned and admin-assigned sessions move to that account."""
    repo = client_sessions_repo()
    user = _assignable_user(payload.user)
    user_id = user["id"]
    moved = repo.assign_identity_sessions(identity_id, user_id, admin["id"])
    if moved is None:
        raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
    enqueue_projections(moved)
    reowned = len(moved)
    log_safe(
        user_id=admin["id"],
        action="telemetry.identity.assign",
        resource=f"telemetry_identity:{identity_id}",
        params={"user_id": user_id, "reowned_sessions": reowned},
    )
    row = repo.get_identity(identity_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
    return {**row, "user_email": user["email"], "reowned_sessions": reowned}


@router.delete("/identities/{identity_id}", status_code=204)
def unassign_identity(identity_id: str, admin: dict = Depends(require_admin)) -> Response:
    """Remove a client identity's assignment; its admin-assigned sessions become unassigned."""
    moved = client_sessions_repo().unassign_identity_sessions(identity_id)
    if moved is None:
        raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
    enqueue_projections(moved)
    log_safe(
        user_id=admin["id"],
        action="telemetry.identity.unassign",
        resource=f"telemetry_identity:{identity_id}",
        params={},
    )
    return Response(status_code=204)
