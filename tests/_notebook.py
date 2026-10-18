from __future__ import annotations

from typing import Any

from src.corporate_memory.scope import MemoryReader


def _agent(agent: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(agent, dict):
        return agent
    from src.repositories import agents_repo

    row = agents_repo().get_by_id(agent)
    assert row is not None, f"no agent {agent}"
    return row


def reader_of(agent: dict[str, Any] | str) -> MemoryReader:
    row = _agent(agent)
    if row.get("is_default"):
        return MemoryReader.notebook_of_user(str(row["owner_user_id"]))
    return MemoryReader.notebook_of_agent(str(row["id"]))


def scope_of(agent: dict[str, Any] | str, writer: str | None = None, *, shared: bool = False) -> str:
    row = _agent(agent)
    if row.get("is_default"):
        return f"user:{row['owner_user_id']}"
    if shared:
        return f"agent:{row['id']}"
    return f"agent:{row['id']}/user:{writer or row['owner_user_id']}"


def add_note(
    agent: dict[str, Any] | str,
    id: str,
    content: str = "note",
    *,
    status: str = "pending",
    written_by: str | None = None,
    shared: bool = False,
    **fields: Any,
) -> str:
    from src.repositories import memory_notes_repo

    row = _agent(agent)
    writer = written_by or str(row["owner_user_id"])
    memory_notes_repo().create(
        id=id,
        scope=scope_of(row, writer, shared=shared),
        content=content,
        status=status,
        created_by=writer,
        reader=reader_of(row),
        **fields,
    )
    return id


def note(agent: dict[str, Any] | str, id: str) -> dict[str, Any] | None:
    from src.repositories import memory_notes_repo

    return memory_notes_repo().get(id, reader=reader_of(agent))


def notes(agent: dict[str, Any] | str, status: str | None = None) -> list[dict[str, Any]]:
    from src.repositories import memory_notes_repo

    return memory_notes_repo().list(reader=reader_of(agent), status=status)


def stored_note(id: str) -> dict[str, Any] | None:
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import memory_notes_repo

    with get_engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT scope_kind, scope_user_id, scope_agent_id FROM memory_items WHERE id = :id"), {"id": id}
        ).first()
    if row is None:
        return None
    if row.scope_kind == "user":
        reader = MemoryReader.notebook_of_user(row.scope_user_id)
    else:
        reader = MemoryReader.notebook_of_agent(row.scope_agent_id)
    return memory_notes_repo().get(id, reader=reader)
