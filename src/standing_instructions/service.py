from __future__ import annotations

from typing import Any

from src.standing_instructions import settings
from src.standing_instructions.legacy import sync_personal_agent_rules

MAX_ONE_CHARS = 1000

STATUS_BY_CODE = {
    "instruction_not_found": 404,
    "revision_not_found": 404,
    "too_many_instructions": 409,
    "instructions_too_long": 409,
    "undo_superseded": 409,
    "revision_superseded": 409,
    "invalid_source": 422,
    "already_undone": 409,
    "instruction_empty": 422,
    "instruction_too_long": 422,
    "only_the_agent_owner_shares": 403,
}


class InstructionRefused(Exception):
    def __init__(self, code: str, status: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status or STATUS_BY_CODE.get(code, 400)


def clean_text(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        raise InstructionRefused("instruction_empty")
    if len(text) > MAX_ONE_CHARS:
        raise InstructionRefused("instruction_too_long")
    return text


def _repo():
    from src.repositories import standing_instructions_repo

    return standing_instructions_repo()


def _run(call, *args, **kwargs):
    from src.repositories.standing_instructions_pg import InstructionRefusal

    try:
        return call(*args, **kwargs)
    except InstructionRefusal as exc:
        raise InstructionRefused(exc.code) from exc


def limits() -> dict[str, int]:
    return {"max_count": settings.max_count(), "max_chars": settings.max_chars()}


def item_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "text": row["text"],
        "revision_id": row["current_revision_id"],
        "source": row["source"],
        "shared": bool(row["shared"]),
        "shared_outdated": bool(row["shared_outdated"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_for(agent_id: str, person_user_id: str) -> list[dict[str, Any]]:
    sync_personal_agent_rules(agent_id, person_user_id)
    return [item_view(row) for row in _repo().list_active(agent_id, person_user_id)]


def is_agent_owner(agent_id: str, person_user_id: str) -> bool:
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    return bool(agent and str(agent.get("owner_user_id") or "") == str(person_user_id))


def add(
    agent_id: str,
    person_user_id: str,
    text: str,
    *,
    source: str,
    source_session_id: str | None = None,
    source_message_id: str | None = None,
    span: tuple[int, int] | None = None,
) -> dict[str, Any]:
    sync_personal_agent_rules(agent_id, person_user_id)
    row = _run(
        _repo().add,
        agent_id=agent_id,
        person_user_id=person_user_id,
        text=clean_text(text),
        source=source,
        created_by_user_id=person_user_id,
        max_count=settings.max_count(),
        max_chars=settings.max_chars(),
        source_session_id=source_session_id,
        source_message_id=source_message_id,
        span_start=span[0] if span else None,
        span_end=span[1] if span else None,
    )
    return {**item_view(row), "action": "add"}


def verify_chat_source(agent_id: str, person_user_id: str, session_id: str | None, message_id: str | None) -> None:
    if session_id is None and message_id is None:
        return
    if not session_id or not message_id:
        raise InstructionRefused("invalid_source")
    from src.repositories import chat_message_repo, chat_session_repo
    from src.standing_instructions import resolver

    session = chat_session_repo().get_session(session_id)
    if (
        session is None
        or str(getattr(session, "agent_id", "") or "") != str(agent_id)
        or resolver.person_id_for(session) != str(person_user_id)
        or not chat_message_repo().has_message(session_id, message_id, sender_email=session.user_email)
    ):
        raise InstructionRefused("invalid_source")


def edit(
    agent_id: str,
    person_user_id: str,
    instruction_id: str,
    text: str,
    *,
    source: str,
    source_session_id: str | None = None,
    source_message_id: str | None = None,
    span: tuple[int, int] | None = None,
    expected_revision_id: str | None = None,
) -> dict[str, Any]:
    sync_personal_agent_rules(agent_id, person_user_id)
    row = _run(
        _repo().update,
        expected_revision_id=expected_revision_id,
        agent_id=agent_id,
        person_user_id=person_user_id,
        instruction_id=instruction_id,
        text=clean_text(text),
        source=source,
        created_by_user_id=person_user_id,
        max_count=settings.max_count(),
        max_chars=settings.max_chars(),
        source_session_id=source_session_id,
        source_message_id=source_message_id,
        span_start=span[0] if span else None,
        span_end=span[1] if span else None,
    )
    return {**item_view(row), "action": "update", "changed": row["revision_id"] is not None}


def remove(
    agent_id: str,
    person_user_id: str,
    instruction_id: str,
    *,
    source: str,
    source_session_id: str | None = None,
    source_message_id: str | None = None,
    span: tuple[int, int] | None = None,
) -> dict[str, Any]:
    sync_personal_agent_rules(agent_id, person_user_id)
    result = _run(
        _repo().remove,
        agent_id=agent_id,
        person_user_id=person_user_id,
        instruction_id=instruction_id,
        source=source,
        created_by_user_id=person_user_id,
        source_session_id=source_session_id,
        source_message_id=source_message_id,
        span_start=span[0] if span else None,
        span_end=span[1] if span else None,
    )
    return {**result, "action": "remove"}


def undo(agent_id: str, person_user_id: str, revision_id: str) -> dict[str, Any]:
    row = _run(
        _repo().undo,
        agent_id=agent_id,
        person_user_id=person_user_id,
        revision_id=revision_id,
        max_count=settings.max_count(),
        max_chars=settings.max_chars(),
    )
    return {"instruction_id": row["id"], "status": row["status"], "text": row["text"]}


def set_sharing(agent_id: str, person_user_id: str, instruction_id: str, *, shared: bool) -> dict[str, Any]:
    if not is_agent_owner(agent_id, person_user_id):
        raise InstructionRefused("only_the_agent_owner_shares")
    row = _run(
        _repo().set_sharing,
        agent_id=agent_id,
        person_user_id=person_user_id,
        instruction_id=instruction_id,
        shared=shared,
    )
    return item_view(row)
