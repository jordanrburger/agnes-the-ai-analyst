from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.auth.super_admin import can_read_transcripts
from src.repositories import chat_session_repo, users_repo

STARTERLESS_KINDS = frozenset({"schedule", "webhook", "task"})

BASIS_STARTER = "starter"
BASIS_OWNER = "owner"
BASIS_ADMIN = "admin"
BASIS_PRINCIPAL = "principal"
WORKFLOW_TRIGGER_PREFIX = "workflow:"


@dataclass(frozen=True)
class RunProvenance:
    session: Any | None
    principal_id: str | None
    starter_id: str | None
    owner_id: str
    trigger_kind: str
    trigger_ref: str = ""

    @property
    def workflow_launched(self) -> bool:
        return self.trigger_kind == "event" and self.trigger_ref.startswith(WORKFLOW_TRIGGER_PREFIX)

    @property
    def clear(self) -> bool:
        if self.principal_id is None:
            return False
        if self.workflow_launched:
            return True
        if self.starter_id:
            return self.starter_id == self.principal_id
        return self.trigger_kind in STARTERLESS_KINDS and self.principal_id == self.owner_id


def _user_id_for_email(email: str | None, cache: dict[str, str | None]) -> str | None:
    if not email:
        return None
    key = email.strip().lower()
    if key not in cache:
        cache[key] = (users_repo().get_by_email(email) or {}).get("id")
    return cache[key]


def run_provenance(
    run: dict[str, Any], agent: dict[str, Any], cache: dict[str, str | None] | None = None
) -> RunProvenance:
    session_id = run.get("session_id")
    session = chat_session_repo().get_session(session_id) if session_id else None
    principal_id = _user_id_for_email(getattr(session, "user_email", None), cache if cache is not None else {})
    return RunProvenance(
        session=session,
        principal_id=principal_id,
        starter_id=run.get("triggered_by_user_id") or None,
        owner_id=str(agent["owner_user_id"]),
        trigger_kind=str(run.get("trigger_kind") or ""),
        trigger_ref=str(run.get("trigger_ref") or ""),
    )


def transcript_basis(provenance: RunProvenance, caller_id: str, conn: Any = None) -> str | None:
    if provenance.workflow_launched:
        if caller_id == provenance.principal_id:
            return BASIS_PRINCIPAL
    elif provenance.clear and caller_id == provenance.starter_id == provenance.principal_id:
        return BASIS_STARTER
    elif provenance.clear and caller_id == provenance.owner_id == provenance.principal_id:
        return BASIS_OWNER
    session = provenance.session
    if (
        can_read_transcripts(caller_id, conn)
        and getattr(session, "knowledge_repository_touched_at", None) is None
        and getattr(session, "private_since", None) is None
    ):
        return BASIS_ADMIN
    return None


def transcript_visibility(run: dict[str, Any], caller: dict[str, Any], basis: str) -> Any | None:
    if basis != BASIS_ADMIN or not run.get("session_id"):
        return None
    from app.auth.session_sensitivity import sensitivity_on, visibility

    if not sensitivity_on():
        return None
    vis = visibility(caller, "chat", str(run["session_id"]), via="agent_run_transcript")
    return None if vis.whole else vis


def started_and_ran_as(
    run: dict[str, Any], agent: dict[str, Any], caller_id: str, cache: dict[str, str | None]
) -> bool:
    if not run.get("triggered_by_user_id") or run["triggered_by_user_id"] != caller_id:
        return False
    if not run.get("session_id"):
        return True
    return run_provenance(run, agent, cache).principal_id == caller_id


def ran_as_owner(run: dict[str, Any], agent: dict[str, Any], cache: dict[str, str | None]) -> bool:
    provenance = run_provenance(run, agent, cache)
    return provenance.clear and provenance.principal_id == provenance.owner_id


def transcript_scope(run: dict[str, Any]) -> str:
    return "turn" if run.get("turn_id") else "unavailable"


def transcript_history(provenance: RunProvenance, scope: str) -> str:
    if provenance.session is None:
        return "missing"
    if scope == "unavailable" or not provenance.clear:
        return "ambiguous"
    return "exact"
