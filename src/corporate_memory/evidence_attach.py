from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext

from sqlalchemy.engine import Connection

from src.audit_helpers import log_safe
from src.repositories import improvement_proposals_repo, memory_items_repo

GAVE_WAY_REASON = "a later capture of the same conversation backs this proposal"


def _gave_way_audit(proposal_id: str, rows: Sequence[dict]) -> None:
    by_thread: dict[tuple[str, str], int] = {}
    for row in rows:
        thread = (str(row["source"]), str(row["thread_id"]))
        by_thread[thread] = by_thread.get(thread, 0) + 1
    for (source, thread_id), count in sorted(by_thread.items()):
        log_safe(
            user_id=None,
            action="memory.evidence_superseded",
            resource=f"improvement_proposal:{proposal_id}",
            params={
                "source": source,
                "thread_id": thread_id,
                "withdrawn": count,
                "repointed": 0,
                "reason": GAVE_WAY_REASON,
            },
            result="success",
            client_kind="system",
        )


def add_evidence_in(proposal_id: str, evidence: Sequence[dict], *, conn: Connection) -> tuple[int, list[dict]]:
    proposals = improvement_proposals_repo()
    added = proposals.add_evidence(proposal_id, evidence, conn=conn)
    return added, list(proposals.give_way_kept_evidence(proposal_id, evidence, conn=conn))


def announce_gave_way(proposal_id: str, gave_way: Sequence[dict]) -> None:
    if gave_way:
        _gave_way_audit(proposal_id, gave_way)


def attach_evidence(proposal_id: str, evidence: Sequence[dict], *, conn: Connection | None = None) -> int:
    with nullcontext(conn) if conn is not None else memory_items_repo().transaction() as c:
        added, gave_way = add_evidence_in(proposal_id, evidence, conn=c)
    announce_gave_way(proposal_id, gave_way)
    return added
