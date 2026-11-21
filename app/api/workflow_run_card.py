from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.artifacts import access as pub_access
from app.auth.dependencies import credential_chat_session_id, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from src.workflows import exposure
from src.workflows import run_card


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts)])


class RunCardRight(BaseModel):
    allowed: bool
    reason: str | None = Field(default=None, description="Why the person may not, in plain words; null when they may.")


class RunCardRefusal(BaseModel):
    code: Literal[
        "instance_admin_only",
        "not_activated",
        "workflow_paused",
        "needs_reactivation",
        "deputy_cannot_start",
        "not_owner",
    ]
    message: str


class RunCardRun(BaseModel):
    id: str
    mode: str
    state: str
    href: str = Field(description="Where the person sees the run: its run detail, or the form's receipts.")


class WorkflowRunCardOut(BaseModel):
    offer_id: str = Field(
        description="Identifies this card. Its runs start with the idempotency key `run-card:<offer_id>`, so a "
        "second click returns the same run."
    )
    artifact_id: str
    title: str
    owner_name: str | None = Field(
        default=None, description="The owner's name; null for an instance workflow or your own."
    )
    yours: bool = Field(default=False, description="True when the person behind the chat owns the workflow.")
    instance: bool = False
    version: int | None = Field(default=None, description="The active version a click runs.")
    activation_id: str | None = None
    summary: str | None = Field(default=None, description="What the workflow does, in one line (its goal).")
    fields: dict[str, Any] | None = Field(
        default=None, description="For a workflow that starts from a form: the form as a JSON Schema object."
    )
    budget_usd: str | None = Field(default=None, description="The run's budget cap in USD; null when it has none.")
    live: RunCardRight = Field(description="Whether the person may start a live run.")
    test: RunCardRight = Field(description="Whether the person may start a test run.")
    refusal: RunCardRefusal | None = Field(
        default=None, description="Set when the person may start neither: the reason, in plain words."
    )
    started_live: RunCardRun | None = Field(default=None, description="The live run this card started, if any.")
    started_test: RunCardRun | None = Field(default=None, description="The test run this card started, if any.")
    href: str = Field(description="The workflow page, or its form page, where the person can start it by hand.")
    expires_at: datetime
    expired: bool
    delivery: Literal["card", "link"] = Field(
        description="`card` only for a web chat session of the person; `link` everywhere else (Slack, Teams, "
        "Telegram, an outside MCP client, the API), where the agent gives the person `link` instead."
    )
    link: str | None = Field(default=None, description="With `delivery: link`: the absolute address of `href`.")


def _refuse(code: str, status: int, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def _person_and_session(request: Request, user: Any) -> tuple[dict[str, Any], str | None]:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    if isinstance(user, AgentPrincipal):
        person_id, session_id = str(user.caller_user_id or user.owner_user_id), user.session_id
    elif isinstance(user, PRINCIPAL_TYPES):
        raise _refuse(
            "shared_session_not_supported",
            403,
            "a shared chat cannot offer a run: each person starts it from their own chat or the workflow page",
        )
    else:
        person_id, session_id = str(user["id"]), credential_chat_session_id(request)
    from app.auth.elevation import admin_reach

    person = users_repo().get_by_id(person_id)
    if person is None or person.get("active") is False or not is_person(person):
        raise _refuse("principal_not_supported", 403, "only a person starts a workflow run")
    person["is_admin"] = admin_reach(person_id)
    return person, session_id


def _delivery(session_id: str | None, person: dict[str, Any]) -> Literal["card", "link"]:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    if not session_id:
        return "link"
    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.user_email).lower() != str(person.get("email") or "").lower():
        return "link"
    surface = getattr(session.surface, "value", session.surface)
    return "card" if surface == Surface.WEB.value else "link"


@router.get("/api/workflows/{artifact_id}/run-card", response_model=WorkflowRunCardOut)
def workflow_run_card(
    request: Request,
    artifact_id: str,
    offer: str | None = Query(default=None, max_length=40, description="An earlier card's `offer_id`."),
    activation: str | None = Query(
        default=None, max_length=100, description="With `offer`: the card's `activation_id`, to find its runs."
    ),
    user: Any = Depends(get_current_user),
) -> dict[str, Any]:
    """The Run card a chat shows for one workflow: its active version, what it does, its form fields and budget cap, and whether the person behind the chat may start a live run or a test run, with the reason when not. Nothing starts here: the person's own click calls `POST /api/workflows/{id}/runs`, `/test-runs` or `/form-runs` with the key `run-card:<offer_id>`. With `offer` (and `activation`) it also returns the runs that card started. Called by the `workflow_run_offer` tool and by the card in the browser; `404 artifact_not_found` for a workflow neither the chat nor the person may open."""
    person, session_id = _person_and_session(request, user)
    if not exposure.surfaces_on_for(person):
        raise HTTPException(status_code=404, detail={"error": "feature_disabled"})
    try:
        out = run_card.card(
            caller=user, person=person, artifact_id=artifact_id, offer_id=offer, activation_id=activation
        )
    except run_card.CardNotFound as exc:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"}) from exc
    except run_card.BadOffer as exc:
        raise _refuse("invalid_offer", 422, "that is not a Run card's offer id") from exc
    delivery = _delivery(session_id, person)
    link = None
    if delivery == "link":
        from app.auth.public_url import pinned_public_base_url
        from src.workflows.readiness_fix import absolute_url

        pinned = pinned_public_base_url()
        link = absolute_url(out["href"]) or (f"{pinned}{out['href']}" if pinned else None)
    return {**out, "delivery": delivery, "link": link}


__all__ = ["router"]
