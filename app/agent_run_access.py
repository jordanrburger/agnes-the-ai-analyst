from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.repositories import agent_runs_repo, chat_session_repo, users_repo

STARTERLESS_KINDS = frozenset({"schedule", "webhook"})
ONE_SHOT_KINDS = frozenset({"manual", "schedule", "webhook"})

BASIS_STARTER = "starter"
BASIS_OWNER = "owner"
BASIS_ADMIN = "admin"


@dataclass(frozen=True)
class RunProvenance:
    session: Any | None
    principal_id: str | None
    starter_id: str | None
    owner_id: str
    trigger_kind: str

    @property
    def clear(self) -> bool:
        if self.principal_id is None:
            return False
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
    )


def transcript_basis(provenance: RunProvenance, caller_id: str, caller_is_admin: bool) -> str | None:
    if provenance.clear and caller_id == provenance.starter_id == provenance.principal_id:
        return BASIS_STARTER
    if provenance.clear and caller_id == provenance.owner_id == provenance.principal_id:
        return BASIS_OWNER
    if caller_is_admin:
        return BASIS_ADMIN
    return None


def started_and_ran_as(
    run: dict[str, Any], agent: dict[str, Any], caller_id: str, cache: dict[str, str | None]
) -> bool:
    if not run.get("triggered_by_user_id") or run["triggered_by_user_id"] != caller_id:
        return False
    if not run.get("session_id"):
        return True
    return run_provenance(run, agent, cache).principal_id == caller_id


def transcript_scope(run: dict[str, Any], session: Any | None) -> str:
    if run.get("turn_id"):
        return "turn"
    surface = getattr(getattr(session, "surface", None), "value", getattr(session, "surface", None))
    if (
        session is not None
        and run.get("trigger_kind") in ONE_SHOT_KINDS
        and surface == "api"
        and agent_runs_repo().count_for_session(run["session_id"]) == 1
    ):
        return "session"
    return "unavailable"


def transcript_history(provenance: RunProvenance, scope: str) -> str:
    if provenance.session is None:
        return "missing"
    if scope == "unavailable" or not provenance.clear:
        return "ambiguous"
    return "exact"
