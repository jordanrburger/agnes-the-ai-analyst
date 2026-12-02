from __future__ import annotations

from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user
from app.auth.group_sources import group_labels
from app.auth.super_admin import require_transcript_access
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from app.instance_config import get_value
from app.worker.kinds_client_session_projection import enqueue_projections
from src.audit_helpers import log_safe
from src.db_pg import bounded_statements, capped_statements, exceeded_statement_bound
from src.repositories import (
    client_sessions_repo,
    otlp_inbox_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.service_accounts import HUMAN_KIND
from src.session_telemetry.inbox import store_first_enabled
from src.session_telemetry.ownership import hints_enabled, identity_claims, mask_hints
from src.session_telemetry.upload_only import telemetry_token_holders

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry-ingest"])


class AssignIdentityRequest(BaseModel):
    user: str


class SessionCounts(BaseModel):
    total: int
    last_24h: int


class IdentityCounts(BaseModel):
    total: int
    unassigned: int


class InboxStatus(BaseModel):
    pending_rows: int
    pending_bytes: int
    oldest_pending_at: datetime | None
    newest_pending_at: datetime | None
    oldest_pending_age_seconds: float | None
    failed: dict[str, int]


class IngestStatusResponse(BaseModel):
    last_received_at: datetime | None
    sessions: SessionCounts
    batches_last_24h: int
    unassigned_sessions: int
    claimed_sessions: int
    identities: IdentityCounts
    duplicate_summaries: int
    store_first: bool
    inbox: InboxStatus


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
    unassigned_sessions: int | None = None
    hint_user_email: str | None = None
    hint_agnes_user: str | None = None
    hint_seen_at: datetime | None = None


class ClientIdentityList(BaseModel):
    identities: list[ClientIdentityRow]
    total: int | None = None
    next_cursor: str | None = None


class AssignedIdentityResponse(ClientIdentityRow):
    reowned_sessions: int


class IdentityClaimBatch(BaseModel):
    received_at: datetime
    signal: str
    records: int
    agnes_users: list[str]
    user_emails: list[str]
    service_names: list[str]
    os_types: list[str]
    no_email: bool


class IdentityClaimsResponse(BaseModel):
    id: str
    kind: str
    value: str
    last_seen_at: datetime
    retention_days: int
    past_retention: bool
    batches: list[IdentityClaimBatch]


class RequiredGroupRow(BaseModel):
    name: str
    label: str | None = None
    found: bool
    members: int


class RequiredMemberRow(BaseModel):
    user_id: str
    email: str
    name: str | None
    groups: list[str]
    last_telemetry_at: datetime | None
    telemetry_token: bool
    stale: bool


class RequiredTelemetryResponse(BaseModel):
    stale_after_days: int
    groups: list[RequiredGroupRow]
    members: list[RequiredMemberRow]
    stale_members: int


class QuietMemberRow(BaseModel):
    user_id: str
    email: str
    name: str | None
    token_minted_at: datetime
    last_received_at: datetime | None
    last_upload_at: datetime | None


class QuietTelemetryResponse(BaseModel):
    quiet_after_hours: int
    token_holders: int
    members: list[QuietMemberRow]


def require_quiet_telemetry(user: dict = Depends(get_current_user)) -> None:
    from src.session_telemetry.quiet import enabled

    if not enabled():
        raise HTTPException(status_code=404, detail={"code": "quiet_telemetry_disabled"})


@router.get("/ingest", response_model=IngestStatusResponse)
def ingest_status(admin: dict = Depends(require_admin)) -> dict:
    """Session telemetry ingest: last batch, session and batch counts, unassigned and claimed sessions, identities, and the inbox of batches stored but not yet processed."""
    status = client_sessions_repo().ingest_status()
    status["store_first"] = store_first_enabled()
    status["inbox"] = otlp_inbox_repo().status()
    arrivals = [at for at in (status["last_received_at"], status["inbox"]["newest_pending_at"]) if at is not None]
    status["last_received_at"] = max(arrivals) if arrivals else None
    log_safe(user_id=admin["id"], action="telemetry.ingest_status.read", resource="telemetry:ingest", params={})
    return status


@router.get("/required", response_model=RequiredTelemetryResponse)
def required_telemetry(
    stale_after_days: int = Query(7, ge=1, le=365),
    admin: dict = Depends(require_admin),
) -> dict:
    """Members of the groups that must send session telemetry, with when each one's last session arrived; `stale` when none arrived within `stale_after_days`."""
    from src.session_telemetry.policy import required_group_names

    sessions = client_sessions_repo()
    groups_by_name = {group["name"].casefold(): group for group in user_groups_repo().list_all()}
    groups: list[dict] = []
    members: dict[str, dict] = {}
    for name in required_group_names():
        group = groups_by_name.get(name.casefold())
        if group is None:
            groups.append({"name": name, "found": False, "members": 0})
            continue
        rows = [
            row
            for row in user_group_members_repo().list_members_for_group(group["id"])
            if row.get("active", True) and (row.get("kind") or HUMAN_KIND) == HUMAN_KIND
        ]
        groups.append(
            {"name": group["name"], "label": group_labels.group_label(group), "found": True, "members": len(rows)}
        )
        for row in rows:
            member = members.setdefault(
                row["id"], {"user_id": row["id"], "email": row["email"], "name": row.get("name"), "groups": []}
            )
            member["groups"].append(group["name"])
    last_seen = sessions.last_telemetry_by_owner(list(members))
    holders = telemetry_token_holders(members)
    cutoff = datetime.now(UTC) - timedelta(days=stale_after_days)
    for user_id, member in members.items():
        last = last_seen.get(user_id)
        member["last_telemetry_at"] = last
        member["telemetry_token"] = user_id in holders
        member["stale"] = last is None or last < cutoff
    ordered = sorted(members.values(), key=lambda member: (not member["stale"], member["email"]))
    log_safe(
        user_id=admin["id"],
        action="telemetry.required.read",
        resource="telemetry:required",
        params={"stale_after_days": stale_after_days},
    )
    return {
        "stale_after_days": stale_after_days,
        "groups": groups,
        "members": ordered,
        "stale_members": sum(1 for member in ordered if member["stale"]),
    }


@router.get(
    "/quiet",
    response_model=QuietTelemetryResponse,
    dependencies=[Depends(require_admin), Depends(require_quiet_telemetry)],
)
def quiet_telemetry(admin: dict = Depends(require_admin)) -> dict:
    """People whose session telemetry went quiet: they hold a telemetry token minted more than `quiet_after_hours` ago (`session_telemetry.quiet_after_hours`, 24 by default), had a Claude Code or Codex session whose last event falls within that window uploaded (`last_upload_at`, by `agnes push` or the session-start `agnes update`; uploading a finished session again does not count) and no telemetry for any of their sessions arrived in it (`last_received_at`, `null` when none of their retained sessions carries telemetry). `token_holders` counts every active person with a telemetry token. Answers 404 while the quiet telemetry switch is off."""
    from src.session_telemetry.quiet import reception

    result = reception()
    members = [row for row in result.rows if row["quiet"]]
    log_safe(
        user_id=admin["id"],
        action="telemetry.quiet.read",
        resource="telemetry:quiet",
        params={"quiet": len(members), "token_holders": len(result.rows)},
    )
    return {"quiet_after_hours": result.quiet_after_hours, "token_holders": len(result.rows), "members": members}


def paging_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("telemetry_identity_paging"))


