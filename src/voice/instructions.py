from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

MAX_INSTRUCTION_CHARS = 40_000

INSTRUCTIONS_UNAVAILABLE_PERSONA = (
    "This agent's instructions are unavailable right now. Tell the user that and do nothing else."
)

ACCESS_DENIED_MESSAGE = "You do not have access to this agent's instructions."

UNAVAILABLE_MESSAGES = {
    "instructions_unavailable": "This agent's instructions are unavailable right now.",
    "instructions_too_long": "This agent's instructions are too long.",
}

_WARNINGS = {
    "instructions_unavailable": (
        "The instruction artifact was deleted or this agent can no longer read it. "
        "Calls and chats with this agent are refused until the binding is fixed."
    ),
    "instructions_too_long": (
        f"The instruction artifact is longer than {MAX_INSTRUCTION_CHARS} characters. "
        "Calls and chats with this agent are refused until it is shortened."
    ),
}


@dataclass(frozen=True)
class ResolvedInstructions:
    text: str
    artifact_id: str | None
    version: int | None
    sha256: str | None


class InstructionsUnavailable(Exception):
    def __init__(self, code: str = "instructions_unavailable") -> None:
        super().__init__(code)
        self.code = code

    @property
    def message(self) -> str:
        return UNAVAILABLE_MESSAGES.get(self.code, UNAVAILABLE_MESSAGES["instructions_unavailable"])


class InstructionAccessDenied(Exception):
    def __init__(self) -> None:
        super().__init__(ACCESS_DENIED_MESSAGE)
        self.code = "instructions_not_accessible"


def _binding(agent_id: str) -> dict[str, Any]:
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        return agent_prompt_bindings_repo().get(agent_id)
    except RequiresPostgresBackend:
        return {"source_mode": "editor", "artifact_id": None}


def bound_artifact_id(agent_row: dict) -> str | None:
    agent_id = agent_row.get("id")
    if not agent_id:
        return None
    meta = _binding(str(agent_id))
    if meta.get("source_mode") != "artifact":
        return None
    return meta.get("artifact_id") or ""


def _load_artifact(artifact_id: str) -> dict | None:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(artifact_id)


def _with_admin_flag(user: dict) -> dict:
    if "is_admin" in user:
        return user
    from app.auth.access import is_user_admin

    return {**user, "is_admin": bool(is_user_admin(user["id"]))}


def _agent_reader(agent_row: dict) -> Any:
    from src.agent_scope_intersection import agent_is_passthrough, resolve_agent_authority
    from src.repositories import users_repo

    owner = users_repo().get_by_id(agent_row["owner_user_id"]) if agent_row.get("owner_user_id") else None
    if owner is None:
        return None
    if agent_is_passthrough(agent_row):
        return _with_admin_flag(dict(owner))
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="",
        agent_id=str(agent_row["id"]),
        owner_user_id=str(owner["id"]),
        owner_email=str(owner.get("email") or ""),
        intersection=resolve_agent_authority(str(agent_row["id"])),
    )


def agent_read_level_for(agent_row: dict, artifact: dict) -> str | None:
    from app.artifacts.access import effective_level

    reader = _agent_reader(agent_row)
    if reader is None:
        return None
    return effective_level(reader, artifact)


def _read_as_agent(agent_row: dict, artifact: dict | None) -> ResolvedInstructions:
    from app.artifacts.access import artifacts_enabled, at_least
    from src.artifacts.agent_access import read_content
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import service

    if artifact is None or artifact.get("status") == "trashed" or not artifacts_enabled():
        raise InstructionsUnavailable("instructions_unavailable")
    level = agent_read_level_for(agent_row, artifact)
    if not at_least(level, "read"):
        raise InstructionsUnavailable("instructions_unavailable")
    try:
        page = read_content(service(), artifact, level or "none", version=None, limit=MAX_INSTRUCTION_CHARS + 1)
    except ArtifactError as exc:
        raise InstructionsUnavailable("instructions_unavailable") from exc
    if page["total_chars"] > MAX_INSTRUCTION_CHARS:
        raise InstructionsUnavailable("instructions_too_long")
    return ResolvedInstructions(
        text=page["content"],
        artifact_id=str(artifact["id"]),
        version=int(page["version"]),
        sha256=str(page["sha256"]),
    )


