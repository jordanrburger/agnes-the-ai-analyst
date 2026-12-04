from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible, visible_sql, with_run
from src.models.memory_signals import MemorySignalPlacement
from src.repositories.memory_open_questions_pg import question_key_sql
from src.repositories.improvement_proposals_pg import NORMALIZED_SQL
from src.repositories.session_taxonomy_pg import not_private_sql, session_content_visible_sql

PLACES = ("definition", "brief", "question", "drop", "data_request")
SUBJECT_KINDS = ("existing_table", "new_table", "access", "document")
MAX_SORT_ATTEMPTS = 3
UNSORTED_REASONS = tuple(f"unsorted {n}" for n in range(1, MAX_SORT_ATTEMPTS + 1))


class MemorySignalPlacementsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = MemorySignalPlacement.__table__

    def place(
        self,
        signal_id: str,
        *,
        place: str,
        subject_kind: str | None,
        subject: str | None,
        scope: str | None,
        states_rule: bool,
        reason: str,
        proposal_id: str | None = None,
        conn: Connection | None = None,
    ) -> bool:
        values = {
            "place": place,
            "subject_kind": subject_kind,
            "subject": subject,
            "scope": scope,
            "states_rule": states_rule,
            "reason": reason,
            "proposal_id": proposal_id,
        }
        stmt = (
            pg_insert(self._t)
            .values(signal_id=signal_id, **values)
            .on_conflict_do_update(
                index_elements=["signal_id"],
                set_={**values, "placed_at": sa.func.now()},
                where=sa.and_(self._t.c.place == "question", self._t.c.reason.in_(UNSORTED_REASONS)),
            )
            .returning(self._t.c.signal_id)
        )
        if conn is not None:
            return conn.execute(stmt).first() is not None
        with self._engine.begin() as own:
            return own.execute(stmt).first() is not None

    def overwrite(
        self,
        signal_id: str,
        *,
        place: str,
        subject_kind: str | None,
        subject: str | None,
        scope: str | None,
        states_rule: bool,
        reason: str,
        proposal_id: str | None,
        conn: Connection,
    ) -> None:
        values = {
            "place": place,
            "subject_kind": subject_kind,
            "subject": subject,
            "scope": scope,
            "states_rule": states_rule,
            "reason": reason,
            "proposal_id": proposal_id,
        }
        conn.execute(
            pg_insert(self._t)
            .values(signal_id=signal_id, **values)
            .on_conflict_do_update(index_elements=["signal_id"], set_={**values, "placed_at": sa.func.now()})
        )

    def note_unsorted(self, signal_ids: Sequence[str]) -> None:
        if not signal_ids:
            return
        reason = self._t.c.reason
        following = sa.case(dict(zip(UNSORTED_REASONS, UNSORTED_REASONS[1:])), value=reason, else_=UNSORTED_REASONS[-1])
        stmt = pg_insert(MemorySignalPlacement).values(
            [{"signal_id": signal_id, "place": "question", "reason": UNSORTED_REASONS[0]} for signal_id in signal_ids]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["signal_id"],
            set_={"reason": following},
            where=sa.and_(self._t.c.place == "question", reason.in_(UNSORTED_REASONS[:-1])),
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def placed(self, signal_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not signal_ids:
            return {}
        stmt = sa.select(self._t).where(self._t.c.signal_id.in_(list(signal_ids)), visible(self._t))
        with self._engine.connect() as conn:
            return {row["signal_id"]: dict(row) for row in conn.execute(stmt).mappings()}

    def gap_evidence(self, proposal_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        if not proposal_ids:
            return {}
        stmt = sa.text(
            "SELECT e.proposal_id, e.id AS evidence_id, e.evidence_kind, e.source AS evidence_source, "
            "e.thread_id AS evidence_thread_id, "
            "e.user_id AS evidence_user_id, e.statement AS evidence_statement, ms.id, ms.source, ms.thread_id, "
            "ms.signal_ordinal, ms.conversation_end, ms.user_id, ms.signal_kind, ms.subject, ms.statement, "
            "ms.evidence_quote, ms.audience_hint, ms.entities, ms.origin, ms.confirmed_by_user, ms.approved_upstream, "
            "ms.agent_id FROM improvement_proposal_evidence e LEFT JOIN LATERAL (SELECT m.* FROM memory_signals m "
            f"WHERE {visible_sql('m')} AND m.source = e.source AND m.thread_id = e.thread_id "
            f"AND {NORMALIZED_SQL.format('m.statement')} = {NORMALIZED_SQL.format('e.statement')} "
            "AND m.withdrawn_at IS NULL AND m.owner_user_id IS NULL "
            "ORDER BY m.prompt_version DESC, m.signal_ordinal, m.id LIMIT 1) ms ON TRUE "
            f"WHERE e.proposal_id = ANY(:ids) AND {visible_sql('e')} AND e.withdrawn_at IS NULL "
            f"AND {not_private_sql('e')} AND {session_content_visible_sql('e')} "
            "ORDER BY e.proposal_id, e.created_at, e.id"
        )
        found: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt, with_run({"ids": list(proposal_ids)})).mappings():
                found.setdefault(str(row["proposal_id"]), []).append(dict(row))
        return found

    def unplaced_questions(self, prompt_version: int) -> list[dict[str, Any]]:
        stmt = sa.text(
            "SELECT ms.id, ms.source, ms.thread_id, ms.signal_ordinal, ms.conversation_end, ms.user_id, "
            "ms.signal_kind, ms.subject, ms.statement, ms.audience_hint, ms.entities, ms.origin, "
            f"{question_key_sql('ms.subject')} AS k FROM memory_signals ms "
            f"WHERE {visible_sql('ms')} AND ms.signal_kind = 'knowledge_missing' AND ms.origin = 'session_analysis' "
            "AND ms.mirrored_from IS NULL "
            "AND ms.withdrawn_at IS NULL AND ms.owner_user_id IS NULL AND ms.prompt_version <= :pv "
            "AND ms.prompt_version = coalesce((SELECT max(c.prompt_version) FROM memory_signal_captures c "
            f"WHERE {visible_sql('c')} AND c.source = ms.source AND c.thread_id = ms.thread_id "
            "AND c.status = 'complete' "
            "AND c.prompt_version <= :pv), ms.prompt_version) "
            f"AND NOT EXISTS (SELECT 1 FROM memory_signal_placements p WHERE {visible_sql('p')} "
            "AND p.signal_id = ms.id AND NOT (p.place = 'question' AND p.reason = ANY(:retry))) "
            f"AND {not_private_sql('ms')} "
            "ORDER BY ms.created_at, ms.id"
        )
        params = {"pv": prompt_version, "retry": list(UNSORTED_REASONS[:-1])}
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, with_run(params)).mappings()]

    def set_proposal(self, signal_id: str, proposal_id: str, conn: Connection | None = None) -> None:
        stmt = sa.update(self._t).where(self._t.c.signal_id == signal_id).values(proposal_id=proposal_id)
        if conn is not None:
            conn.execute(stmt)
            return
        with self._engine.begin() as own:
            own.execute(stmt)

    def open_definitions(self) -> list[dict[str, Any]]:
        stmt = sa.text(
            "SELECT p.signal_id, p.place, p.subject_kind, p.subject AS placement_subject, p.scope, p.states_rule, "
            "p.reason, p.proposal_id, p.topic_id, p.settled_at, p.placed_at, "
            "ms.subject, ms.statement, ms.user_id, ms.source, ms.thread_id "
            "FROM memory_signal_placements p JOIN memory_signals ms ON ms.id = p.signal_id "
            f"WHERE {visible_sql('p')} AND {visible_sql('ms')} AND p.place = 'definition' AND p.settled_at IS NULL "
            "AND ms.withdrawn_at IS NULL AND ms.owner_user_id IS NULL "
            "AND ms.origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline') "
            f"AND {not_private_sql('ms')} "
            "ORDER BY p.placed_at, p.signal_id"
        )
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, with_run()).mappings()]

    def set_topic(self, signal_ids: Sequence[str], topic_id: str | None) -> None:
        if not signal_ids:
            return
        stmt = sa.update(self._t).where(self._t.c.signal_id.in_(list(signal_ids))).values(topic_id=topic_id)
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def settle(self, signal_ids: Sequence[str]) -> int:
        if not signal_ids:
            return 0
        stmt = (
            sa.update(self._t)
            .where(self._t.c.signal_id.in_(list(signal_ids)), self._t.c.settled_at.is_(None))
            .values(settled_at=sa.func.now())
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount
