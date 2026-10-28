from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.issue_triage import (
    RubricError,
    default_group_id,
    rubric_from_row,
    triage_on,
    validate_rubric,
)
from src.repositories import issue_triage_repo

router = APIRouter(prefix="/api/admin/issue-triage", tags=["issue-triage"])


class ResponderBody(BaseModel):
    """One responder: who answers a kind of issue report."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Stable id, lowercase letters, digits, `-` or `_`; `default` is reserved.")
    name: str = Field(description="Display name.")
    description: str = Field(description="What this responder takes; triage reads it.")
    kind: Literal["group", "support_tracker"] = Field(
        description="`group`: an instance group answers in Agnes. `support_tracker`: sent to the support tracker."
    )
    group_id: str | None = Field(default=None, description="The group, for a `group` responder.")


class RubricBody(BaseModel):
    """The rubric an admin saves."""

    model_config = ConfigDict(extra="forbid")

    responders: list[ResponderBody] = Field(default_factory=list)
    coordinators_group_id: str | None = Field(
        default=None,
        description="The group behind the default responder. Empty: the system Admin group.",
    )
    enabled: bool = Field(default=False, description="Whether new reports wait for triage.")


class RubricView(BaseModel):
    """The instance's rubric and its default responder."""

    responders: list[ResponderBody]
    coordinators_group_id: str | None
    default_group_id: str | None
    enabled: bool
    enabled_at: datetime | None
    updated_at: datetime | None
    updated_by: str | None


def _require_switch() -> None:
    if not triage_on():
        raise HTTPException(status_code=404, detail={"error": "issue_triage_disabled", "message": "Not found"})


def _view(row: dict[str, Any] | None) -> RubricView:
    rubric = rubric_from_row(row)
    return RubricView(
        responders=[ResponderBody(**r.as_dict()) for r in rubric.responders],
        coordinators_group_id=rubric.coordinators_group_id,
        default_group_id=default_group_id(rubric),
        enabled=rubric.enabled,
        enabled_at=rubric.enabled_at,
        updated_at=(row or {}).get("updated_at"),
        updated_by=(row or {}).get("updated_by"),
    )


@router.get("/rubric", response_model=RubricView)
def get_rubric(user: dict = Depends(require_admin)) -> RubricView:
    """The issue triage rubric: the responders, the coordinators group and whether it is on."""
    _require_switch()
    return _view(issue_triage_repo().get_rubric())


@router.put("/rubric", response_model=RubricView)
async def put_rubric(body: RubricBody, user: dict = Depends(require_admin)) -> RubricView:
    """Replace the issue triage rubric.

    Refused with 400 when a responder is malformed or names a group that does
    not exist, and with 409 `coordinators_empty` when the group behind the
    default responder has no active members. Switching it on records the
    moment: reports filed before it are sent to the support tracker as before.
    """
    _require_switch()
    raw = body.model_dump()

    def _save() -> dict[str, Any]:
        repo = issue_triage_repo()
        try:
            responders, coordinators = validate_rubric(raw)
        except RubricError as e:
            status = 409 if e.code == "coordinators_empty" else 400
            raise HTTPException(status_code=status, detail={"error": e.code, "message": str(e)}) from e
        return repo.save_rubric(
            responders=[r.as_dict() for r in responders],
            coordinators_group_id=coordinators,
            enabled=body.enabled,
            updated_by=user.get("id"),
        )

    view = await run_in_threadpool(lambda: _view(_save()))
    log_safe(
        user_id=user.get("id"),
        action="issue.triage_rubric_saved",
        resource="issue_triage_rubric",
        params={"responders": len(body.responders), "enabled": body.enabled},
    )
    return view
