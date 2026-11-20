from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from app.api.people_corrections import CorrectionOut
from app.api.people_gate import require_people
from app.api.people_models import AgentRefOut, PersonRefOut
from app.auth.access import require_admin
from app.auth.super_admin import guard_unit_group_members
from app.cursor import decode_offset, offset_envelope
from app.services.admin_queue_notify import ADMIN_QUEUE_KIND, outcome_text, refreshes_admin_queue
from src.audit_helpers import log_safe
from src.directory.names import with_directory_names
from src.people import corrections
from src.people.place import person_ref
from src.repositories import (
    agent_place_repo,
    agent_questions_repo,
    directory_corrections_repo,
    directory_repo,
    users_repo,
)
from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/directory",
    tags=["admin-directory"],
    dependencies=[Depends(require_admin), Depends(guard_unit_group_members)],
)

QUEUE_KEY = "directory_corrections"


class CorrectionList(BaseModel):
    data: list[CorrectionOut]
    has_more: bool
    next_cursor: str | None = None
    open_count: int = Field(description="How many reports wait for a decision.")
    total: int = Field(description="How many reports match `state`, across every page.")


class CorrectionDecision(BaseModel):
    """`apply` stores the proposal as an admin edit of that one person; `decline` closes the report without a change."""

    decision: Literal["apply", "decline"]


class OrphanCandidate(BaseModel):
    role: Literal["backup", "manager"]
    person: PersonRefOut


class OrphanAgent(BaseModel):
    agent: AgentRefOut
    status: Literal["draft", "ready"]
    owner: PersonRefOut
    owner_deactivated_at: datetime
    candidates: list[OrphanCandidate] = Field(
        description="Who could take the agent over: its backup, then the former owner's manager, each only while they have an active account."
    )


class OrphanList(BaseModel):
    data: list[OrphanAgent]
    has_more: bool = False
    next_cursor: str | None = None


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"error": "directory_correction_not_found", "message": "There is no correction report with that id."},
    )


def _decided() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"error": "directory_correction_decided", "message": "this report was already decided"},
    )


@router.get("/corrections", response_model=CorrectionList)
def list_directory_corrections(
    state: Literal["open", "all"] = Query(
        default="open", description="`open` for the reports that wait, `all` for every report."
    ),
    limit: int = Query(default=100, ge=1, le=200),
    cursor: str | None = Query(default=None, description="`next_cursor` of the previous page."),
    _admin: dict = Depends(require_admin),
    _gate: None = Depends(require_people),
) -> dict:
    """The reports people made about a wrong manager, unit, title or name in the directory, open ones first, then newest first, a page of `limit` (at most 200), paged by `cursor` from `next_cursor`, with `total` across every page. Each shows what the directory has now (`current`) and which source that field came from (`current_source`), next to what the reporter proposes. While the People section is switched off it answers `409 people_disabled`."""
    repo = directory_corrections_repo()
    offset = decode_offset(cursor)
    rows, total = repo.list("open" if state == "open" else None, limit=limit, offset=offset)
    attrs = directory_repo().attributes_by_email(sorted({r["about_email"] for r in rows}))
    shown = corrections.with_names([corrections.correction_out(r, attrs.get(r["about_email"])) for r in rows])
    return {**offset_envelope(shown, total=total, offset=offset), "open_count": repo.open_count()}


_FIELD_WORDS = {"manager": "Manager", "unit": "Unit", "title": "Title", "name": "Name", "other": "Other"}


def _notify_reporter(row: dict[str, Any], about: dict[str, Any], applied: bool) -> None:
    from app.notifications import publish_notification

    who = about.get("name") or about.get("email") or row["about_email"]
    try:
        publish_notification(
            row["reporter_user_id"],
            {
                "kind": "directory_correction_decided",
                "title": f"Your correction about {who} was {'applied' if applied else 'declined'}",
                "body": f"{_FIELD_WORDS.get(row['field'], row['field'].capitalize())}: {row['proposed']}",
                "event_key": f"directory_correction:{row['id']}",
                "url": f"/people/{row['about_email']}",
                "target_type": "directory_correction",
                "target_id": row["id"],
            },
        )
    except Exception:
        logger.warning("directory correction notification dropped for %s", row.get("id"), exc_info=True)


def _resolve_queue_item(row: dict[str, Any], admin: dict[str, Any]) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(
        "directory_correction_confirm", "directory_correction", row["id"], "An admin decided this report"
    )

    resolve_target_notifications(
        ADMIN_QUEUE_KIND,
        QUEUE_KEY,
        row["id"],
        outcome_text(QUEUE_KEY, {"state": row["state"], "actor": admin.get("name") or admin.get("email")}),
        by_user_id=str(admin["id"]),
    )