def _identity_cursor(listing: str, row: dict, busiest: bool) -> str:
    key = [str(row["unassigned_sessions"])] if busiest else []
    return encode_key_cursor([listing, *key, row["last_seen_at"].isoformat(), row["id"]])


def _identity_after(listing: str, cursor: str, busiest: bool) -> tuple:
    try:
        key = decode_key_cursor(cursor, parts=4 if busiest else 3)
        if key is None or key[0] != listing:
            raise ValueError("cursor from another listing")
        *count, seen, identity_id = key[1:]
        counts = [int(n) for n in count]
        if not identity_id or "\x00" in identity_id or any(not 0 <= n < 2**63 for n in counts):
            raise ValueError("malformed cursor")
        return (*counts, datetime.fromisoformat(seen), identity_id)
    except ValueError:
        raise_invalid_cursor()


@router.get("/identities", response_model=ClientIdentityList)
def list_identities(
    unassigned: bool = Query(False),
    with_unassigned_sessions: bool = Query(
        False,
        description="Only identities with one or more unassigned sessions, most first. Needs the "
        "telemetry_identity_paging switch.",
    ),
    limit: int = Query(100, ge=1, le=500),
    cursor: str | None = Query(
        None,
        description="`next_cursor` of the previous page, with the same filters. Needs the telemetry_identity_paging "
        "switch.",
    ),
    admin: dict = Depends(require_admin),
) -> dict:
    """Client identities seen through shared tokens, most recently seen first, with the account each is assigned to, its session count and, while the telemetry_identity_hints switch is on, the latest `user.email` and `agnes.user` their sessions sent that matched no account (`hint_*`, a hint for assigning, never used to attribute a session). While the telemetry_identity_paging switch is on, each identity also carries `unassigned_sessions` (its sessions that count toward no account), `total` counts every identity the filters match and `next_cursor` (`null` on the last page) goes back as `cursor` for the next page; under `with_unassigned_sessions` an identity whose count changes during a walk can move across the cursor. Off: `cursor` and `with_unassigned_sessions` answer `404 identity_paging_disabled`, and `total`, `next_cursor` and `unassigned_sessions` are `null`."""
    paging = paging_enabled()
    if not paging and (cursor or with_unassigned_sessions):
        raise HTTPException(status_code=404, detail={"code": "identity_paging_disabled"})
    listing = f"{'unassigned' if unassigned else 'all'}/{'busiest' if with_unassigned_sessions else 'recent'}"
    after = _identity_after(listing, cursor, with_unassigned_sessions) if cursor else None
    rows, total = client_sessions_repo().list_identities(
        unassigned_only=unassigned,
        unassigned_sessions_only=with_unassigned_sessions,
        limit=limit + 1 if paging else limit,
        after=after,
        paged=paging,
    )
    next_cursor = _identity_cursor(listing, rows[limit - 1], with_unassigned_sessions) if len(rows) > limit else None
    rows = rows[:limit]
    mask_hints(rows)
    emails = users_repo().get_by_ids([r["user_id"] for r in rows if r["user_id"]])
    for r in rows:
        r["user_email"] = emails.get(r["user_id"]) if r["user_id"] else None
    log_safe(
        user_id=admin["id"],
        action="telemetry.identities.read",
        resource="telemetry:identities",
        params={"unassigned": unassigned, "with_unassigned_sessions": with_unassigned_sessions},
    )
    return {"identities": rows, "total": total, "next_cursor": next_cursor}


