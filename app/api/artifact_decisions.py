"""Artifact decisions — main-origin REST API.

A decision is the artifact-scoped record of what was decided (see
``src/artifacts/decisions.py``). Every reader of the artifact lists and reads
them; only an Editor (``manage`` level) creates, edits, supersedes or deletes
one, and they stay writable while the artifact is ``final``.

``require_artifact_level("read")`` is the coarse gate (404 for an artifact the
caller cannot see); the service decides the rest, so a reader who tries to
write gets ``403 insufficient_level`` with a hint. A comment thread cited as a
source is shown only to a viewer who may see that thread.

``POST .../versions/{number}/decision-suggestions`` asks the server-side model
for candidate decisions and stores nothing.

Postgres-only (A3): ``_service()`` resolves the PG-only repositories first, so
a DuckDB-backed instance answers the typed ``501``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _check_suggest_rate, _service, _translate
from app.artifacts.access import human_id, require_artifact_level
from app.instance_config import artifacts_config
from src.artifacts.decisions import MAX_DECIDED_BY_CHARS, MAX_DECISION_TEXT_CHARS, MAX_DECISION_TITLE_CHARS
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])

_require_read = require_artifact_level("read")

Outcome = Literal["accepted", "rejected", "deferred"]


class DecisionCreate(BaseModel):
    title: str = Field(max_length=MAX_DECISION_TITLE_CHARS, description="One line: what was decided.")
    statement: str = Field(default="", max_length=MAX_DECISION_TEXT_CHARS, description="Markdown.")
    rationale: str = Field(default="", max_length=MAX_DECISION_TEXT_CHARS, description="Markdown: why.")
    outcome: Outcome = "accepted"
    decided_by_user_id: str | None = Field(default=None, description="The account that decided, when there is one.")
    decided_by_name: str | None = Field(
        default=None, max_length=MAX_DECIDED_BY_CHARS, description='Who decided, as text, e.g. "CEO".'
    )
    decided_at: str | None = Field(default=None, description="ISO 8601 date or timestamp; now when omitted.")
    version_number: int | None = Field(default=None, ge=1, description="The version this decision belongs to.")
    source_thread_ids: list[str] = Field(default_factory=list, description="Comment threads it came from.")
    supersedes_id: str | None = Field(default=None, description="The accepted decision this one replaces.")


class DecisionUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=MAX_DECISION_TITLE_CHARS)
    statement: str | None = Field(default=None, max_length=MAX_DECISION_TEXT_CHARS)
    rationale: str | None = Field(default=None, max_length=MAX_DECISION_TEXT_CHARS)
    outcome: Outcome | None = None
    decided_by_user_id: str | None = None
    decided_by_name: str | None = Field(default=None, max_length=MAX_DECIDED_BY_CHARS)
    decided_at: str | None = None
    version_number: int | None = Field(default=None, ge=1)
    source_thread_ids: list[str] | None = None
    supersedes_id: str | None = None


class DecisionSource(BaseModel):
    available: bool
    id: str | None = None
    kind: str | None = None
    label: str | None = None
    version_number: int | None = None
    url: str | None = None


class DecisionOut(BaseModel):
    id: str
    artifact_id: str
    title: str
    statement: str
    rationale: str
    outcome: Outcome
    decided_by_user_id: str | None = None
    decided_by_name: str | None = None
    decided_at: datetime
    version_number: int | None = None
    supersedes_id: str | None = None
    superseded_by_id: str | None = None
    superseded: bool
    recorded_by: str | None = None
    recorded_by_name: str | None = None
    source_threads: list[DecisionSource]
    created_at: datetime
    updated_at: datetime


class DecisionsResponse(BaseModel):
    data: list[DecisionOut]
    may_manage: bool
    artifact_status: str | None = None


class DecisionDraft(BaseModel):
    title: str
    statement: str
    rationale: str
    outcome: Outcome
    source_thread_ids: list[str]


class DecisionSuggestions(BaseModel):
    version: int
    drafts: list[DecisionDraft]


def _audit_params(row: dict) -> dict:
    return {"decision_id": row["id"], "outcome": row["outcome"], "version": row.get("version_number")}


@router.get("/{artifact_id}/decisions", response_model=DecisionsResponse, response_model_exclude_unset=True)
def list_decisions(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Every decision recorded on the artifact, newest first, with ``may_manage``
    saying whether the caller may write. A cited comment thread the caller may
    not see comes back as ``{"available": false}``."""
    user, pub, level = ctx
    try:
        return svc.decisions.list_decisions(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/decisions", status_code=201, response_model=DecisionOut, response_model_exclude_unset=True)
def create_decision(body: DecisionCreate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Record a decision — Editors only, also while the artifact is final."""
    user, pub, level = ctx
    try:
        row = svc.decisions.create_decision(actor=_actor(user, level=level), artifact_id=pub["id"], **body.model_dump())
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.decision.create", resource=pub["id"], params=_audit_params(row))
    return row


@router.get("/{artifact_id}/decisions/{decision_id}", response_model=DecisionOut, response_model_exclude_unset=True)
def get_decision(decision_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        return svc.decisions.get_decision(
            actor=_actor(user, level=level), artifact_id=pub["id"], decision_id=decision_id
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.patch("/{artifact_id}/decisions/{decision_id}", response_model=DecisionOut, response_model_exclude_unset=True)
def update_decision(
    decision_id: str, body: DecisionUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Edit or supersede a decision — Editors only. Only the fields sent change;
    an explicit ``null`` clears an optional one."""
    user, pub, level = ctx
    try:
        row = svc.decisions.update_decision(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            decision_id=decision_id,
            **body.model_dump(exclude_unset=True),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.decision.update", resource=pub["id"], params=_audit_params(row))
    return row


@router.delete("/{artifact_id}/decisions/{decision_id}", status_code=204)
def delete_decision(decision_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.decisions.delete_decision(actor=_actor(user, level=level), artifact_id=pub["id"], decision_id=decision_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.decision.delete",
        resource=pub["id"],
        params={"decision_id": decision_id},
    )


@router.post(
    "/{artifact_id}/versions/{number}/decision-suggestions",
    response_model=DecisionSuggestions,
    response_model_exclude_unset=True,
)
def suggest_decisions(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Ask the server-side model to draft decisions for version ``number`` from
    its diff to the previous version, its note and the comments resolved in it —
    returned, NOT saved. Editors only; each draft cites its source thread ids.

    ``409 llm_not_configured`` without a server-side model, ``409
    nothing_to_suggest`` when the version has nothing to read, ``502 llm_failed``
    when the provider errors or runs past
    ``artifacts.summaries.suggest_timeout_seconds``, ``429 rate_limited`` past
    ``artifacts.summaries.suggest_per_minute``.
    """
    from src.artifacts.decision_suggestions import suggest_decisions as draft
    from src.artifacts.summaries import SuggestionUnavailable

    user, pub, level = ctx
    actor = _actor(user, level=level)
    config = artifacts_config()
    try:
        svc.decisions.require_editor(actor, pub["id"])
        _check_suggest_rate(str(actor["id"]), config["summaries_suggest_per_minute"])
        return draft(
            svc,
            actor=actor,
            artifact_id=pub["id"],
            number=number,
            timeout_s=float(config["summaries_suggest_timeout_seconds"]),
        )
    except SuggestionUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc


__all__ = ["router"]
