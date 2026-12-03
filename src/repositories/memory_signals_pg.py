from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible, visible_sql, with_run
from src.instance_mirror.gate import own_clause, own_sql, own_thread_clause
from src.models.memory_signals import MemorySignal, MemorySignalCapture, MemorySignalPlacement
from src.corporate_memory.scope import MemoryReader

CAPTURE_COMPLETE = "complete"
CAPTURE_PENDING = "pending"
CAPTURE_ABANDONED = "abandoned"
_CHUNK = 500
ORIGIN_SESSION_ANALYSIS = "session_analysis"
ORIGIN_EXPLICIT_CAPTURE = "explicit_capture"
ORIGIN_EXTERNAL_KB = "external_kb"
ORIGIN_OPEN_QUESTION = "open_question"
ORIGIN_ITEM_REPORT = "item_report"
ITEM_REPORT_SOURCE = "memory_item"
ARTIFACT_COMMENT_SOURCE = "artifact_comment"
NOTE_THREAD_PREFIX = "note:"
KAI_MEMORY_SOURCE = "keboola_kai_memory"
DIRECT_PROMPT_VERSION = 0
EXPLICIT_SIGNAL_KIND = "user_taught"
ORIGIN_PERSONAL_CAPTURE = "personal_capture"
ORIGIN_PERSONAL_DECLINE = "personal_decline"
ORIGIN_AGENT_CAPTURE = "agent_capture"
ORIGIN_AGENT_DECLINE = "agent_decline"
ROUTED_ORIGINS = frozenset({ORIGIN_PERSONAL_CAPTURE, ORIGIN_PERSONAL_DECLINE, ORIGIN_AGENT_CAPTURE, ORIGIN_AGENT_DECLINE})
KNOWLEDGE_MISSING_KIND = "knowledge_missing"
_CONFLICT_KEYS = {
    ORIGIN_EXPLICIT_CAPTURE: (("source", "thread_id", "turn_id", "capture_id"), "origin = 'explicit_capture'"),
    ORIGIN_EXTERNAL_KB: (("source", "source_ref", "external_id"), "origin = 'external_kb'"),
    ORIGIN_OPEN_QUESTION: (("source", "thread_id", "capture_id"), "origin = 'open_question'"),
    ORIGIN_ITEM_REPORT: (("source", "thread_id", "capture_id"), "origin = 'item_report'"),
    ORIGIN_PERSONAL_CAPTURE: (("owner_user_id", "source", "thread_id", "content_hash"), "origin = 'personal_capture'"),
    ORIGIN_PERSONAL_DECLINE: (("owner_user_id", "content_hash"), "origin = 'personal_decline'"),
    ORIGIN_AGENT_CAPTURE: (("agent_id", "source", "thread_id", "content_hash"), "origin = 'agent_capture'"),
    ORIGIN_AGENT_DECLINE: (("agent_id", "content_hash"), "origin = 'agent_decline'"),
}

_JSON_FIELDS = ("evidence_turn_ids", "entities", "pii_findings")


class DirectCapReached(Exception):
    pass


SupersededHook = Callable[[Connection, list[dict[str, Any]], list[dict[str, Any]]], None]


def signal_key(kind: Any, subject: Any) -> tuple[str, str]:
    return str(kind or ""), " ".join(str(subject or "").split()).lower()


CONSUMPTION_FIELDS = ("consumed_at", "consumed_by_proposal_id")


def _remark_key(kind: Any, subject: Any, statement: Any) -> tuple[str, str, str]:
    from src.repositories.improvement_proposals_pg import normalise_statement

    return (*signal_key(kind, subject), normalise_statement(statement))


def external_thread_id(source_ref: str, external_id: str) -> str:
    return f"{source_ref}/{external_id}"


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in _JSON_FIELDS:
        value = out.get(key)
        if isinstance(value, str):
            try:
                out[key] = json.loads(value)
            except (TypeError, ValueError):
                out[key] = []
        elif value is None:
            out[key] = []
    return out


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    return value if isinstance(value, list) else []


class MemorySignalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = MemorySignal.__table__
        self._captures = MemorySignalCapture.__table__
        self._placements = MemorySignalPlacement.__table__

    def _lock(self, conn: Connection, source: str, thread_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"memory_signals:{source}:{thread_id}"},
        )

    def _capture_state(self, conn: Connection, source: str, thread_id: str, prompt_version: int) -> Any:
        captures = self._captures
        return conn.execute(
            sa.select(captures.c.conversation_end, captures.c.status, captures.c.attempts).where(
                captures.c.source == source,
                captures.c.thread_id == thread_id,
                captures.c.prompt_version == prompt_version,
                visible(captures),
            )
        ).first()

    @staticmethod
    def _is_stale(state: Any, conversation_end: datetime | None) -> bool:
        if state is None or state.conversation_end is None:
            return False
        return conversation_end is None or conversation_end < state.conversation_end

    def _write_capture_state(
        self,
        conn: Connection,
        *,
        source: str,
        thread_id: str,
        prompt_version: int,
        conversation_end: datetime | None,
        status: str,
        attempts: int,
        knowledge_signals: list[dict[str, Any]] | None,
        reset_consumed: bool = False,
        consumed: bool = False,
    ) -> None:
        values = {
            "conversation_end": conversation_end,
            "status": status,
            "attempts": attempts,
            "knowledge_signals": knowledge_signals,
            "updated_at": sa.func.now(),
        }
        if consumed:
            values["consumed_end"] = conversation_end if conversation_end is not None else sa.func.now()
        elif reset_consumed:
            values["consumed_end"] = None
        stmt = pg_insert(self._captures).values(
            source=source, thread_id=thread_id, prompt_version=prompt_version, **values
        )
        conn.execute(
            stmt.on_conflict_do_update(constraint="pk_memory_signal_captures", set_=values)
        )

    def _predecessors(
        self,
        conn: Connection,
        *,
        source: str,
        thread_id: str,
        prompt_version: int,
        conversation_end: datetime | None,
        superseded: Any,
        same_version: bool = False,
    ) -> tuple[dict[tuple[str, str], dict[str, Any]], bool]:
        table, captures = self._table, self._captures
        below = prompt_version + 1 if same_version else prompt_version
        same_state = table.c.conversation_end.is_not_distinct_from(conversation_end)
        capture_consumed = sa.and_(
            captures.c.consumed_end.is_not(None),
            sa.or_(table.c.conversation_end.is_(None), captures.c.consumed_end >= table.c.conversation_end),
        )
        stmt = (
            sa.select(
                table.c.signal_kind,
                table.c.subject,
                table.c.created_at,
                table.c.consumed_at,
                table.c.consumed_by_proposal_id,
                capture_consumed.label("capture_consumed"),
                same_state.label("same_state"),
            )
            .select_from(
                table.outerjoin(
                    captures,
                    sa.and_(
                        captures.c.source == table.c.source,
                        captures.c.thread_id == table.c.thread_id,
                        captures.c.prompt_version == table.c.prompt_version,
                        visible(captures),
                    ),
                )
            )
            .where(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.origin == ORIGIN_SESSION_ANALYSIS,
                table.c.prompt_version < below,
                sa.or_(superseded, same_state),
                visible(table),
            )
            .order_by(table.c.prompt_version.desc(), table.c.signal_ordinal)
        )
        carried: dict[tuple[str, str], dict[str, Any]] = {}
        for row in conn.execute(stmt):
            match = carried.setdefault(signal_key(row.signal_kind, row.subject), {})
            if match.get("created_at") is None or row.created_at < match["created_at"]:
                match["created_at"] = row.created_at
            if not row.same_state or "consumed_at" in match:
                continue
            if row.consumed_at is not None or row.capture_consumed:
                match["consumed_at"] = row.consumed_at or sa.func.now()
                match["consumed_by_proposal_id"] = row.consumed_by_proposal_id
        previous_consumed = conn.execute(
            sa.select(sa.literal(True)).where(
                captures.c.source == source,
                captures.c.thread_id == thread_id,
                captures.c.prompt_version < below,
                captures.c.conversation_end.is_not_distinct_from(conversation_end),
                captures.c.consumed_end.is_not(None),
                sa.or_(captures.c.conversation_end.is_(None), captures.c.consumed_end >= captures.c.conversation_end),
                visible(captures),
            )
        ).first()
        return carried, previous_consumed is not None

    def _superseded(
        self,
        conn: Connection,
        *,
        source: str,
        thread_id: str,
        prompt_version: int,
        conversation_end: datetime | None,
        same_version: bool = False,
    ) -> list[dict[str, Any]]:
        if conversation_end is None:
            return []
        table = self._table
        below = prompt_version + 1 if same_version else prompt_version
        replaced = sa.or_(
            sa.and_(table.c.prompt_version < below, table.c.conversation_end == conversation_end),
            sa.and_(table.c.prompt_version <= prompt_version, table.c.conversation_end < conversation_end),
        )
        stmt = (
            sa.select(table)
            .where(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.origin == ORIGIN_SESSION_ANALYSIS,
                replaced,
                visible(table),
            )
            .order_by(table.c.prompt_version.desc(), table.c.signal_ordinal)
        )
        return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def _placed(
        self, conn: Connection, replaced: Any
    ) -> tuple[dict[tuple[str, str, str], dict[str, Any]], set[tuple[str, str]]]:
        table, placements = self._table, self._placements
        stmt = (
            sa.select(
                table.c.signal_kind.label("of_kind"),
                table.c.subject.label("of_subject"),
                table.c.statement.label("of_statement"),
                placements,
            )
            .select_from(placements.join(table, table.c.id == placements.c.signal_id))
            .where(replaced, visible(table), visible(placements))
            .order_by(
                table.c.prompt_version.desc(), table.c.conversation_end.desc().nulls_last(), table.c.signal_ordinal
            )
        )
        kept: dict[tuple[str, str, str], dict[str, Any]] = {}
        subjects: set[tuple[str, str]] = set()
        for row in conn.execute(stmt).mappings():
            values = {name: row[name] for name in placements.c.keys() if name != "signal_id"}
            kept.setdefault(_remark_key(row["of_kind"], row["of_subject"], row["of_statement"]), values)
            subjects.add(signal_key(row["of_kind"], row["of_subject"]))
        return kept, subjects

    def replace_for_conversation(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: list[dict[str, Any]],
        on_superseded: SupersededHook | None = None,
        knowledge_signals: list[dict[str, Any]] | None = None,
        agent_rows: Sequence[dict[str, Any]] = (),
        same_end_recapture: bool = False,
        reconcile_without_superseded: bool = False,
    ) -> bool:
        table = self._table
        older = table.c.prompt_version < prompt_version
        if conversation_end is not None:
            older = sa.and_(
                older, sa.or_(table.c.conversation_end.is_(None), table.c.conversation_end <= conversation_end)
            )
        else:
            older = sa.false()
        same_conversation = sa.and_(
            table.c.source == source,
            table.c.thread_id == thread_id,
            table.c.origin == ORIGIN_SESSION_ANALYSIS,
            sa.or_(table.c.prompt_version == prompt_version, older),
        )
        with self._engine.begin() as conn:
            self._lock(conn, source, thread_id)
            if self._is_stale(self._capture_state(conn, source, thread_id, prompt_version), conversation_end):
                return False
            carried, previous_consumed = self._predecessors(
                conn,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                superseded=older,
                same_version=same_end_recapture,
            )
            superseded = self._superseded(
                conn,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                same_version=same_end_recapture,
            )
            placed, placed_subjects = self._placed(conn, same_conversation)
            conn.execute(sa.delete(table).where(same_conversation))
            unconsumed = 0
            inserted: list[dict[str, Any]] = []
            for row in rows:
                subject = signal_key(row.get("signal_kind"), row.get("subject"))
                match = carried.get(subject, {})
                kept = placed.get(_remark_key(row.get("signal_kind"), row.get("subject"), row.get("statement")))
                if kept is None and subject in placed_subjects:
                    match = {name: value for name, value in match.items() if name not in CONSUMPTION_FIELDS}
                if match.get("consumed_at") is None:
                    unconsumed += 1
                values = {
                    "id": "msig_" + secrets.token_hex(8),
                    "source": source,
                    "thread_id": thread_id,
                    "prompt_version": prompt_version,
                    "conversation_end": conversation_end,
                    **row,
                    **match,
                }
                conn.execute(sa.insert(table).values(**values))
                inserted.append(values)
                if kept is not None:
                    conn.execute(sa.insert(MemorySignalPlacement).values(signal_id=values["id"], **kept))
            if on_superseded is not None and (superseded or reconcile_without_superseded):
                on_superseded(conn, superseded, inserted)
            self._insert_agent_rows(
                conn,
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                prompt_version=prompt_version,
                rows=agent_rows,
            )
            self._write_capture_state(
                conn,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                status=CAPTURE_COMPLETE,
                attempts=0,
                knowledge_signals=knowledge_signals,
                reset_consumed=True,
                consumed=previous_consumed and unconsumed == 0,
            )
        return True

    def _direct_values(self, **values: Any) -> dict[str, Any]:
        return {
            "id": "msig_" + secrets.token_hex(8),
            "signal_ordinal": 0,
            "prompt_version": DIRECT_PROMPT_VERSION,
            "signal_kind": EXPLICIT_SIGNAL_KIND,
            "evidence_quote": "",
            "evidence_turn_ids": [],
            "audience_hint": "org-wide",
            "entities": [],
            **values,
        }

    def _insert_direct(self, conn: Connection, values: dict[str, Any]) -> dict[str, Any] | None:
        columns, where = _CONFLICT_KEYS[values["origin"]]
        stmt = (
            pg_insert(self._table)
            .values(**values)
            .on_conflict_do_nothing(index_elements=list(columns), index_where=sa.text(where))
            .returning(*self._table.c)
        )
        row = conn.execute(stmt).first()
        return _decode(dict(row._mapping)) if row is not None else None

    def record_direct(
        self,
        *,
        origin: str,
        source: str,
        thread_id: str,
        user_id: str | None,
        subject: str,
        statement: str,
        pii_findings: list[str],
        confirmed_by_user: bool | None,
        turn_id: str | None = None,
        capture_id: str | None = None,
        conversation_end: datetime | None = None,
        signal_kind: str = EXPLICIT_SIGNAL_KIND,
        agent_id: str | None = None,
    ) -> dict[str, Any] | None:
        values = self._direct_values(
            origin=origin,
            signal_kind=signal_kind,
            source=source,
            thread_id=thread_id,
            user_id=user_id,
            subject=subject,
            statement=statement,
            pii_findings=pii_findings,
            confirmed_by_user=confirmed_by_user,
            turn_id=turn_id,
            capture_id=capture_id,
            conversation_end=conversation_end,
            agent_id=agent_id,
        )
        with self._engine.begin() as conn:
            return self._insert_direct(conn, values)

    def record_direct_capped(
        self, *, cap: int, since: datetime, per_source: bool = False, **fields: Any
    ) -> dict[str, Any] | None:
        values = self._direct_values(**fields)
        with self._engine.begin() as conn:
            self.hold_direct_cap(
                origin=values["origin"],
                user_id=values["user_id"],
                since=since,
                cap=cap,
                conn=conn,
                source=values["source"] if per_source else None,
            )
            return self._insert_direct(conn, values)

    def hold_direct_cap(
        self, *, origin: str, user_id: str, since: datetime, cap: int, conn: Connection, source: str | None = None
    ) -> None:
        table = self._table
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"direct-cap:{origin}:{user_id}"})
        counted = sa.select(sa.func.count()).where(
            table.c.origin == origin, table.c.user_id == user_id, table.c.created_at >= since, visible(table)
        )
        if source is not None:
            counted = counted.where(table.c.source == source)
        else:
            counted = counted.where(table.c.source != ARTIFACT_COMMENT_SOURCE)
        if int(conn.execute(counted).scalar() or 0) >= cap:
            raise DirectCapReached(origin)

    def suggest_note(
        self,
        *,
        note_id: str,
        owner_user_id: str,
        content: str | None,
        subject: str,
        statement: str,
        pii_findings: list[str],
        evidence_quote: str = "",
    ) -> dict[str, Any] | None:
        from src.repositories.memory_notes_pg import mark_suggested, pending_note_for_suggestion

        with self._engine.begin() as conn:
            note = pending_note_for_suggestion(conn, note_id, owner_user_id=owner_user_id)
            if note is None:
                return None
            signal = self._insert_direct(
                conn,
                self._direct_values(
                    origin=ORIGIN_EXPLICIT_CAPTURE,
                    source="chat",
                    thread_id=note.source_session_id or f"{NOTE_THREAD_PREFIX}{note.id}",
                    user_id=owner_user_id,
                    subject=subject,
                    statement=statement,
                    pii_findings=pii_findings,
                    confirmed_by_user=True,
                    turn_id=note.source_turn_id,
                    capture_id=note.id,
                    agent_id=note.agent_id,
                    evidence_quote=evidence_quote,
                ),
            )
            if signal is None:
                return None
            mark_suggested(conn, note_id, content=content)
            return signal

    def record_promotion(
        self,
        *,
        link_id: str,
        user_id: str,
        subject: str,
        statement: str,
        pii_findings: list[str],
        agent_id: str | None,
        conn: Connection,
    ) -> dict[str, Any]:
        from src.repositories.memory_item_links_pg import PROMOTION_SOURCE, promotion_thread

        signal = self._insert_direct(
            conn,
            self._direct_values(
                origin=ORIGIN_EXPLICIT_CAPTURE,
                source=PROMOTION_SOURCE,
                thread_id=promotion_thread(link_id),
                user_id=user_id,
                subject=subject,
                statement=statement,
                pii_findings=pii_findings,
                confirmed_by_user=True,
                capture_id=link_id,
                conversation_end=datetime.now(UTC),
                agent_id=agent_id,
            ),
        )
        if signal is None:
            raise ValueError("promotion_pending")
        return signal

    def lock_signal(self, signal_id: str, *, conn: Connection) -> bool:
        table = self._table
        stmt = sa.select(table.c.id).where(table.c.id == signal_id, visible(table)).with_for_update()
        return conn.execute(stmt).first() is not None

    def withdraw_signal(self, signal_id: str, *, conn: Connection) -> bool:
        table = self._table
        result = conn.execute(
            sa.update(table).where(table.c.id == signal_id, table.c.withdrawn_at.is_(None)).values(withdrawn_at=sa.func.now())
        )
        return result.rowcount > 0

    def withdraw_unconsumed(self, signal_ids: Sequence[str]) -> int:
        wanted = sorted({str(i) for i in signal_ids})
        if not wanted:
            return 0
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(table)
                .where(table.c.id.in_(wanted), table.c.withdrawn_at.is_(None), table.c.consumed_at.is_(None))
                .values(withdrawn_at=sa.func.now())
            )
        return int(result.rowcount or 0)

    def promotion_threads_of(self, user_id: str) -> list[tuple[str, str]]:
        from src.repositories.memory_item_links_pg import PROMOTION_SOURCE

        table = self._table
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(table.c.source, table.c.thread_id).where(
                    table.c.source == PROMOTION_SOURCE, table.c.user_id == user_id, visible(table)
                )
            ).all()
        return [(row.source, row.thread_id) for row in rows]

    def claim_direct(self, *, limit: int, lease_seconds: int, max_attempts: int) -> list[dict[str, Any]]:
        table = self._table
        now = sa.func.now()
        candidates = (
            sa.select(table.c.id)
            .where(
                table.c.origin != ORIGIN_SESSION_ANALYSIS,
                table.c.origin.notin_(ROUTED_ORIGINS),
                table.c.owner_user_id.is_(None),
                table.c.consumed_at.is_(None),
                table.c.withdrawn_at.is_(None),
                table.c.attempts < max_attempts,
                sa.or_(table.c.claimed_until.is_(None), table.c.claimed_until <= now),
                visible(table),
                own_clause(table, source=table.c.source, thread=table.c.thread_id),
            )
            .order_by(table.c.created_at, table.c.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            sa.update(table)
            .where(table.c.id.in_(candidates))
            .values(
                claimed_until=now + sa.func.make_interval(0, 0, 0, 0, 0, 0, lease_seconds),
                attempts=table.c.attempts + 1,
            )
            .returning(*table.c)
        )
        with self._engine.begin() as conn:
            rows = [_decode(dict(r._mapping)) for r in conn.execute(stmt)]
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]))

    def mark_direct_consumed(self, signal_id: str, *, claimed_until: datetime, proposal_id: str | None) -> bool:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(table)
                .where(table.c.id == signal_id, table.c.claimed_until == claimed_until)
                .values(consumed_at=sa.func.now(), consumed_by_proposal_id=proposal_id, claimed_until=None)
            )
        return result.rowcount > 0

    def statement_of(self, signal_id: str, *, reader: MemoryReader) -> str | None:
        reader.require_organisation()
        table = self._table
        with self._engine.connect() as conn:
            return conn.execute(
                sa.select(table.c.statement).where(
                    table.c.id == signal_id,
                    table.c.origin == ORIGIN_OPEN_QUESTION,
                    table.c.owner_user_id.is_(None),
                    table.c.agent_id.is_(None),
                    visible(table),
                )
            ).scalar()

    def release_direct(self, signal_id: str, *, claimed_until: datetime, refund: bool = False) -> int | None:
        table = self._table
        values: dict[str, Any] = {"claimed_until": None}
        if refund:
            values["attempts"] = sa.func.greatest(table.c.attempts - 1, 0)
        with self._engine.begin() as conn:
            return conn.execute(
                sa.update(table)
                .where(table.c.id == signal_id, table.c.claimed_until == claimed_until)
                .values(**values)
                .returning(table.c.attempts)
            ).scalar()

    def upsert_external(
        self,
        *,
        source: str,
        source_ref: str,
        external_id: str,
        statement: str,
        subject: str,
        pii_findings: list[str],
        conversation_end: datetime | None,
        approved_upstream: bool,
    ) -> str:
        table = self._table
        content_hash = hashlib.sha256(statement.encode("utf-8")).hexdigest()
        with self._engine.begin() as conn:
            self._lock(conn, source, external_thread_id(source_ref, external_id))
            current = conn.execute(
                sa.select(table.c.id, table.c.content_hash, table.c.approved_upstream, table.c.withdrawn_at)
                .where(
                    table.c.origin == ORIGIN_EXTERNAL_KB,
                    table.c.source == source,
                    table.c.source_ref == source_ref,
                    table.c.external_id == external_id,
                    visible(table),
                )
                .with_for_update()
            ).first()
            if current is None:
                self._insert_direct(
                    conn,
                    self._direct_values(
                        origin=ORIGIN_EXTERNAL_KB,
                        source=source,
                        thread_id=external_thread_id(source_ref, external_id),
                        source_ref=source_ref,
                        external_id=external_id,
                        user_id=None,
                        subject=subject,
                        statement=statement,
                        pii_findings=pii_findings,
                        confirmed_by_user=None,
                        approved_upstream=approved_upstream,
                        content_hash=content_hash,
                        conversation_end=conversation_end,
                    ),
                )
                return "created"
            if current.content_hash == content_hash:
                values: dict[str, Any] = {}
                if current.approved_upstream != approved_upstream:
                    values["approved_upstream"] = approved_upstream
                if current.withdrawn_at is not None:
                    values["withdrawn_at"] = None
                if values:
                    conn.execute(sa.update(table).where(table.c.id == current.id).values(**values))
                return "unchanged" if current.withdrawn_at is None else "restored"
            conn.execute(
                sa.update(table)
                .where(table.c.id == current.id)
                .values(
                    statement=statement,
                    subject=subject,
                    pii_findings=pii_findings,
                    conversation_end=conversation_end,
                    approved_upstream=approved_upstream,
                    content_hash=content_hash,
                    consumed_at=None,
                    consumed_by_proposal_id=None,
                    claimed_until=None,
                    attempts=0,
                    withdrawn_at=None,
                )
            )
            return "changed"

    def get_external(self, *, source: str, source_ref: str, external_id: str, reader: MemoryReader) -> dict[str, Any] | None:
        reader.require_organisation()
        table = self._table
        stmt = sa.select(*table.c).where(
            table.c.origin == ORIGIN_EXTERNAL_KB,
            table.c.source == source,
            table.c.source_ref == source_ref,
            table.c.external_id == external_id,
            visible(table),
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return None if row is None else _decode(dict(row._mapping))

    def external_ids(self, *, source: str, source_ref: str, reader: MemoryReader) -> set[str]:
        reader.require_organisation()
        table = self._table
        stmt = sa.select(table.c.external_id).where(
            table.c.origin == ORIGIN_EXTERNAL_KB,
            table.c.source == source,
            table.c.source_ref == source_ref,
            table.c.withdrawn_at.is_(None),
            visible(table),
        )
        with self._engine.connect() as conn:
            return {row[0] for row in conn.execute(stmt)}

    def withdrawn_external(self, *, source: str, source_ref: str, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        table = self._table
        stmt = (
            sa.select(*table.c)
            .where(
                table.c.origin == ORIGIN_EXTERNAL_KB,
                table.c.source == source,
                table.c.source_ref == source_ref,
                table.c.withdrawn_at.is_not(None),
                visible(table),
            )
            .order_by(table.c.external_id)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def withdraw_external(
        self, *, source: str, source_ref: str, external_ids: Collection[str]
    ) -> list[dict[str, Any]]:
        wanted = list(dict.fromkeys(external_ids))
        if not wanted:
            return []
        table = self._table
        withdrawn: list[dict[str, Any]] = []
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _CHUNK):
                stmt = (
                    sa.update(table)
                    .where(
                        table.c.origin == ORIGIN_EXTERNAL_KB,
                        table.c.source == source,
                        table.c.source_ref == source_ref,
                        table.c.external_id.in_(wanted[start : start + _CHUNK]),
                        table.c.withdrawn_at.is_(None),
                    )
                    .values(withdrawn_at=sa.func.now(), claimed_until=None)
                    .returning(*table.c)
                )
                withdrawn.extend(_decode(dict(r._mapping)) for r in conn.execute(stmt))
        return sorted(withdrawn, key=lambda r: r["external_id"])

    def count_direct_since(self, *, origin: str, user_id: str, since: datetime, reader: MemoryReader) -> int:
        reader.require_organisation()
        table = self._table
        stmt = sa.select(sa.func.count()).where(
            table.c.origin == origin,
            table.c.user_id == user_id,
            table.c.created_at >= since,
            table.c.source != ARTIFACT_COMMENT_SOURCE,
            visible(table),
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def record_incomplete(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        knowledge_signals: list[dict[str, Any]],
        max_attempts: int,
        count_attempt: bool = True,
    ) -> str | None:
        with self._engine.begin() as conn:
            self._lock(conn, source, thread_id)
            state = self._capture_state(conn, source, thread_id, prompt_version)
            if self._is_stale(state, conversation_end):
                return None
            if state is not None and state.status == CAPTURE_COMPLETE and state.conversation_end == conversation_end:
                return None
            retrying = (
                state is not None and state.status == CAPTURE_PENDING and state.conversation_end == conversation_end
            )
            attempts = (state.attempts if retrying else 0) + (1 if count_attempt else 0)
            status = CAPTURE_ABANDONED if attempts >= max_attempts else CAPTURE_PENDING
            self._write_capture_state(
                conn,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                status=status,
                attempts=attempts,
                knowledge_signals=knowledge_signals,
            )
        return status

    def pending_captures(
        self, *, source: str, prompt_version: int, thread_ids: Sequence[str],
        reader: MemoryReader,
    ) -> dict[str, tuple[datetime | None, list[dict[str, Any]]]]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(thread_id for thread_id in thread_ids if thread_id))
        if not wanted:
            return {}
        captures = self._captures
        found: dict[str, tuple[datetime | None, list[dict[str, Any]]]] = {}
        with self._engine.connect() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = sa.select(captures.c.thread_id, captures.c.conversation_end, captures.c.knowledge_signals).where(
                    captures.c.source == source,
                    captures.c.prompt_version == prompt_version,
                    captures.c.status == CAPTURE_PENDING,
                    captures.c.thread_id.in_(chunk),
                    visible(captures),
                )
                for row in conn.execute(stmt):
                    found[row.thread_id] = (row.conversation_end, _json_list(row.knowledge_signals))
        return found

    def captured_at_end(
        self, *, source: str, thread_id: str, prompt_version: int, conversation_end: datetime, reader: MemoryReader
    ) -> bool:
        reader.require_organisation()
        with self._engine.connect() as conn:
            state = self._capture_state(conn, source, thread_id, prompt_version)
        return state is not None and state.status == CAPTURE_COMPLETE and state.conversation_end == conversation_end

    def pending_captures_due(self, *, source: str, prompt_version: int, limit: int, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        captures = self._captures
        stmt = (
            sa.select(captures.c.thread_id, captures.c.conversation_end, captures.c.knowledge_signals)
            .where(
                captures.c.source == source,
                captures.c.prompt_version == prompt_version,
                captures.c.status == CAPTURE_PENDING,
                visible(captures),
                own_thread_clause(captures.c.source, captures.c.thread_id),
            )
            .order_by(captures.c.updated_at, captures.c.thread_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [
                {
                    "thread_id": row.thread_id,
                    "conversation_end": row.conversation_end,
                    "knowledge_signals": _json_list(row.knowledge_signals),
                }
                for row in conn.execute(stmt)
            ]

    def uncaptured_facets(
        self,
        *,
        source: str,
        prompt_version: int,
        limit: int,
        thread_ids: Sequence[str] | None = None,
        older_than: timedelta | None = None,
        facet_versions: Sequence[int] | None = None,
        reader: MemoryReader,
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        clauses = [
            "f.source = :source",
            "f.prompt_version = ANY(:facet_versions)",
            own_sql("f", source="f.source", thread="f.thread_id"),
            "(c.thread_id IS NULL OR c.conversation_end < f.conversation_end "
            "OR (c.conversation_end IS NULL AND f.conversation_end IS NOT NULL))",
            "json_typeof(f.knowledge_signals) = 'array'",
            "json_array_length(CASE WHEN json_typeof(f.knowledge_signals) = 'array' "
            "THEN f.knowledge_signals ELSE '[]'::json END) > 0",
        ]
        params: dict[str, Any] = {
            "source": source,
            "version": prompt_version,
            "facet_versions": list(facet_versions or (prompt_version,)),
            "limit": limit,
        }
        if thread_ids is not None:
            wanted = list(dict.fromkeys(t for t in thread_ids if t))
            if not wanted:
                return []
            clauses.append("f.thread_id = ANY(:thread_ids)")
            params["thread_ids"] = wanted
        if older_than is not None:
            clauses.append("f.extracted_at < now() - :older_than")
            params["older_than"] = older_than
        stmt = sa.text(
            "SELECT f.thread_id, f.conversation_end, f.knowledge_signals FROM session_facets f "
            "LEFT JOIN memory_signal_captures c ON c.source = f.source AND c.thread_id = f.thread_id "
            f"AND c.prompt_version = :version AND {visible_sql('c')} "
            f"WHERE {visible_sql('f')} AND {' AND '.join(clauses)} ORDER BY f.extracted_at, f.thread_id LIMIT :limit"
        )
        with self._engine.connect() as conn:
            return [
                {
                    "thread_id": row.thread_id,
                    "conversation_end": row.conversation_end,
                    "knowledge_signals": _json_list(row.knowledge_signals),
                }
                for row in conn.execute(stmt, with_run(params))
            ]

    def capture_health(self, *, since: datetime, reader: MemoryReader) -> dict[str, Any]:
        reader.require_organisation()
        params = {"since": since, "direct": DIRECT_PROMPT_VERSION}
        in_window = "prompt_version > :direct AND updated_at >= :since"
        with self._engine.connect() as conn:
            by_status = dict(
                conn.execute(
                    sa.text(
                        "SELECT status, count(*) FROM memory_signal_captures "
                        f"WHERE {visible_sql('memory_signal_captures')} AND {in_window} GROUP BY status"
                    ),
                    with_run(params),
                ).all()
            )
            refs_by_outcome = conn.execute(
                sa.text(
                    "SELECT status, ref ->> 'outcome', ref ->> 'kind', count(*) FROM memory_signal_captures, "
                    "json_array_elements(CASE WHEN json_typeof(knowledge_signals) = 'array' "
                    "THEN knowledge_signals ELSE '[]'::json END) AS ref "
                    f"WHERE {visible_sql('memory_signal_captures')} AND {in_window} GROUP BY 1, 2, 3"
                ),
                with_run(params),
            ).all()
        refs = 0
        buckets = {"stored": 0, "questions": 0, "pending": 0, "abandoned": 0, "untracked": 0}
        dropped: dict[str, int] = {}
        for status, outcome, kind, count in refs_by_outcome:
            refs += count
            outcome = str(outcome or "")
            if status == CAPTURE_PENDING:
                buckets["pending"] += count
            elif status == CAPTURE_ABANDONED:
                buckets["abandoned"] += count
            elif outcome == "stored":
                buckets["questions" if kind == KNOWLEDGE_MISSING_KIND else "stored"] += count
            elif outcome.startswith("dropped:"):
                reason = outcome.removeprefix("dropped:")
                dropped[reason] = dropped.get(reason, 0) + count
            else:
                buckets["untracked"] += count
        return {
            "refs": refs,
            **buckets,
            "dropped": dropped,
            "pending_conversations": int(by_status.get(CAPTURE_PENDING, 0)),
            "abandoned_conversations": int(by_status.get(CAPTURE_ABANDONED, 0)),
        }

    def unconsumed_conversations(self, *, prompt_version: int, limit: int, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        captures = self._captures
        stmt = (
            sa.select(captures.c.source, captures.c.thread_id, captures.c.conversation_end, captures.c.updated_at)
            .where(
                captures.c.prompt_version == prompt_version,
                captures.c.status == CAPTURE_COMPLETE,
                sa.or_(
                    captures.c.consumed_end.is_(None),
                    captures.c.consumed_end < captures.c.conversation_end,
                ),
                visible(captures),
                own_thread_clause(captures.c.source, captures.c.thread_id),
            )
            .order_by(captures.c.updated_at, captures.c.source, captures.c.thread_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    @contextmanager
    def conversation_claim(self, *, source: str, thread_id: str) -> Iterator[bool]:
        key = f"memory_improve:{source}:{thread_id}"
        with self._engine.connect() as conn:
            held = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": key}).scalar())
            conn.commit()
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:key))"), {"key": key})
                conn.commit()

    def unconsumed_conversation(
        self, *, source: str, thread_id: str, prompt_version: int, reader: MemoryReader
    ) -> dict[str, Any] | None:
        reader.require_organisation()
        captures = self._captures
        stmt = sa.select(
            captures.c.source, captures.c.thread_id, captures.c.conversation_end, captures.c.updated_at
        ).where(
            captures.c.source == source,
            captures.c.thread_id == thread_id,
            captures.c.prompt_version == prompt_version,
            captures.c.status == CAPTURE_COMPLETE,
            sa.or_(captures.c.consumed_end.is_(None), captures.c.consumed_end < captures.c.conversation_end),
            visible(captures),
            own_thread_clause(captures.c.source, captures.c.thread_id),
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return dict(row._mapping) if row is not None else None

    def analysis_signals_since(
        self, *, since: datetime, kinds: Sequence[str], reader: MemoryReader
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        table = self._table
        stmt = (
            sa.select(table.c.source, table.c.thread_id, table.c.signal_kind, table.c.subject, table.c.created_at)
            .where(
                table.c.origin == ORIGIN_SESSION_ANALYSIS,
                table.c.signal_kind.in_(list(kinds)),
                table.c.created_at >= since,
                reader.signal_clause(table),
            )
            .order_by(table.c.created_at)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def signals_for_conversation(self, *, source: str, thread_id: str, prompt_version: int, reader: MemoryReader) -> list[dict[str, Any]]:
        table = self._table
        stmt = (
            sa.select(table)
            .where(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.prompt_version == prompt_version,
                table.c.origin == ORIGIN_SESSION_ANALYSIS,
                reader.signal_clause(table),
                table.c.consumed_at.is_(None),
            )
            .order_by(table.c.signal_ordinal)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def mark_consumed(
        self,
        *,
        source: str,
        thread_id: str,
        prompt_version: int,
        updated_at: datetime,
        proposal_ids: Mapping[str, str | None] | None = None,
    ) -> bool:
        table, captures = self._table, self._captures
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(captures)
                .where(
                    captures.c.source == source,
                    captures.c.thread_id == thread_id,
                    captures.c.prompt_version == prompt_version,
                    captures.c.status == CAPTURE_COMPLETE,
                    captures.c.updated_at == updated_at,
                )
                .values(consumed_end=sa.func.coalesce(captures.c.conversation_end, sa.func.now()))
            )
            if not result.rowcount:
                return False
            unconsumed = sa.and_(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.prompt_version == prompt_version,
                table.c.origin == ORIGIN_SESSION_ANALYSIS,
                table.c.consumed_at.is_(None),
            )
            for signal_id, proposal_id in (proposal_ids or {}).items():
                if proposal_id is not None:
                    conn.execute(
                        sa.update(table)
                        .where(unconsumed, table.c.id == signal_id)
                        .values(consumed_at=sa.func.now(), consumed_by_proposal_id=proposal_id)
                    )
            conn.execute(sa.update(table).where(unconsumed).values(consumed_at=sa.func.now()))
            return True

    def defer(self, *, source: str, thread_id: str, prompt_version: int) -> None:
        captures = self._captures
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(captures)
                .where(
                    captures.c.source == source,
                    captures.c.thread_id == thread_id,
                    captures.c.prompt_version == prompt_version,
                )
                .values(updated_at=sa.func.now())
            )

    def delete_threads(self, keys: Sequence[tuple[str, str]]) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        table = self._table
        captures = self._captures
        deleted = 0
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                conn.execute(sa.delete(captures).where(sa.tuple_(captures.c.source, captures.c.thread_id).in_(chunk)))
                result = conn.execute(sa.delete(table).where(sa.tuple_(table.c.source, table.c.thread_id).in_(chunk)))
                deleted += result.rowcount or 0
        return deleted

    def _version_filter(self, prompt_version: int, include_direct: bool) -> Any:
        table = self._table
        if include_direct:
            return sa.or_(table.c.prompt_version == prompt_version, table.c.origin != ORIGIN_SESSION_ANALYSIS)
        return table.c.prompt_version == prompt_version

    def list_signals(
        self,
        *,
        limit: int = 50,
        kind: str | None = None,
        prompt_version: int | None = None,
        include_direct: bool = False,
        reader: MemoryReader,
    ) -> list[dict[str, Any]]:
        from src.repositories.session_taxonomy_pg import session_content_visible_sql

        table = self._table
        stmt = (
            sa.select(table)
            .where(reader.signal_clause(table), sa.text(session_content_visible_sql(table.name)))
            .order_by(table.c.created_at.desc(), table.c.id)
            .limit(limit)
        )
        if kind is not None:
            stmt = stmt.where(table.c.signal_kind == kind)
        if prompt_version is not None:
            stmt = stmt.where(self._version_filter(prompt_version, include_direct))
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def counts_by_kind(self, *, prompt_version: int | None = None, include_direct: bool = False, reader: MemoryReader) -> dict[str, int]:
        from src.repositories.session_taxonomy_pg import session_content_visible_sql

        table = self._table
        stmt = (
            sa.select(table.c.signal_kind, sa.func.count())
            .where(reader.signal_clause(table), sa.text(session_content_visible_sql(table.name)))
            .group_by(table.c.signal_kind)
        )
        if prompt_version is not None:
            stmt = stmt.where(self._version_filter(prompt_version, include_direct))
        with self._engine.connect() as conn:
            return {kind: int(count) for kind, count in conn.execute(stmt)}

    def volume_since(self, since: datetime, *, reader: MemoryReader) -> dict[str, dict[str, int]]:
        table = self._table
        recent = sa.and_(table.c.created_at >= since, reader.signal_clause(table))
        with self._engine.connect() as conn:
            kinds = conn.execute(
                sa.select(table.c.signal_kind, sa.func.count()).where(recent).group_by(table.c.signal_kind)
            ).all()
            origins = conn.execute(
                sa.select(table.c.origin, sa.func.count()).where(recent).group_by(table.c.origin)
            ).all()
        return {"by_kind": {k: int(n) for k, n in kinds}, "by_origin": {o: int(n) for o, n in origins}}

    def teachers_by_topic(self, *, reader: MemoryReader) -> dict[str, list[str]]:
        from src.repositories.session_taxonomy_pg import not_private_sql

        reader.require_organisation()
        stmt = sa.text(
            "SELECT p.topic_id, ms.user_id, count(*) AS n, max(ms.created_at) AS latest FROM memory_signals ms "
            "JOIN session_conversation_paths p ON p.source = ms.source AND p.thread_id = ms.thread_id "
            f"WHERE {visible_sql('ms')} AND ms.signal_kind IN ('user_taught', 'user_corrected') "
            "AND ms.withdrawn_at IS NULL AND ms.owner_user_id IS NULL AND ms.user_id IS NOT NULL AND p.topic_id IS NOT NULL "
            "AND ms.origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline') "
            f"AND {not_private_sql('ms')} "
            "GROUP BY p.topic_id, ms.user_id ORDER BY p.topic_id, n DESC, latest DESC, ms.user_id"
        )
        found: dict[str, list[str]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt, with_run()).mappings():
                found.setdefault(str(row["topic_id"]), []).append(str(row["user_id"]))
        return found

    def external_counts(self, *, source: str, reader: MemoryReader) -> dict[str, int]:
        reader.require_organisation()
        table = self._table
        withdrawn = table.c.withdrawn_at.is_not(None)
        stmt = sa.select(sa.func.count().filter(sa.not_(withdrawn)), sa.func.count().filter(withdrawn)).where(
            table.c.source == source, visible(table)
        )
        with self._engine.connect() as conn:
            active, gone = conn.execute(stmt).one()
        return {"active": int(active or 0), "withdrawn": int(gone or 0)}

    def record_personal_signals(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: list[dict[str, Any]],
    ) -> int:
        inserted = 0
        with self._engine.begin() as conn:
            for row in rows:
                stmt = pg_insert(self._table).values(
                    id="msig_" + secrets.token_hex(8),
                    origin=ORIGIN_PERSONAL_CAPTURE,
                    source=source,
                    thread_id=thread_id,
                    prompt_version=prompt_version,
                    conversation_end=conversation_end,
                    **row,
                )
                created = conn.execute(
                    stmt.on_conflict_do_nothing(
                        index_elements=["owner_user_id", "source", "thread_id", "content_hash"],
                        index_where=sa.text("origin = 'personal_capture'"),
                    ).returning(self._table.c.id)
                ).first()
                inserted += created is not None
        return inserted

    def personal_signals_for_conversation(self, *, source: str, thread_id: str, reader: MemoryReader) -> list[dict[str, Any]]:
        table = self._table
        stmt = (
            sa.select(table)
            .where(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.origin == ORIGIN_PERSONAL_CAPTURE,
                reader.signal_clause(table),
            )
            .order_by(table.c.created_at, table.c.id)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def mark_personal_routed(self, signal_id: str, *, note_id: str | None) -> None:
        table = self._table
        mine = sa.and_(table.c.id == signal_id, table.c.origin == ORIGIN_PERSONAL_CAPTURE)
        with self._engine.begin() as conn:
            if note_id is None:
                conn.execute(sa.delete(table).where(mine))
            else:
                conn.execute(sa.update(table).where(mine).values(consumed_at=sa.func.now(), capture_id=note_id))

    def delete_stale_personal_signals(self, *, before: datetime) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.origin == ORIGIN_PERSONAL_CAPTURE,
                    table.c.consumed_at.is_(None),
                    table.c.created_at < before,
                )
            )
        return int(result.rowcount or 0)

    def delete_personal_for_note(self, note_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(table.c.origin == ORIGIN_PERSONAL_CAPTURE, table.c.capture_id == note_id)
            )
        return int(result.rowcount or 0)

    def record_personal_decline(self, *, owner_user_id: str, content_hash: str) -> None:
        stmt = pg_insert(self._table).values(
            id="msig_" + secrets.token_hex(8),
            origin=ORIGIN_PERSONAL_DECLINE,
            source="personal",
            thread_id="decline",
            signal_ordinal=0,
            prompt_version=DIRECT_PROMPT_VERSION,
            signal_kind="user_stated_self",
            subject="",
            statement="",
            evidence_quote="",
            evidence_turn_ids=[],
            entities=[],
            pii_findings=[],
            owner_user_id=owner_user_id,
            content_hash=content_hash,
        )
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_nothing(
                    index_elements=["owner_user_id", "content_hash"],
                    index_where=sa.text("origin = 'personal_decline'"),
                )
            )

    def personal_declined(self, *, owner_user_id: str, content_hash: str, reader: MemoryReader) -> bool:
        reader.require_personal(owner_user_id)
        table = self._table
        stmt = sa.select(sa.literal(1)).where(
            table.c.origin == ORIGIN_PERSONAL_DECLINE,
            table.c.owner_user_id == owner_user_id,
            table.c.content_hash == content_hash,
            visible(table),
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    def unconsumed_personal_signals(
        self, *, owner_user_id: str, since: datetime, limit: int = 50,
        reader: MemoryReader,
    ) -> list[dict[str, Any]]:
        reader.require_personal(owner_user_id)
        table = self._table
        stmt = (
            sa.select(table)
            .where(
                table.c.origin == ORIGIN_PERSONAL_CAPTURE,
                table.c.owner_user_id == owner_user_id,
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
                visible(table),
                own_clause(table, source=table.c.source, thread=table.c.thread_id),
            )
            .order_by(table.c.created_at, table.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def owners_with_unconsumed_personal_signals(self, *, since: datetime, reader: MemoryReader) -> list[str]:
        reader.require_personal_dispatch()
        table = self._table
        stmt = (
            sa.select(sa.distinct(table.c.owner_user_id))
            .where(
                table.c.origin == ORIGIN_PERSONAL_CAPTURE,
                table.c.owner_user_id.is_not(None),
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
                visible(table),
                own_clause(table, source=table.c.source, thread=table.c.thread_id),
            )
            .order_by(table.c.owner_user_id)
        )
        with self._engine.connect() as conn:
            return [row[0] for row in conn.execute(stmt)]

    def delete_personal_for_owner(self, owner_user_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.owner_user_id == owner_user_id,
                    table.c.origin.in_((ORIGIN_PERSONAL_CAPTURE, ORIGIN_PERSONAL_DECLINE)),
                )
            )
        return int(result.rowcount or 0)

    def record_agent_signals(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: Sequence[dict[str, Any]],
    ) -> int:
        with self._engine.begin() as conn:
            return self._insert_agent_rows(
                conn,
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                prompt_version=prompt_version,
                rows=rows,
            )

    def _insert_agent_rows(
        self,
        conn: Connection,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: Sequence[dict[str, Any]],
    ) -> int:
        inserted = 0
        for row in rows:
            stmt = pg_insert(self._table).values(
                id="msig_" + secrets.token_hex(8),
                origin=ORIGIN_AGENT_CAPTURE,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                **row,
            )
            created = conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["agent_id", "source", "thread_id", "content_hash"],
                    index_where=sa.text("origin = 'agent_capture'"),
                    set_={
                        "user_id": stmt.excluded.user_id,
                        "conversation_end": stmt.excluded.conversation_end,
                        "prompt_version": stmt.excluded.prompt_version,
                        "evidence_quote": stmt.excluded.evidence_quote,
                        "evidence_turn_ids": stmt.excluded.evidence_turn_ids,
                    },
                    where=self._table.c.consumed_at.is_(None),
                ).returning(sa.literal_column("xmax = 0"))
            ).first()
            inserted += bool(created and created[0])
        return inserted

    def agents_with_unconsumed_signals(self, *, since: datetime, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        table = self._table
        stmt = (
            sa.select(table.c.agent_id)
            .where(
                table.c.origin == ORIGIN_AGENT_CAPTURE,
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
                visible(table),
                own_clause(table, source=table.c.source, thread=table.c.thread_id),
            )
            .distinct()
            .order_by(table.c.agent_id)
        )
        with self._engine.connect() as conn:
            return [str(agent_id) for agent_id in conn.execute(stmt).scalars()]

    def unconsumed_agent_signals(self, *, agent_id: str, since: datetime, limit: int = 50, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_agent(agent_id)
        table = self._table
        stmt = (
            sa.select(table)
            .where(
                table.c.origin == ORIGIN_AGENT_CAPTURE,
                table.c.agent_id == agent_id,
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
                visible(table),
                own_clause(table, source=table.c.source, thread=table.c.thread_id),
            )
            .order_by(table.c.created_at, table.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def mark_agent_routed(self, signal_id: str, *, note_id: str | None) -> None:
        table = self._table
        mine = sa.and_(table.c.id == signal_id, table.c.origin == ORIGIN_AGENT_CAPTURE)
        with self._engine.begin() as conn:
            if note_id is None:
                conn.execute(sa.delete(table).where(mine))
            else:
                conn.execute(sa.update(table).where(mine).values(consumed_at=sa.func.now(), capture_id=note_id))

    def delete_stale_agent_signals(self, *, before: datetime) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.consumed_at.is_(None), table.c.created_at < before
                )
            )
        return int(result.rowcount or 0)

    def delete_agent_signal_for_note(self, note_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.capture_id == note_id)
            )
        return int(result.rowcount or 0)

    def agents_with_signals_from_user(self, user_id: str) -> list[str]:
        table = self._table
        stmt = (
            sa.select(table.c.agent_id)
            .where(table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.user_id == user_id, visible(table))
            .distinct()
            .order_by(table.c.agent_id)
        )
        with self._engine.connect() as conn:
            return [str(agent_id) for agent_id in conn.execute(stmt).scalars()]

    def get_by_capture_id(self, capture_id: str, *, reader: MemoryReader) -> dict[str, Any] | None:
        reader.require_organisation()
        table = self._table
        stmt = (
            sa.select(table)
            .where(table.c.capture_id == capture_id, reader.signal_clause(table))
            .order_by(table.c.created_at.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return _decode(dict(row._mapping)) if row is not None else None

    def proposals_by_capture(self, capture_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, str]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(capture_ids))
        if not wanted:
            return {}
        table = self._table
        stmt = sa.select(table.c.capture_id, table.c.consumed_by_proposal_id).where(
            table.c.capture_id.in_(wanted),
            table.c.consumed_by_proposal_id.is_not(None),
            reader.signal_clause(table),
        )
        with self._engine.connect() as conn:
            return {str(capture): str(proposal) for capture, proposal in conn.execute(stmt)}

    def agent_notes_from_user(self, user_id: str, *, agent_id: str) -> list[str]:
        table = self._table
        stmt = sa.select(table.c.capture_id).where(
            table.c.origin == ORIGIN_AGENT_CAPTURE,
            table.c.user_id == user_id,
            table.c.agent_id == agent_id,
            table.c.capture_id.is_not(None),
            visible(table),
        )
        with self._engine.connect() as conn:
            return [str(note_id) for note_id in conn.execute(stmt).scalars()]

    def delete_agent_signals_of_agent(self, agent_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.origin.in_((ORIGIN_AGENT_CAPTURE, ORIGIN_AGENT_DECLINE)), table.c.agent_id == agent_id
                )
            )
        return int(result.rowcount or 0)

    def delete_agent_signals_from_user(self, user_id: str, *, agent_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.user_id == user_id, table.c.agent_id == agent_id
                )
            )
        return int(result.rowcount or 0)

    def record_agent_decline(self, *, agent_id: str, content_hash: str) -> None:
        stmt = pg_insert(self._table).values(
            id="msig_" + secrets.token_hex(8),
            origin=ORIGIN_AGENT_DECLINE,
            source="agent",
            thread_id="decline",
            signal_ordinal=0,
            prompt_version=DIRECT_PROMPT_VERSION,
            signal_kind=EXPLICIT_SIGNAL_KIND,
            subject="",
            statement="",
            evidence_quote="",
            evidence_turn_ids=[],
            entities=[],
            pii_findings=[],
            agent_id=agent_id,
            content_hash=content_hash,
        )
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_nothing(
                    index_elements=["agent_id", "content_hash"],
                    index_where=sa.text("origin = 'agent_decline'"),
                )
            )

    def agent_declined(self, *, agent_id: str, content_hash: str, reader: MemoryReader) -> bool:
        reader.require_agent(agent_id)
        table = self._table
        stmt = sa.select(sa.literal(1)).where(
            table.c.origin == ORIGIN_AGENT_DECLINE,
            table.c.agent_id == agent_id,
            table.c.content_hash == content_hash,
            visible(table),
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    @contextmanager
    def agent_routing_lock(self, agent_id: str) -> Iterator[None]:
        key = sa.func.hashtext(f"agent-routing:{agent_id}")
        with self._engine.connect() as conn:
            conn.execute(sa.select(sa.func.pg_advisory_lock(key)))
            try:
                yield
            finally:
                conn.execute(sa.select(sa.func.pg_advisory_unlock(key)))

    @contextmanager
    def personal_routing_lock(self, owner_user_id: str) -> Iterator[None]:
        key = sa.func.hashtext(f"personal-routing:{owner_user_id}")
        with self._engine.connect() as conn:
            conn.execute(sa.select(sa.func.pg_advisory_lock(key)))
            try:
                yield
            finally:
                conn.execute(sa.select(sa.func.pg_advisory_unlock(key)))

    @contextmanager
    def try_personal_routing_lock(self, owner_user_id: str, *, timeout_s: float) -> Iterator[bool]:
        key = sa.func.hashtext(f"personal-routing:{owner_user_id}")
        deadline = time.monotonic() + timeout_s
        with self._engine.connect() as conn:
            held = bool(conn.execute(sa.select(sa.func.pg_try_advisory_lock(key))).scalar())
            while not held and time.monotonic() < deadline:
                time.sleep(0.5)
                held = bool(conn.execute(sa.select(sa.func.pg_try_advisory_lock(key))).scalar())
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.select(sa.func.pg_advisory_unlock(key)))
