from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from app.api.people_gate import acting_user_id, require_people
from app.api.people_models import JobDescriptionIn, JobDescriptionOut, PeopleSearchResponse, UnitTree
from app.auth.access import is_admin_session
from app.auth.agent_management import require_person_credential
from app.auth.dependencies import get_current_user
from app.cursor import MAX_OFFSET
from src.audit_helpers import log_safe
from src.people import search as people_search
from src.people.text import split_path
from src.repositories import job_descriptions_repo, users_repo

router = APIRouter(prefix="/api/directory", tags=["directory"])


def _caller(user: Any) -> dict[str, Any]:
    if isinstance(user, dict):
        return user
    acting = acting_user_id(user)
    if not acting:
        return {}
    return users_repo().get_by_id(acting) or {}


def _job_description(user_id: str, row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {"user_id": user_id, "text": "", "responsibilities": [], "help_counts_hidden": False, "updated_at": None}
    return {
        "user_id": user_id,
        "text": row.get("text") or "",
        "responsibilities": list(row.get("responsibilities") or []),
        "help_counts_hidden": bool(row.get("help_counts_hidden")),
        "updated_at": row.get("updated_at"),
    }


@router.get("/people", response_model=PeopleSearchResponse)
def search_people(
    q: str = Query(default="", max_length=200, description="Words to find in a name, title, unit or Responsibility."),
    view: Literal["everyone", "my_unit", "leads", "agents"] = Query(
        default="everyone",
        description="`my_unit` keeps your own unit and below it; `leads` keeps managers; `agents` keeps the agents you may run or own.",
    ),
    unit: str = Query(default="", max_length=4000, description="A unit path with ` / ` between the levels."),
    include_agents: bool = Query(default=False, description="Also list the agents you may run or own."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Find colleagues by name, email, title, unit or Responsibility. Every word of `q` must appear (case and accents do not matter); people whose Responsibility matched come first, with `matched_responsibility` naming the line. Everyone in the imported directory is listed, plus every active account the directory does not know (`in_directory: false`). `view=my_unit` keeps your unit and the units below it and answers `view_unavailable: "not_in_directory"` when the directory does not know you; `view=leads` keeps the people someone reports to; `view=agents` keeps only agents. `view_counts` says how many match in each view. `include_agents=true` adds the agents you may run or own (another person's drafts never), each with the person accountable for it and the agent it sits under; a person's `agent_count` counts only their ready agents you may run; an agent session, which is a restriction of its person, gets no agent rows and `agent_count` 0. Members of the groups named in `people.hidden_groups` are left out. It describes the organization and grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    return people_search.search(
        _caller(user),
        q=q,
        view=view,
        unit=split_path(unit) or None,
        include_agents=include_agents,
        agents_visible=isinstance(user, dict),
        admin=is_admin_session(user),
        limit=limit,
        offset=offset,
    )


@router.get("/units", response_model=UnitTree)
def get_units(
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """The company's units as a tree, from the imported directory: each unit's path, how many people sit in it or below it, and how many ready agents sit in it or below it (an agent sits in its own unit, else its parent agent's, else its owner's). The agent count covers every agent and names none. An agent-led unit (`kind: agent_led`, with `unit_id`, its `lead` agent and the `accountable` person, the lead's owner) sits under its lead's unit; `lead` is null when the lead is an agent you may not see (another person's draft or an agent not shared with you), so only its owner, the people it is shared with and admins learn its name; its members are the agents under its lead, so its `member_count` is always 0 and its agents count toward the units above it. Members of the groups named in `people.hidden_groups` are not counted. It grants nothing. While the People section is switched off it answers `409 people_disabled`."""
    caller = _caller(user)
    return people_search.unit_tree(str(caller.get("id") or ""), admin=is_admin_session(user))


@router.get("/me/job-description", response_model=JobDescriptionOut)
def get_my_job_description(
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_people),
) -> dict:
    """Your own Job Description: the Markdown text, your Responsibilities and whether your help counts are hidden from your card. Empty when you have not written one. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(_caller(user).get("id") or "")
    return _job_description(user_id, job_descriptions_repo().get(user_id))


@router.put("/me/job-description", response_model=JobDescriptionOut)
def put_my_job_description(
    body: JobDescriptionIn,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_people),
) -> dict:
    """Replace your own Job Description: Markdown text (up to 20,000 characters), up to 20 Responsibilities (a line of up to 120 characters, an optional note and cadence) and `help_counts_hidden` to keep how many people you helped off your card. Everyone signed in reads it on your card and finds you by its Responsibilities. Only a person can write it, in the web UI, with their own token or through their own connector; an agent run answers 403. While the People section is switched off it answers `409 people_disabled`."""
    user_id = str(user.get("id") or "")
    responsibilities = [r.model_dump(exclude_none=True) for r in body.responsibilities]
    row = job_descriptions_repo().upsert(
        user_id, text=body.text, responsibilities=responsibilities, help_counts_hidden=body.help_counts_hidden
    )
    log_safe(
        user_id=user_id,
        action="directory.job_description_update",
        resource=f"user:{user_id}",
        params={"chars": len(body.text), "responsibilities": len(responsibilities)},
    )
    return _job_description(user_id, row)