@router.post("/corrections/{correction_id}/decide", response_model=CorrectionOut)
@refreshes_admin_queue
def decide_directory_correction(
    body: CorrectionDecision,
    correction_id: str = Path(max_length=64),
    admin: dict = Depends(require_admin),
    _gate: None = Depends(require_people),
) -> dict:
    """Apply or decline one correction report. `apply` writes the proposal as an `admin` value of that one field (a manager must be an email address, a unit may be a path with ` / ` between the levels): it is stored as an admin edit that names the report, no later import or sync overwrites it, and it stays until released with `DELETE /api/admin/directory/people/{person}/edits/{field}`, while the person's other fields keep their source and keep updating. A person the directory did not know yet becomes a row of source `admin`; the edit survives an import that no longer lists the person. A manager who is the person themselves (`422 correction_manager_is_self`) or is nobody in the directory and has no account (`422 correction_manager_unknown`) is refused and the report stays open. A report about something `other` cannot be applied here (`409 correction_not_applicable`): change it in the source and decline the report. The reporter gets an Inbox update either way. `404 directory_correction_not_found`, `409 directory_correction_decided` for a report already decided. With super admin mode on, a change that would add or remove members of a unit group holding rights only a super admin grants is refused unless a super admin makes it (`403 super_admin_required`). While the People section is switched off it answers `409 people_disabled`."""
    repo = directory_corrections_repo()
    found = repo.get(correction_id)
    if found is None:
        raise _not_found()
    if found["state"] != "open":
        raise _decided()
    admin_id = str(admin["id"])
    applied = body.decision == "apply"
    if applied:
        try:
            corrections.applied_attributes(found["field"], found["proposed"], None)
        except corrections.CorrectionNotApplicable as exc:
            raise HTTPException(
                status_code=409, detail={"error": "correction_not_applicable", "message": str(exc)}
            ) from exc
        if found["field"] == "manager":
            try:
                corrections.check_manager(found["about_email"], found["proposed"])
            except corrections.CorrectionManagerRefused as exc:
                raise HTTPException(status_code=422, detail={"error": exc.error, "message": exc.message}) from exc
    directory = directory_repo()
    written: dict[str, Any] = {}

    def write(conn: Any, decided: dict[str, Any]) -> None:
        written.update(
            directory.correct(
                conn,
                decided["about_email"],
                lambda held: corrections.applied_attributes(decided["field"], decided["proposed"], held),
                imported_by=admin_id,
                corrected=corrections.CORRECTED_FIELD[str(decided["field"])],
                report_id=correction_id,
            )
        )

    row = repo.decide(
        correction_id, state="applied" if applied else "declined", decided_by=admin_id, then=write if applied else None
    )
    if row is None:
        raise _decided()
    out = corrections.with_names([corrections.correction_out(row, written or None)])[0]
    log_safe(
        user_id=admin_id,
        action="directory.correction_decide",
        resource=f"directory_correction:{correction_id}",
        params={"decision": body.decision, "field": row["field"]},
    )
    _notify_reporter(row, out["about"], applied)
    _resolve_queue_item(row, admin)
    return out


def _owner_managers(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    emails = sorted({normalize_email(r["owner_email"]) for r in rows if r.get("owner_email")})
    attrs = directory_repo().attributes_by_email(emails)
    users = users_repo()
    managers: dict[str, dict[str, Any]] = {}
    for email in emails:
        manager_email = (attrs.get(email) or {}).get("manager_email")
        if not manager_email or normalize_email(manager_email) == email:
            continue
        ref = corrections.active_person_ref(users.get_by_email_ci(manager_email))
        if ref is not None:
            managers[email] = ref
    return managers


def _active_backups(agent_ids: list[str]) -> dict[str, dict[str, Any]]:
    backups = agent_questions_repo().backups_for(agent_ids)
    users = users_repo()
    accounts = {uid: users.get_by_id(uid) for uid in sorted({b["user_id"] for b in backups.values()})}
    active: dict[str, dict[str, Any]] = {}
    for agent_id, backup in backups.items():
        ref = corrections.active_person_ref(accounts.get(backup["user_id"]))
        if ref is not None:
            active[agent_id] = ref
    return active


@router.get("/orphans", response_model=OrphanList)
def list_orphaned_agents(
    _admin: dict = Depends(require_admin),
    _gate: None = Depends(require_people),
) -> dict:
    """Agents whose owner was deactivated, oldest deactivation first, each with who could take it over: the agent's backup, then the former owner's manager from the directory, each only while they have an active account. A person's own Chief of Staff is not listed. Transfer each agent with `POST /api/admin/agents/{agent_id}/transfer-ownership` (`agnes admin agents transfer`). While the People section is switched off it answers `409 people_disabled`."""
    rows = agent_place_repo().orphans()
    backups = _active_backups([r["id"] for r in rows])
    managers = _owner_managers(rows)
    items: list[dict[str, Any]] = []
    for r in rows:
        owner_email = normalize_email(r.get("owner_email"))
        candidates: list[dict[str, Any]] = []
        if r["id"] in backups:
            candidates.append({"role": "backup", "person": backups[r["id"]]})
        manager = managers.get(owner_email)
        if manager is not None and all(c["person"]["user_id"] != manager["user_id"] for c in candidates):
            candidates.append({"role": "manager", "person": manager})
        items.append(
            {
                "agent": {"id": r["id"], "name": r["name"]},
                "status": "ready" if r.get("status") == "ready" else "draft",
                "owner": person_ref(r.get("owner_email"), r["owner_user_id"], r.get("owner_name")),
                "owner_deactivated_at": r["owner_deactivated_at"],
                "candidates": candidates,
            }
        )
    with_directory_names(ref for item in items for ref in (item["owner"], *(c["person"] for c in item["candidates"])))
    return {"data": items, "has_more": False, "next_cursor": None}