def check_bindable(agent_row: dict, artifact: dict) -> ResolvedInstructions:
    return _read_as_agent(agent_row, artifact)


def resolve_agent_instructions(agent_row: dict) -> ResolvedInstructions:
    artifact_id = bound_artifact_id(agent_row)
    if artifact_id is None:
        from src.initial_workspace import resolve_agent_prompt

        text = resolve_agent_prompt(agent_row) or agent_row.get("system_prompt") or ""
        return ResolvedInstructions(text=text, artifact_id=None, version=None, sha256=None)
    if not artifact_id:
        raise InstructionsUnavailable("instructions_unavailable")
    try:
        artifact = _load_artifact(artifact_id)
    except Exception as exc:
        logger.exception("instruction artifact %s could not be loaded", artifact_id)
        raise InstructionsUnavailable("instructions_unavailable") from exc
    return _read_as_agent(agent_row, artifact)


def assert_caller_may_use(user: dict, agent_row: dict) -> None:
    from app.artifacts.access import at_least, effective_level

    artifact_id = bound_artifact_id(agent_row)
    if artifact_id is None:
        return
    artifact = _load_artifact(artifact_id) if artifact_id else None
    if artifact is None:
        raise InstructionAccessDenied()
    if not at_least(effective_level(_with_admin_flag(user), artifact), "read"):
        raise InstructionAccessDenied()


def assert_email_may_use(user_email: str, agent_id: str) -> None:
    from src.repositories import agents_repo, users_repo

    agent_row = agents_repo().get_by_id(agent_id)
    if not agent_row:
        return
    if bound_artifact_id(agent_row) is None:
        return
    user = users_repo().get_by_email(user_email)
    if user is None:
        raise InstructionAccessDenied()
    assert_caller_may_use(dict(user), agent_row)
    resolve_agent_instructions(agent_row)


def instruction_editors(artifact: dict) -> list[dict]:
    from src.repositories import artifacts_repo, user_groups_repo, users_repo

    editors: list[dict] = []
    owner_id = artifact.get("owner_user_id")
    if owner_id:
        owner = users_repo().get_by_id(owner_id) or {}
        editors.append({"kind": "user", "id": owner_id, "name": owner.get("name") or owner.get("email") or owner_id})
    repo = artifacts_repo()
    for grant in repo.user_grants_for(artifact["id"]):
        if grant.get("level") == "manage" and grant.get("user_id") != owner_id:
            editors.append(
                {"kind": "user", "id": grant["user_id"], "name": grant.get("name") or grant.get("email") or ""}
            )
    for grant in repo.grants_for(artifact["id"]):
        if grant.get("level") == "manage":
            group = user_groups_repo().get(grant["group_id"]) or {}
            editors.append({"kind": "group", "id": grant["group_id"], "name": group.get("name") or grant["group_id"]})
    return editors


def instruction_artifact_status(agent_row: dict, viewer: dict) -> dict[str, Any]:
    from app.artifacts.access import at_least, effective_level

    artifact_id = bound_artifact_id(agent_row)
    status: dict[str, Any] = {
        "source_mode": _binding(str(agent_row["id"])).get("source_mode") or "editor",
        "artifact_id": artifact_id or None,
        "title": None,
        "editors": [],
        "warning": None,
    }
    if artifact_id is None:
        return status
    artifact = _load_artifact(artifact_id) if artifact_id else None
    if artifact is not None and at_least(effective_level(_with_admin_flag(viewer), artifact), "read"):
        status["title"] = artifact.get("title")
        status["editors"] = instruction_editors(artifact)
    try:
        _read_as_agent(agent_row, artifact)
    except InstructionsUnavailable as exc:
        status["warning"] = _WARNINGS.get(exc.code, _WARNINGS["instructions_unavailable"])
    return status
