from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StringConstraints

from app.api.people_gate import require_people, sees_private_agents
from app.api.people_models import PersonRefOut
from app.auth.agent_management import require_person_credential
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.people import corrections
from src.repositories import directory_corrections_repo, directory_repo
from src.user_identity import normalize_email

router = APIRouter(prefix="/api/directory", tags=["directory"])


class CorrectionIn(BaseModel):
    """What the directory has wrong about one person. `field` is `manager` (propose their manager's email), `unit` (the unit, or its path from the top with ` / ` between the levels), `title`, `name` (the name the directory shows for someone without an account name), or `other` (say what in `proposed`)."""

    about_email: str = Field(min_length=1, max_length=320)
    field: Literal["manager", "unit", "title", "name", "other"]
    proposed: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class CorrectionOut(BaseModel):
    id: str
    reporter: PersonRefOut
    about: PersonRefOut
    field: str
    current: str | None = Field(default=None, description="What the directory has for this field now.")
    current_source: str | None = Field(default=None, description="The source the directory row came from.")
    proposed: str
    current_manager: PersonRefOut | None = Field(
        default=None, description="For a `manager` report, the manager the directory has now, with their name."
    )
    proposed_manager: PersonRefOut | None = Field(
        default=None, description="For a `manager` report, the proposed manager, with their name."
    )
    note: str | None = None
    state: Literal["open", "applied", "declined"]
    decided_by: PersonRefOut | None = None
    decided_at: datetime | None = None
    created_at: datetime


@router.post(
    "/corrections",
    response_model=CorrectionOut,
    status_code=201,
    responses={
        200: {
            "model": CorrectionOut,
            "description": "You already had an identical open report; it is returned and no second one is made.",
        }
    },
)
@refreshes_admin_queue
def report_directory_correction(
    body: CorrectionIn,
    response: Response,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Report that the directory has someone's manager, unit, title or name wrong. An admin sees the report in the admin queue and either applies it, which stores your proposal as an admin edit that later imports do not overwrite, or declines it; either way you get an Inbox update. The person must be in the directory or have an account (`404 directory_person_not_found`); a member of a group the admin keeps out of the People listing (`people.hidden_groups`) is not found either, except for that person themself and an admin with admin rights active. A `name` correction is only for someone whose account has no name, since an account's own name always wins (`409 correction_name_from_account`). An open report of yours with the same person, field and proposal answers `200` with that report and makes no second one. A `manager` proposal must be an email address (`422 correction_manager_not_email`). At most 10 reports per person in 24 hours (`429 correction_rate_limited`). Only a person can report, not an agent run (`403 person_credential_required`). While the People section is switched off it answers `409 people_disabled`."""
    email = normalize_email(body.about_email)
    if not email or not corrections.reportable_person(
        email, may_see_hidden=email == normalize_email(user.get("email")) or sees_private_agents(user)
    ):
        raise HTTPException(
            status_code=404,
            detail={
                "error": "directory_person_not_found",
                "message": "Nobody with that email is in the directory or has an account.",
            },
        )
    if body.field == "name" and corrections.account_name(email):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "correction_name_from_account",
                "message": f"The name of {email} comes from their account, so a correction would never show. The account's owner can change it in their profile.",
            },
        )
    if body.field == "manager" and not corrections.is_email_address(body.proposed):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "correction_manager_not_email",
                "message": "A manager is proposed by email address, for example name@example.com.",
            },
        )
    repo = directory_corrections_repo()
    reporter_id = str(user["id"])
    since = corrections.report_window_start(datetime.now(UTC))
    outcome, row = repo.submit(
        {
            "reporter_user_id": reporter_id,
            "about_email": email,
            "field": body.field,
            "proposed": body.proposed,
            "note": body.note or None,
        },
        per_window=corrections.REPORTS_PER_DAY,
        since=since,
    )
    if outcome == "rate_limited" or row is None:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "correction_rate_limited",
                "message": f"at most {corrections.REPORTS_PER_DAY} correction reports in 24 hours",
            },
        )
    if outcome == "existing":
        response.status_code = 200
        return corrections.with_names([corrections.correction_out(row, directory_repo().get(email))])[0]
    log_safe(
        user_id=user.get("id"),
        action="directory.correction_report",
        resource=f"directory_correction:{row['id']}",
        params={"field": body.field},
    )
    return corrections.with_names([corrections.correction_out(row, directory_repo().get(email))])[0]
