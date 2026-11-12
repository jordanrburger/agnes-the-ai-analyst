from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.agents_admin import _agent_is_shared, _err, _load_agent, _prompt_binding_git_path
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, get_current_user, require_session_or_user_pat
from src.agent_instruction_history import RevisionMeta
from src.repositories import agent_instruction_revisions_repo, agents_repo, users_repo


def require_agent_instruction_history_enabled(user: dict = Depends(get_current_user)) -> None:
    from app.switches import switch_value

    if not switch_value("agent_instruction_history"):
        raise HTTPException(status_code=409, detail={"code": "agent_instruction_history_disabled"})


router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_agent_instruction_history_enabled)],
)

RevisionSource = Literal["manual", "proposal", "rollback", "import"]


class RevisionSummary(BaseModel):
    """One version of an agent's instructions, without its text."""

    id: str
    previous_revision_id: str | None
    source: RevisionSource
    proposal_id: str | None
    restored_from_id: str | None
    created_by: str | None
    created_by_name: str | None
    created_at: datetime
    chars: int
    preview: str
    current: bool


class RevisionDetail(RevisionSummary):
    """One version of an agent's instructions, with its full text."""

    text: str


class RevisionList(BaseModel):
    """An agent's instruction revisions, newest first."""

    source: Literal["server"] = "server"
    agent_id: str
    instructions_follow: Literal["inline", "artifact", "git"]
    data: list[RevisionSummary]
    has_more: bool
    next_cursor: str | None


def _readable_agent(agent_id: str, user: dict, conn: Any) -> dict:
    return _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)


def _names(rows: list[dict]) -> dict[str, str]:
    ids = sorted({str(r["created_by"]) for r in rows if r.get("created_by")})
    if not ids:
        return {}
    info = users_repo().get_info_by_ids(ids)
    return {uid: (v.get("name") or v.get("email") or "") for uid, v in info.items()}


def _summary(row: dict, names: dict[str, str], current_id: str | None) -> dict:
    return {
        "id": row["id"],
        "previous_revision_id": row["previous_revision_id"],
        "source": row["source"],
        "proposal_id": row["proposal_id"],
        "restored_from_id": row["restored_from_id"],
        "created_by": row["created_by"],
        "created_by_name": names.get(str(row["created_by"])) if row["created_by"] else None,
        "created_at": row["created_at"],
        "chars": int(row["chars"] or 0),
        "preview": row["preview"] or "",
        "current": row["id"] == current_id,
    }


def _instructions_follow(agent_id: str) -> Literal["inline", "artifact", "git"]:
    from src.repositories import agent_prompt_bindings_repo

    mode = agent_prompt_bindings_repo().get(agent_id).get("source_mode")
    return mode if mode in ("artifact", "git") else "inline"


@router.get("/{agent_id}/instruction-revisions", response_model=RevisionList)
def list_instruction_revisions(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    repo = agent_instruction_revisions_repo()
    _readable_agent(agent_id, user, conn)
    if cursor and repo.get(agent_id, cursor) is None:
        raise _err(400, "invalid_cursor", "The cursor is not one of this agent's revisions")
    rows = repo.list_for_agent(agent_id, limit=limit + 1, before_id=cursor)
    has_more = len(rows) > limit
    rows = rows[:limit]
    latest = repo.latest(agent_id)
    names = _names(rows)
    current_id = latest["id"] if latest else None
    return {
        "agent_id": agent_id,
        "instructions_follow": _instructions_follow(agent_id),
        "data": [_summary(r, names, current_id) for r in rows],
        "has_more": has_more,
        "next_cursor": rows[-1]["id"] if has_more and rows else None,
    }


@router.get("/{agent_id}/instruction-revisions/{revision_id}", response_model=RevisionDetail)
def get_instruction_revision(
    agent_id: str,
    revision_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    repo = agent_instruction_revisions_repo()
    _readable_agent(agent_id, user, conn)
    row = repo.get(agent_id, revision_id)
    if row is None:
        raise _err(404, "revision_not_found", "No such revision of this agent's instructions")
    latest = repo.latest(agent_id)
    return {**_summary(row, _names([row]), latest["id"] if latest else None), "text": row["text"]}


@router.post("/{agent_id}/instruction-revisions/{revision_id}/restore", response_model=RevisionDetail)
def restore_instruction_revision(
    agent_id: str,
    revision_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    repo = agent_instruction_revisions_repo()
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    target = repo.get(agent_id, revision_id)
    if target is None:
        raise _err(404, "revision_not_found", "No such revision of this agent's instructions")
    bound_path = _prompt_binding_git_path(agent_id)
    if bound_path:
        raise _err(
            409,
            "source_owned",
            f"this agent's prompt is bound to {bound_path} in the template repo; "
            "edit it there, or ask an admin to unbind it",
        )
    if _instructions_follow(agent_id) == "artifact":
        raise _err(
            409,
            "instructions_follow_artifact",
            "This agent follows an instruction artifact; restore an earlier version of the artifact instead",
        )
    if target["text"] == (agent.get("system_prompt") or ""):
        raise _err(409, "revision_already_current", "The agent already follows this version of its instructions")
    latest = repo.latest(agent_id)
    touches_proposal = target["source"] == "proposal" or bool(latest and latest["source"] == "proposal")
    if touches_proposal and _agent_is_shared(agent_id):
        raise _err(
            409,
            "restore_needs_review",
            "This agent is shared and the change came from a suggested change; restoring it needs the "
            "owner's and an admin's approval",
        )
    recorded = agents_repo().update(
        agent_id,
        system_prompt=target["text"],
        revision=RevisionMeta(source="rollback", by=user["id"], restored_from_id=revision_id),
    )
    restored = repo.get(agent_id, recorded["id"]) if recorded else None
    if restored is None:
        raise _err(409, "revision_already_current", "The agent already follows this version of its instructions")
    from src.audit_helpers import log_safe

    log_safe(
        user_id=user["id"],
        action="agent.instructions.restore",
        resource=f"agent:{agent_id}",
        params={"revision_id": restored["id"], "restored_from_id": revision_id},
    )
    latest_now = repo.latest(agent_id)
    current_id = latest_now["id"] if latest_now else restored["id"]
    return {**_summary(restored, _names([restored]), current_id), "text": restored["text"]}