def _assignable_user(ref: str) -> dict:
    users = users_repo()
    user = users.get_by_id(ref) or users.get_by_email_ci(ref)
    if not user:
        raise HTTPException(status_code=404, detail={"code": "user_not_found"})
    if not user.get("active") or (user.get("kind") or HUMAN_KIND) != HUMAN_KIND:
        raise HTTPException(status_code=422, detail={"code": "user_not_assignable"})
    return user


@router.put("/identities/{identity_id}", response_model=AssignedIdentityResponse)
def assign_identity(
    identity_id: str,
    payload: AssignIdentityRequest,
    admin: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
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
    mask_hints([row])
    if not paging_enabled():
        row.pop("unassigned_sessions", None)
    return {**row, "user_email": user["email"], "reowned_sessions": reowned}


def require_identity_hints() -> None:
    if not hints_enabled():
        raise HTTPException(status_code=404, detail={"code": "identity_hints_disabled"})


CLAIMS_STATEMENT_TIMEOUT_S_DEFAULT = 10
CLAIMS_READ_TIMEOUT_S_DEFAULT = 20
CLAIMS_TIMEOUT_S_MAX = 25


def claims_timeout_s(key: str, default: int) -> int:
    value = get_value("session_telemetry", key, default=default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= CLAIMS_TIMEOUT_S_MAX:
        return default
    return value


@router.get(
    "/identities/{identity_id}/claims",
    response_model=IdentityClaimsResponse,
    dependencies=[Depends(require_admin), Depends(require_identity_hints)],
)
def identity_claims_view(
    identity_id: str,
    limit: int = Query(20, ge=1, le=50),
    admin: dict = Depends(require_admin),
) -> dict:
    """What a client identity's latest stored telemetry batches said, found through its latest 100 sessions and decoded for every session of the identity they carry: per batch, the `agnes.user`, `user.email`, `service.name` and `os.type` values its records carried and `no_email` when neither e-mail arrived. Batches are kept `retention_days`; `past_retention` is true when none is left and the identity was last seen before that. Answers 404 while the telemetry_identity_hints switch is off, and 503 `identity_claims_timeout` when its identity and batch queries run past `session_telemetry.claims_statement_timeout_s` each or `session_telemetry.claims_read_timeout_s` together (decoding and the audit write are not covered)."""
    from src.audit_retention import TELEMETRY_BATCH_RETENTION_DAYS

    repo = client_sessions_repo()
    statement_s = claims_timeout_s("claims_statement_timeout_s", CLAIMS_STATEMENT_TIMEOUT_S_DEFAULT)
    read_s = claims_timeout_s("claims_read_timeout_s", CLAIMS_READ_TIMEOUT_S_DEFAULT)
    cutoff = datetime.now(UTC) - timedelta(days=TELEMETRY_BATCH_RETENTION_DAYS)
    try:
        with bounded_statements(read_s * 1000), capped_statements(statement_s * 1000):
            row = repo.get_identity(identity_id)
            if row is None:
                raise HTTPException(status_code=404, detail={"code": "identity_not_found"})
            session_ids, stored = repo.identity_batches(identity_id, since=cutoff.date(), limit=limit)
    except (sa.exc.DBAPIError, sa.exc.TimeoutError) as exc:
        if isinstance(exc, sa.exc.DBAPIError) and not exceeded_statement_bound(exc):
            raise
        raise HTTPException(
            status_code=503,
            detail={
                "code": "identity_claims_timeout",
                "message": (
                    f"Reading this identity's stored telemetry was cancelled: it did not get a database connection "
                    f"or finish within {statement_s} s per statement and {read_s} s in total, or it was cancelled "
                    "on the database. Retry later. The limits are session_telemetry.claims_statement_timeout_s and "
                    "session_telemetry.claims_read_timeout_s."
                ),
            },
        ) from exc
    batches = [
        {
            "received_at": batch["received_at"],
            "signal": batch["signal"],
            **identity_claims(batch["signal"], bytes(batch["body"]), session_ids),
        }
        for batch in stored
    ]
    log_safe(
        user_id=admin["id"],
        action="telemetry.identity.claims_read",
        resource=f"telemetry_identity:{identity_id}",
        params={"batches": len(batches)},
    )
    return {
        "id": row["id"],
        "kind": row["kind"],
        "value": row["value"],
        "last_seen_at": row["last_seen_at"],
        "retention_days": TELEMETRY_BATCH_RETENTION_DAYS,
        "past_retention": not batches and row["last_seen_at"] < cutoff,
        "batches": batches,
    }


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
