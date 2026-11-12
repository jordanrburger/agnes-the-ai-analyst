from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import sqlalchemy as sa

REVISION_SOURCES: tuple[str, ...] = ("manual", "proposal", "rollback", "import")


@dataclass(frozen=True)
class RevisionMeta:
    source: str = "manual"
    by: str | None = None
    proposal_id: str | None = None
    restored_from_id: str | None = None

    def __post_init__(self) -> None:
        if self.source not in REVISION_SOURCES:
            raise ValueError(f"unknown instruction revision source: {self.source!r}")


def _latest_on(conn: Any, agent_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT id, text FROM agent_instruction_revisions WHERE agent_id = :agent_id "
                "ORDER BY created_at DESC, id DESC LIMIT 1"
            ),
            {"agent_id": agent_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _insert_on(conn: Any, agent_id: str, previous_revision_id: str | None, text: str, meta: RevisionMeta) -> dict:
    row = {
        "id": str(uuid4()),
        "agent_id": agent_id,
        "previous_revision_id": previous_revision_id,
        "text": text,
        "source": meta.source,
        "proposal_id": meta.proposal_id,
        "restored_from_id": meta.restored_from_id,
        "created_by": meta.by,
    }
    conn.execute(
        sa.text(
            "INSERT INTO agent_instruction_revisions "
            "(id, agent_id, previous_revision_id, text, source, proposal_id, restored_from_id, created_by, created_at) "
            "VALUES (:id, :agent_id, :previous_revision_id, :text, :source, :proposal_id, :restored_from_id, "
            ":created_by, clock_timestamp())"
        ),
        row,
    )
    return row


def record_revision_on(
    conn: Any, agent_id: str, old_text: str | None, new_text: str | None, meta: RevisionMeta | None
) -> dict | None:
    old = old_text or ""
    new = new_text or ""
    latest = _latest_on(conn, agent_id)
    if old == new and (latest is not None or not new.strip()):
        return None
    previous_id = latest["id"] if latest else None
    if (latest is None and old.strip()) or (latest is not None and latest["text"] != old):
        previous_id = _insert_on(conn, agent_id, previous_id, old, RevisionMeta(source="import"))["id"]
    if old == new:
        return None
    return _insert_on(conn, agent_id, previous_id, new, meta or RevisionMeta())


def audit_revision(revision: dict | None) -> None:
    if not revision:
        return
    from src.audit_helpers import log_safe

    log_safe(
        user_id=revision["created_by"],
        action="agent.instructions.revise",
        resource=f"agent:{revision['agent_id']}",
        params={
            "revision_id": revision["id"],
            "source": revision["source"],
            "proposal_id": revision["proposal_id"],
            "restored_from_id": revision["restored_from_id"],
            "chars": len(revision["text"]),
        },
    )
