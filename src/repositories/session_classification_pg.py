from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible_sql, with_run
from src.instance_mirror.gate import own_sql
from src.models.session_classification import (
    SessionClassification,
    SessionClassificationHistory,
    SessionSensitivityState,
)
from src.models.session_classification_chunk import SessionClassificationChunk
from src.models.session_sensitivity_answer import SessionSensitivityAnswer
from src.session_sensitivity.policy import DecisionChange
from src.session_telemetry.clients import STORED_CLIENTS
from src.term_search import escape_like

_TABLE = SessionClassification.__table__
_CHUNKS = SessionClassificationChunk.__table__
_HISTORY = SessionClassificationHistory.__table__
_ANSWERS = SessionSensitivityAnswer.__table__
_STATE = SessionSensitivityState.__table__
ENABLED_SINCE_KEY = "enabled_since"
REDECIDE_CURSOR_KEY = "redecide_cursor"
STALE_PROBE = 1000
STALE_INDEX = "ix_session_classification_actions"
_VALID_INDEX = sa.text("SELECT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid = to_regclass(:name) AND indisvalid)")
ANALYST_SOURCE = "analyst"
CHAT_SOURCE = "chat"
SOURCES = (ANALYST_SOURCE, CHAT_SOURCE)
STORE_CLIENTS = STORED_CLIENTS
_ATTENTION = "(content_seen_at is null or status = 'error')"
_CHAT_OWNER = (
    "coalesce((select u.id from users u where u.email = cs.user_email order by u.id limit 1), "
    "(select u.id from users u where lower(u.email) = lower(cs.user_email) order by u.id limit 1))"
)
_CHAT_RATABLE = "cs.channel_thread_id is null and cs.last_message_at is not null and " + _CHAT_OWNER + " is not null"
_REQUESTIONED = (
    "(cast(:questions as text) is not null and sc.provider = 'builtin' and sc.status = 'ok' "
    "and coalesce(sc.versions ->> 'questions', '') <> cast(:questions as text))"
)
_WINDOW_REQUESTIONED = (
    "(c.end_at between cast(:window_from as timestamptz) and cast(:window_to as timestamptz) and " + _REQUESTIONED + ")"
)
_OWN_STORE = own_sql("s", source="'analyst'", thread="s.client_session_id")
_OWN_CHAT = own_sql("cs", source="'chat'", thread="cs.id")
_DUE_CANDIDATES = sa.text(
    "with tracked as (select source, thread_id from session_classification "
    "where source = any(:sources) and purged_at is null and " + _ATTENTION + "), "
    "store_keys as (select client_session_id as thread_id from client_sessions "
    "where last_received_at >= :floor union select thread_id from tracked where source = :analyst), "
    "file_keys as (select session_id as thread_id from usage_session_summary where started_at >= :floor "
    "union select session_id from usage_session_summary "
    "where started_at is null and coalesce(uploaded_at, extracted_at) >= :floor "
    "union select session_id from usage_session_summary where cast(:window_from as timestamptz) is not null "
    "and coalesce(ended_at, started_at, uploaded_at, extracted_at) "
    "between cast(:window_from as timestamptz) and cast(:window_to as timestamptz) "
    "union select thread_id from tracked where source = :analyst), "
    "chat_keys as (select id as thread_id from chat_sessions where last_message_at >= :floor "
    "union select thread_id from tracked where source = :chat), "
    "store as (select cast(:analyst as text) as source, s.client_session_id as thread_id, min(s.owner_user_id) as user_id, "
    "count(distinct s.owner_user_id) as owners, "
    "min(coalesce(s.first_event_at, s.first_received_at)) as first_at, "
    "max(coalesce(s.last_event_at, s.last_received_at)) as end_at, max(s.last_received_at) as changed_at "
    "from client_sessions s join store_keys k on k.thread_id = s.client_session_id "
    "where s.client = any(:clients) and s.owner_user_id is not null and " + _OWN_STORE + " "
    "group by s.client_session_id), "
    "files as (select cast(:analyst as text) as source, u.session_id as thread_id, min(u.user_id) as user_id, "
    "count(distinct u.user_id) as owners, "
    "min(coalesce(u.started_at, u.uploaded_at, u.extracted_at)) as first_at, "
    "max(coalesce(u.ended_at, u.started_at, u.uploaded_at, u.extracted_at)) as end_at, "
    "max(greatest(u.ended_at, u.uploaded_at, u.extracted_at)) as changed_at "
    "from usage_session_summary u join file_keys k on k.thread_id = u.session_id "
    "where u.user_id is not null "
    "and not exists (select 1 from client_sessions s "
    "where s.client = any(:clients) and s.client_session_id = u.session_id) "
    "group by u.session_id), "
    "chats as (select cast(:chat as text) as source, cs.id as thread_id, " + _CHAT_OWNER + " as user_id, 1 as owners, "
    "cs.last_message_at as first_at, cs.last_message_at as end_at, cs.last_message_at as changed_at "
    "from chat_sessions cs join chat_keys k on k.thread_id = cs.id where " + _CHAT_RATABLE + " and " + _OWN_CHAT + "), "
    "sessions as (select * from store union all select * from files "
    "union all select * from chats where user_id is not null) "
    "select c.source, c.thread_id, c.user_id, c.owners, c.first_at, c.end_at, c.changed_at, "
    "sc.checked, sc.decision, sc.status, sc.rated_at, sc.categories, sc.provider, sc.versions, "
    "coalesce(" + _WINDOW_REQUESTIONED + ", false) as requestioned "
    "from sessions c left join session_classification sc on sc.source = c.source and sc.thread_id = c.thread_id "
    "where sc.purged_at is null "
    "and (cast(:only_source as text) is null or (c.source = :only_source and c.thread_id = :only_thread)) "
    "and (c.source <> :analyst or (not exists (select 1 from private_client_sessions pc "
    "where pc.client_session_id = c.thread_id and pc.user_id = c.user_id) "
    "and not exists (select 1 from chat_sessions x where x.id = c.thread_id))) "
    "and (c.first_at >= :since or sc.rated_at is not null or sc.status = 'error' "
    "or c.end_at between cast(:window_from as timestamptz) and cast(:window_to as timestamptz)) "
    "and ((sc.status is distinct from 'error' and (sc.thread_id is null or sc.content_seen_at is null "
    "or c.changed_at > sc.content_seen_at)) "
    "or (sc.status = 'error' and (sc.attempted_at is null or sc.attempted_at <= now() - case when sc.error_mark "
    "then interval '24 hours' else least(interval '10 minutes' * power(2, least(greatest(sc.attempts, 1), 12) - 1), "
    "interval '6 hours') end)) or " + _WINDOW_REQUESTIONED + ") "
    "order by coalesce(sc.status = 'error', false), c.changed_at, c.source, c.thread_id limit :limit"
)
_BACKFILL_SESSIONS = sa.text(
    "with store as (select cast(:analyst as text) as source, s.client_session_id as thread_id, min(s.owner_user_id) as user_id, "
    "max(coalesce(s.last_event_at, s.last_received_at)) as end_at, max(s.last_received_at) as changed_at "
    "from client_sessions s where s.client = any(:clients) and s.owner_user_id is not null "
    "and coalesce(s.last_event_at, s.last_received_at) >= :window_from "
    "group by s.client_session_id), "
    "files as (select cast(:analyst as text) as source, u.session_id as thread_id, min(u.user_id) as user_id, "
    "max(coalesce(u.ended_at, u.started_at, u.uploaded_at, u.extracted_at)) as end_at, "
    "max(greatest(u.ended_at, u.uploaded_at, u.extracted_at)) as changed_at "
    "from usage_session_summary u where u.user_id is not null "
    "and coalesce(u.ended_at, u.started_at, u.uploaded_at, u.extracted_at) >= :window_from "
    "and not exists (select 1 from client_sessions s "
    "where s.client = any(:clients) and s.client_session_id = u.session_id) "
    "group by u.session_id), "
    "chats as (select cast(:chat as text) as source, cs.id as thread_id, " + _CHAT_OWNER + " as user_id, "
    "cs.last_message_at as end_at, cs.last_message_at as changed_at "
    "from chat_sessions cs where cs.channel_thread_id is null and cs.last_message_at >= :window_from), "
    "sessions as (select * from store union all select * from files "
    "union all select * from chats where user_id is not null) "
    "select count(*) from sessions c "
    "left join session_classification sc on sc.source = c.source and sc.thread_id = c.thread_id "
    "where c.end_at between :window_from and :window_to and sc.purged_at is null "
    "and (c.source <> :analyst or (not exists (select 1 from private_client_sessions pc "
    "where pc.client_session_id = c.thread_id and pc.user_id = c.user_id) "
    "and not exists (select 1 from chat_sessions x where x.id = c.thread_id))) "
    "and (sc.thread_id is null or sc.content_seen_at is null or sc.status = 'error' "
    "or c.changed_at > sc.content_seen_at or " + _REQUESTIONED + ")"
)
_CHUNKS_PER_SESSION = sa.text(
    "select count(*)::float / nullif(count(distinct (source, thread_id)), 0) "
    "from session_classification_chunks where source = any(:sources)"
)
_CLIENT_SESSIONS = sa.table(
    "client_sessions", sa.column("client"), sa.column("client_session_id"), sa.column("last_received_at")
)
_CHAT_SESSIONS = sa.table("chat_sessions", sa.column("id"), sa.column("last_message_at"))
_USAGE = sa.table(
    "usage_session_summary",
    sa.column("session_id"),
    sa.column("ended_at"),
    sa.column("uploaded_at"),
    sa.column("extracted_at"),
)
_UNCHECKED: Any = object()
_RATING_LEASE_ID = 0x41474E59
_ERASE_LOCK_NAMESPACE = 0x41475345
_ERASE_LOCK = sa.text("select pg_advisory_lock(:ns, hashtext(:key))")
_ERASE_UNLOCK = sa.text("select pg_advisory_unlock(:ns, hashtext(:key))")
_ERASE_XACT_LOCK = sa.text("select pg_advisory_xact_lock(:ns, hashtext(:key))")
OVERRIDE_LOCK_TIMEOUT = "5s"
_LOCK_NOT_AVAILABLE = "55P03"


class SessionAlreadyErased(Exception):
    pass


class SessionEraseInProgress(Exception):
    pass


def _erase_key(source: str, thread_id: str) -> dict[str, Any]:
    return {"ns": _ERASE_LOCK_NAMESPACE, "key": f"{source}:{thread_id}"}


def _keep_override_deadline(automatic: Any) -> Any:
    return sa.case((_TABLE.c.override_decision.is_not(None), _TABLE.c.erase_due_at), else_=automatic)


def _merged(column: Any, keys: Mapping[str, Any], dropped: Sequence[str] = ()) -> Any:
    base = sa.func.coalesce(column, sa.text("'{}'::jsonb"))
    if dropped:
        base = base.op("-")(sa.cast(sa.literal(list(dropped)), ARRAY(sa.Text)))
    return base.op("||")(sa.literal(dict(keys), type_=JSONB))


def _received_at(thread_id: Any) -> Any:
    return (
        sa.select(sa.func.max(_CLIENT_SESSIONS.c.last_received_at))
        .where(_CLIENT_SESSIONS.c.client.in_(STORE_CLIENTS), _CLIENT_SESSIONS.c.client_session_id == thread_id)
        .scalar_subquery()
    )


def _chat_activity(thread_id: Any) -> Any:
    return sa.select(_CHAT_SESSIONS.c.last_message_at).where(_CHAT_SESSIONS.c.id == thread_id).scalar_subquery()


def _effective() -> Any:
    decided = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
    return sa.case((sa.and_(_TABLE.c.owner_restricted, decided == "normal"), "restrict"), else_=decided)


def _override_deadline(decision: str | None, rated: str, erase_after: timedelta | None, hold: timedelta | None) -> Any:
    if decision == "erase":
        return sa.func.now() + erase_after
    if decision is not None or rated != "erase":
        return None
    if erase_after is None or hold is None:
        raise ValueError("restoring an erase rating needs erase_after and hold")
    return sa.func.greatest(_TABLE.c.last_event_at + erase_after, sa.func.now() + hold)


class SessionClassificationPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save_rating(
        self,
        source: str,
        thread_id: str,
        *,
        user_id: str | None,
        provider: str | None,
        status: str,
        error: str | None,
        categories: Mapping[str, Any],
        extras: Mapping[str, Any],
        versions: Mapping[str, Any],
        checked: Sequence[Sequence[str]],
        checked_chars: int,
        decision: str,
        last_event_at: datetime | None,
        chunks: Sequence[Mapping[str, Any]],
        thresholds_version: int = 1,
        erase_due_at: datetime | None = None,
        content_seen_at: datetime | None = None,
        was_rated_at: datetime | None = _UNCHECKED,
    ) -> bool:
        values = {
            "user_id": user_id,
            "provider": provider,
            "status": status,
            "error": error,
            "categories": dict(categories),
            "extras": dict(extras),
            "versions": dict(versions),
            "checked": [list(pair) for pair in checked],
            "checked_chars": checked_chars,
            "decision": decision,
            "thresholds_version": thresholds_version,
            "last_event_at": last_event_at,
            "rated_at": sa.func.now(),
            "classified_at": sa.func.now(),
            "erase_due_at": erase_due_at,
            "content_seen_at": content_seen_at,
        }
        if status == "ok":
            values.update(attempts=0, error_mark=False, error=None)
        with self._engine.begin() as conn:
            where = (_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
            previous = conn.execute(sa.select(_TABLE).where(*where).with_for_update()).mappings().first()
            guarded = was_rated_at is not _UNCHECKED
            if guarded and (previous["rated_at"] if previous is not None else None) != was_rated_at:
                return False
            purged = previous is not None and previous["purged_at"] is not None
            if purged:
                values["extras"] = {}
            if previous is not None and previous["rated_at"] is not None:
                conn.execute(
                    sa.insert(_HISTORY).values(
                        source=source,
                        thread_id=thread_id,
                        user_id=previous["user_id"],
                        rated_at=previous["rated_at"],
                        provider=previous["provider"],
                        status=previous["status"],
                        categories=previous["categories"],
                        versions=previous["versions"],
                        decision=previous["decision"],
                    )
                )
            stmt = pg_insert(_TABLE).values(source=source, thread_id=thread_id, **values)
            written = conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["source", "thread_id"],
                    set_={
                        **{key: stmt.excluded[key] for key in values},
                        "erase_due_at": _keep_override_deadline(stmt.excluded.erase_due_at),
                    },
                    where=_TABLE.c.rated_at.is_not_distinct_from(was_rated_at) if guarded else None,
                )
            ).rowcount
            if not written:
                return False
            conn.execute(sa.delete(_CHUNKS).where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id))
            if chunks:
                conn.execute(
                    sa.insert(_CHUNKS),
                    [
                        {
                            "source": source,
                            "thread_id": thread_id,
                            "idx": chunk["idx"],
                            "sha256": chunk["sha256"],
                            "chars": chunk["chars"],
                            "details": {} if purged else dict(chunk.get("details") or {}),
                        }
                        for chunk in chunks
                    ],
                )
        return True

    def record_error(
        self,
        source: str,
        thread_id: str,
        *,
        user_id: str | None,
        provider: str | None,
        error: str,
        error_after: int,
    ) -> int:
        stmt = pg_insert(_TABLE).values(
            source=source,
            thread_id=thread_id,
            user_id=user_id,
            provider=provider,
            status="error",
            error=error,
            attempts=1,
            error_mark=1 >= error_after,
            decision="pending",
            thresholds_version=1,
            attempted_at=sa.func.now(),
        )
        attempts = _TABLE.c.attempts + 1
        stmt = stmt.on_conflict_do_update(
            index_elements=["source", "thread_id"],
            set_={
                "user_id": sa.case(
                    (_TABLE.c.rated_at.is_not(None), _TABLE.c.user_id),
                    else_=sa.func.coalesce(stmt.excluded.user_id, _TABLE.c.user_id),
                ),
                "provider": stmt.excluded.provider,
                "status": "error",
                "error": stmt.excluded.error,
                "attempts": attempts,
                "error_mark": sa.or_(_TABLE.c.error_mark, attempts >= error_after),
                "attempted_at": sa.func.now(),
            },
        ).returning(_TABLE.c.attempts)
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).scalar_one())

    def store_chunks(self, source: str, thread_id: str, chunks: Sequence[Mapping[str, Any]]) -> bool:
        with self._engine.begin() as conn:
            where = (_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
            row = conn.execute(sa.select(_TABLE.c.rated_at, _TABLE.c.purged_at).where(*where).with_for_update()).first()
            if row is None or row.rated_at is not None or row.purged_at is not None:
                return False
            conn.execute(sa.delete(_CHUNKS).where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id))
            if chunks:
                conn.execute(
                    sa.insert(_CHUNKS),
                    [
                        {
                            "source": source,
                            "thread_id": thread_id,
                            "idx": chunk["idx"],
                            "sha256": chunk["sha256"],
                            "chars": chunk["chars"],
                            "details": dict(chunk.get("details") or {}),
                        }
                        for chunk in chunks
                    ],
                )
        return True

    def cached_answers(self, digests: Sequence[str], *, model: str, questions: int) -> dict[str, dict[str, Any]]:
        wanted = list(dict.fromkeys(digests))
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_ANSWERS.c.sha256, _ANSWERS.c.scores).where(
                    _ANSWERS.c.sha256.in_(wanted), _ANSWERS.c.model == model, _ANSWERS.c.questions == questions
                )
            )
            return {row.sha256: dict(row.scores or {}) for row in rows}

    def save_answer(self, digest: str, *, model: str, questions: int, scores: Mapping[str, Any]) -> None:
        stmt = pg_insert(_ANSWERS).values(sha256=digest, model=model, questions=questions, scores=dict(scores))
        with self._engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_nothing(index_elements=["sha256", "model", "questions"]))

    def chunk_details(self, source: str, thread_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_CHUNKS)
                .where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id)
                .order_by(_CHUNKS.c.idx)
            ).mappings()
            return [dict(row) for row in rows]

    def set_erase_due(self, source: str, thread_id: str, at: datetime | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(erase_due_at=at)
            )

    def latest_activity(self, source: str, thread_id: str) -> datetime | None:
        if source == CHAT_SOURCE:
            with self._engine.connect() as conn:
                return conn.execute(sa.select(_chat_activity(sa.literal(thread_id)))).scalar()
        files = (
            sa.select(sa.func.max(sa.func.greatest(_USAGE.c.ended_at, _USAGE.c.uploaded_at, _USAGE.c.extracted_at)))
            .where(
                _USAGE.c.session_id == thread_id,
                ~sa.exists().where(
                    _CLIENT_SESSIONS.c.client.in_(STORE_CLIENTS), _CLIENT_SESSIONS.c.client_session_id == thread_id
                ),
            )
            .scalar_subquery()
        )
        with self._engine.connect() as conn:
            return conn.execute(sa.select(sa.func.greatest(_received_at(sa.literal(thread_id)), files))).scalar()

    def drop_provider_details(self, source: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_CHUNKS)
                .where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id)
                .values(details={})
            )
            conn.execute(
                sa.update(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id).values(extras={})
            )

    def chat_readers(self, chat_ids: Sequence[str], user_id: str | None, email: str | None) -> dict[str, str]:
        ids = [chat_id for chat_id in dict.fromkeys(chat_ids) if chat_id]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT cs.id, CASE WHEN cs.channel_thread_id IS NOT NULL THEN 'channel' ELSE 'participant' END "
                    "FROM chat_sessions cs WHERE cs.id = ANY(:ids) AND (cs.channel_thread_id IS NOT NULL "
                    "OR (:email <> '' AND (lower(cs.user_email) = lower(:email) "
                    "OR EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = cs.id "
                    "AND lower(m.sender_email) = lower(:email)))) "
                    "OR (:uid <> '' AND (EXISTS (SELECT 1 FROM agent_runs r WHERE r.session_id = cs.id "
                    "AND (r.triggered_by_user_id = :uid OR r.owner_user_id = :uid)) "
                    "OR EXISTS (SELECT 1 FROM agents a WHERE a.id = cs.agent_id AND a.owner_user_id = :uid))))"
                ),
                {"ids": ids, "uid": user_id or "", "email": email or ""},
            ).all()
        return {row[0]: row[1] for row in rows}

    def unratable_chats(self, chat_ids: Sequence[str]) -> set[str]:
        ids = [chat_id for chat_id in dict.fromkeys(chat_ids) if chat_id]
        if not ids:
            return set()
        since = self.enabled_floor()
        if since is None:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT cs.id FROM chat_sessions cs WHERE cs.id = ANY(:ids) AND NOT (" + _CHAT_RATABLE + " "
                    "AND (cs.last_message_at >= :since OR EXISTS (SELECT 1 FROM session_classification sc "
                    "WHERE sc.source = 'chat' AND sc.thread_id = cs.id AND sc.purged_at IS NULL)))"
                ),
                {"ids": ids, "since": since},
            ).all()
        return {row[0] for row in rows}

    def enabled_floor(self) -> datetime | None:
        with self._engine.connect() as conn:
            value = conn.execute(sa.select(_STATE.c.value).where(_STATE.c.key == ENABLED_SINCE_KEY)).scalar()
        return datetime.fromisoformat(value) if value else None

    def erase_chat_messages(self, chat_id: str, placeholder: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE chat_messages SET content = :text, tool_calls = NULL, "
                    "parts = CAST(:parts AS jsonb) WHERE session_id = :id"
                ),
                {"id": chat_id, "text": placeholder, "parts": json.dumps([{"type": "text", "text": placeholder}])},
            )
        return result.rowcount or 0

    def redecide_cursor(self, digest: str) -> tuple[str, str] | None:
        with self._engine.connect() as conn:
            value = conn.execute(sa.select(_STATE.c.value).where(_STATE.c.key == REDECIDE_CURSOR_KEY)).scalar()
        if not isinstance(value, dict) or value.get("digest") != digest:
            return None
        after = value.get("after")
        if not isinstance(after, list) or len(after) != 2 or not all(isinstance(part, str) for part in after):
            return None
        return after[0], after[1]

    def save_redecide_cursor(self, digest: str, after: tuple[str, str] | None) -> None:
        value = {"digest": digest, "after": list(after) if after is not None else None}
        stmt = pg_insert(_STATE).values(key=REDECIDE_CURSOR_KEY, value=value, updated_at=sa.func.now())
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["key"], set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at}
                )
            )

    def enabled_since(self) -> datetime:
        return self.record_enabled_since(datetime.now(UTC))

    def record_enabled_since(self, at: datetime) -> datetime:
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(_STATE)
                .values(key=ENABLED_SINCE_KEY, value=at.isoformat(), updated_at=at)
                .on_conflict_do_nothing(index_elements=["key"])
            )
            value = conn.execute(sa.select(_STATE.c.value).where(_STATE.c.key == ENABLED_SINCE_KEY)).scalar_one()
        return datetime.fromisoformat(value)

    def due_candidates(
        self,
        limit: int,
        *,
        since: datetime,
        window: tuple[datetime, datetime] | None = None,
        questions: int | None = None,
        only: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                _DUE_CANDIDATES,
                {
                    "sources": list(SOURCES),
                    "analyst": ANALYST_SOURCE,
                    "chat": CHAT_SOURCE,
                    "clients": list(STORE_CLIENTS),
                    "since": since,
                    "floor": min(since, window[0]) if window else since,
                    "window_from": window[0] if window else None,
                    "window_to": window[1] if window else None,
                    "questions": None if questions is None else str(questions),
                    "limit": limit,
                    "only_source": only[0] if only else None,
                    "only_thread": only[1] if only else None,
                },
            ).mappings()
            return [dict(row) for row in rows]

    def shrink_checked(
        self,
        source: str,
        thread_id: str,
        *,
        checked: Sequence[Sequence[str]],
        checked_chars: int,
        was_rated_at: datetime | None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    _TABLE.c.rated_at.is_not_distinct_from(was_rated_at),
                )
                .values(checked=[list(pair) for pair in checked], checked_chars=checked_chars, content_seen_at=None)
            )
        return result.rowcount > 0

    def mark_seen(self, source: str, thread_id: str, *, at: datetime, was_rated_at: datetime | None) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    _TABLE.c.rated_at.is_not_distinct_from(was_rated_at),
                )
                .values(content_seen_at=at)
            )
        return result.rowcount > 0

    def actions_stale_page(self, digest: str, limit: int, after: tuple[str, str] | None = None) -> list[dict[str, Any]]:
        stamped = _TABLE.c.versions["actions"].astext
        rated = [_TABLE.c.purged_at.is_(None), _TABLE.c.rated_at.is_not(None)]
        key = sa.tuple_(_TABLE.c.source, _TABLE.c.thread_id)
        probes = [
            sa.select(_TABLE.c.source, _TABLE.c.thread_id).where(*rated, where).order_by(*order).limit(STALE_PROBE)
            for where, order in (
                (stamped < digest, (stamped.desc(),)),
                (stamped > digest, (stamped,)),
                (stamped.is_(None), (stamped,)),
            )
        ]
        received = sa.case(
            (_TABLE.c.source == CHAT_SOURCE, _chat_activity(_TABLE.c.thread_id)),
            else_=_received_at(_TABLE.c.thread_id),
        )
        conditions = [*rated, stamped.is_distinct_from(digest)]
        source: Any = _TABLE
        with self._engine.connect() as conn:
            if conn.execute(_VALID_INDEX, {"name": STALE_INDEX}).scalar():
                found = [tuple(row) for probe in probes for row in conn.execute(probe).all()]
                if len(found) < STALE_PROBE:
                    if not found:
                        return []
                    keys = (
                        sa.func.unnest(
                            sa.bindparam("sources", [pair[0] for pair in found], type_=ARRAY(sa.String)),
                            sa.bindparam("threads", [pair[1] for pair in found], type_=ARRAY(sa.String)),
                        )
                        .table_valued("source", "thread_id")
                        .render_derived(name="stale")
                    )
                    source = _TABLE.join(
                        keys, sa.and_(_TABLE.c.source == keys.c.source, _TABLE.c.thread_id == keys.c.thread_id)
                    )
                    key = sa.tuple_(keys.c.source, keys.c.thread_id)
            if after is not None:
                conditions.append(key > sa.tuple_(after[0], after[1]))
            rows = conn.execute(
                sa.select(_TABLE, sa.func.greatest(_TABLE.c.last_event_at, received).label("active_at"))
                .select_from(source)
                .where(*conditions)
                .order_by(_TABLE.c.source, _TABLE.c.thread_id)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def mark_empty_seen(self, source: str, thread_id: str, *, user_id: str | None, at: datetime) -> None:
        stmt = pg_insert(_TABLE).values(
            source=source,
            thread_id=thread_id,
            user_id=user_id,
            decision="pending",
            thresholds_version=1,
            content_seen_at=at,
        )
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["source", "thread_id"], set_={"content_seen_at": stmt.excluded.content_seen_at}
                )
            )

    @contextlib.contextmanager
    def rating_lease(self) -> Iterator[bool]:
        with self._engine.connect() as conn:
            acquired = bool(
                conn.execute(sa.text("select pg_try_advisory_lock(:key)"), {"key": _RATING_LEASE_ID}).scalar()
            )
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("select pg_advisory_unlock(:key)"), {"key": _RATING_LEASE_ID})
                    conn.commit()

    def get(self, source: str, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.select(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def rows_for_threads(self, source: str, thread_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id.in_(ids)))
            return {row["thread_id"]: dict(row) for row in rows.mappings()}

    def effective_decisions(self, source: str, thread_ids: Sequence[str]) -> dict[str, str]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.thread_id, _effective().label("effective")).where(
                    _TABLE.c.source == source, _TABLE.c.thread_id.in_(ids)
                )
            )
            return {row.thread_id: row.effective for row in rows}

    def analysed_by_owner(self, source: str, thread_ids: Sequence[str], user_id: str) -> set[str]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select thread_id from session_facets "
                    f"where {visible_sql('session_facets')} and source = :source and user_id = :user_id "
                    "and thread_id = any(:ids)"
                ),
                with_run({"source": source, "user_id": user_id, "ids": ids}),
            )
            return {row.thread_id for row in rows}

    def held_back(self, source: str, thread_ids: Sequence[str], fail_safe: bool = False) -> dict[str, str | None]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        effective = _effective()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.thread_id, _TABLE.c.user_id, effective.label("effective")).where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id.in_(ids),
                )
            ).all()
            known = {row.thread_id for row in rows}
            held = {row.thread_id: row.user_id for row in rows if row.effective != "normal"}
            if fail_safe:
                unclassified = [thread for thread in ids if thread not in known]
                if unclassified:
                    owners = dict(
                        conn.execute(
                            sa.text(
                                "select thread_id, user_id from session_facets "
                                f"where {visible_sql('session_facets')} and source = :source "
                                "and thread_id = any(:ids)"
                            ),
                            with_run({"source": source, "ids": unclassified}),
                        ).all()
                    )
                    held.update({thread: owners.get(thread) for thread in unclassified})
        return held

    def has_pending_not_saved(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.select(
                        sa.exists().where(
                            _effective() == "erase", _TABLE.c.purged_at.is_(None), _TABLE.c.user_id.is_not(None)
                        )
                    )
                ).scalar()
            )

    def due_for_purge(
        self, now: datetime, limit: int, after: tuple[datetime, str] | None = None
    ) -> list[dict[str, Any]]:
        due_at = _TABLE.c.erase_due_at
        conditions = [
            _effective() == "erase",
            _TABLE.c.purged_at.is_(None),
            _TABLE.c.user_id.is_not(None),
            due_at <= now,
        ]
        if after is not None:
            conditions.append(sa.tuple_(due_at, _TABLE.c.thread_id) > sa.tuple_(after[0], after[1]))
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.user_id,
                    _TABLE.c.content_seen_at,
                    sa.func.coalesce(_TABLE.c.rated_at, _TABLE.c.classified_at).label("rated_at"),
                    due_at.label("due_at"),
                )
                .where(*conditions)
                .order_by(due_at, _TABLE.c.thread_id)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def scored_page(self, limit: int, after: tuple[str, str] | None = None) -> list[dict[str, Any]]:
        conditions = [
            _TABLE.c.purged_at.is_(None),
            _TABLE.c.override_decision.is_(None),
            _TABLE.c.thresholds_version != 0,
            _TABLE.c.provider == "builtin",
            _TABLE.c.categories != sa.text("'{}'::jsonb"),
        ]
        if after is not None:
            conditions.append(sa.tuple_(_TABLE.c.source, _TABLE.c.thread_id) > sa.tuple_(after[0], after[1]))
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.categories,
                    _TABLE.c.versions,
                    _TABLE.c.decision,
                    _TABLE.c.rated_at,
                    _TABLE.c.last_event_at,
                    _TABLE.c.content_seen_at,
                )
                .where(*conditions)
                .order_by(_TABLE.c.source, _TABLE.c.thread_id)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def redecide(
        self,
        source: str,
        thread_id: str,
        *,
        decision: str,
        was_decision: str,
        was_rated_at: datetime | None,
        erase_after: timedelta,
        categories: Mapping[str, Any] | None = None,
        versions: Mapping[str, Any] | None = None,
    ) -> bool:
        values: dict[str, Any] = {"decision": decision}
        if decision != "erase":
            values["erase_due_at"] = _keep_override_deadline(sa.null())
        elif was_decision != "erase":
            values["erase_due_at"] = _keep_override_deadline(_TABLE.c.last_event_at + erase_after)
        if categories is not None:
            values["categories"] = dict(categories)
        if versions is not None:
            values["versions"] = dict(versions)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    _TABLE.c.decision == was_decision,
                    _TABLE.c.rated_at.is_not_distinct_from(was_rated_at),
                    _TABLE.c.purged_at.is_(None),
                )
                .values(**values)
            )
        return result.rowcount > 0

    def update_decision(
        self,
        source: str,
        thread_id: str,
        compute: Callable[[Mapping[str, Any]], DecisionChange | None],
        *,
        erase_after: timedelta,
    ) -> tuple[str, DecisionChange] | None:
        where = (_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
        with self._engine.begin() as conn:
            conn.execute(_ERASE_XACT_LOCK, _erase_key(source, thread_id))
            current = conn.execute(sa.select(_TABLE).where(*where).with_for_update()).mappings().first()
            if current is None or current["purged_at"] is not None:
                return None
            change = compute(dict(current))
            if change is None:
                return None
            values: dict[str, Any] = {"decision": change.decision}
            if change.decision != "erase":
                values["erase_due_at"] = _keep_override_deadline(sa.null())
            elif current["decision"] != "erase":
                values["erase_due_at"] = _keep_override_deadline(_TABLE.c.last_event_at + erase_after)
            if change.categories or change.dropped:
                values["categories"] = _merged(_TABLE.c.categories, change.categories, change.dropped)
            if change.versions:
                values["versions"] = _merged(_TABLE.c.versions, change.versions)
            if change.archive:
                conn.execute(
                    sa.insert(_HISTORY).values(
                        source=source,
                        thread_id=thread_id,
                        user_id=current["user_id"],
                        rated_at=current["rated_at"],
                        provider=current["provider"],
                        status=current["status"],
                        categories=current["categories"],
                        versions=current["versions"],
                        decision=current["decision"],
                    )
                )
            conn.execute(sa.update(_TABLE).where(*where).values(**values))
        return current["decision"], change

    def erase_started(self, source: str, thread_id: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.select(sa.literal(1)).where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    sa.or_(
                        _TABLE.c.purged_at.is_not(None),
                        sa.and_(_effective() == "erase", _TABLE.c.erase_due_at <= sa.func.now()),
                    ),
                )
            ).first()
        return found is not None

    def mark_purged(self, source: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(purged_at=sa.func.now())
            )

    def report(self, since: datetime, limit: int) -> dict[str, Any]:
        effective = _effective()
        window = _TABLE.c.classified_at >= since
        with self._engine.connect() as conn:
            counts = {
                row.decision: row.n
                for row in conn.execute(
                    sa.select(effective.label("decision"), sa.func.count().label("n")).where(window).group_by(effective)
                )
            }
            overridden = conn.execute(
                sa.select(sa.func.count()).where(window, _TABLE.c.override_decision.is_not(None))
            ).scalar_one()
            purged = conn.execute(
                sa.select(sa.func.count()).where(window, _TABLE.c.purged_at.is_not(None))
            ).scalar_one()
            held = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.user_id,
                    _TABLE.c.decision,
                    _TABLE.c.categories,
                    _TABLE.c.classified_at,
                    _TABLE.c.override_decision,
                    _TABLE.c.override_by,
                    _TABLE.c.override_at,
                    _TABLE.c.owner_restricted,
                    _TABLE.c.purged_at,
                )
                .where(window, effective != "normal")
                .order_by(_TABLE.c.classified_at.desc())
                .limit(limit)
            ).mappings()
            held_rows = [dict(row) for row in held]
            unclassified = dict.fromkeys(SOURCES, 0)
            unclassified.update(
                conn.execute(
                    sa.text(
                        "select f.source, count(*) from session_facets f "
                        f"where {visible_sql('f')} and f.source = any(:sources) "
                        "and not (f.source = :analyst and exists (select 1 from chat_sessions x "
                        "where x.id = f.thread_id)) "
                        "and not exists (select 1 from session_classification c "
                        "where c.source = f.source and c.thread_id = f.thread_id) group by f.source"
                    ),
                    with_run({"sources": list(SOURCES), "analyst": ANALYST_SOURCE}),
                ).all()
            )
        return {
            "counts": counts,
            "overridden": overridden,
            "purged": purged,
            "unclassified": sum(unclassified.values()),
            "unclassified_by_source": unclassified,
            "held": held_rows,
        }

    def set_override(
        self,
        source: str,
        thread_id: str,
        decision: str | None,
        by: str,
        erase_after: timedelta | None = None,
        hold: timedelta | None = None,
    ) -> bool:
        if decision == "erase" and erase_after is None:
            raise ValueError("an erase override needs erase_after")
        where = (_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
        try:
            with self._engine.begin() as conn:
                conn.execute(sa.text(f"SET LOCAL lock_timeout = '{OVERRIDE_LOCK_TIMEOUT}'"))
                conn.execute(_ERASE_XACT_LOCK, _erase_key(source, thread_id))
                row = conn.execute(
                    sa.select(_TABLE.c.decision, _TABLE.c.purged_at).where(*where).with_for_update()
                ).first()
                if row is None:
                    return False
                if row.purged_at is not None:
                    raise SessionAlreadyErased(f"{source}/{thread_id}")
                conn.execute(
                    sa.update(_TABLE)
                    .where(*where)
                    .values(
                        override_decision=decision,
                        override_by=by if decision else None,
                        override_at=sa.func.now() if decision else None,
                        erase_due_at=_override_deadline(decision, row.decision, erase_after, hold),
                    )
                )
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                raise SessionEraseInProgress(f"{source}/{thread_id}") from exc
            raise
        return True

    @contextlib.contextmanager
    def erase_lock(self, source: str, thread_id: str) -> Iterator[None]:
        key = _erase_key(source, thread_id)
        with self._engine.connect() as conn:
            conn.execute(_ERASE_LOCK, key)
            conn.commit()
            try:
                yield
            finally:
                conn.execute(_ERASE_UNLOCK, key)
                conn.commit()

    def backfill_scope(self, window: tuple[datetime, datetime], questions: int | None = None) -> dict[str, Any]:
        with self._engine.connect() as conn:
            sessions = conn.execute(
                _BACKFILL_SESSIONS,
                {
                    "analyst": ANALYST_SOURCE,
                    "chat": CHAT_SOURCE,
                    "clients": list(STORE_CLIENTS),
                    "window_from": window[0],
                    "window_to": window[1],
                    "questions": None if questions is None else str(questions),
                },
            ).scalar_one()
            per_session = conn.execute(_CHUNKS_PER_SESSION, {"sources": list(SOURCES)}).scalar()
        return {"sessions": int(sessions), "chunks_per_session": float(per_session or 1.0)}

    def ratings_page(
        self, *, user_id: str | None, limit: int, offset: int, q: str | None = None
    ) -> tuple[int, list[dict[str, Any]]]:
        conditions = [_TABLE.c.rated_at.is_not(None)]
        if user_id is not None:
            conditions.append(_TABLE.c.user_id == user_id)
        if q:
            conditions.append(_TABLE.c.thread_id.ilike(f"%{escape_like(q)}%", escape="\\"))
        with self._engine.connect() as conn:
            total = conn.execute(sa.select(sa.func.count()).select_from(_TABLE).where(*conditions)).scalar_one()
            rows = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.user_id,
                    _TABLE.c.rated_at,
                    _TABLE.c.provider,
                    _TABLE.c.status,
                    _effective().label("decision"),
                    _TABLE.c.categories,
                    _TABLE.c.versions,
                )
                .where(*conditions)
                .order_by(_TABLE.c.rated_at.desc(), _TABLE.c.source, _TABLE.c.thread_id)
                .limit(limit)
                .offset(offset)
            ).mappings()
            return int(total), [dict(row) for row in rows]

    def history_page(
        self,
        *,
        source: str | None,
        thread_id: str | None,
        limit: int,
        after: tuple[datetime, int] | None = None,
        user_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Earlier ratings, the newest rating first, resuming after the `(rated_at, id)` of `after`.

        Returns the page and whether more rows follow. Keyset, not offset: a deep page costs no more than the first.
        """
        conditions = []
        if user_id is not None:
            conditions.append(_HISTORY.c.user_id == user_id)
        if source is not None:
            conditions.append(_HISTORY.c.source == source)
        if thread_id is not None:
            conditions.append(_HISTORY.c.thread_id == thread_id)
        if after is not None:
            conditions.append(sa.tuple_(_HISTORY.c.rated_at, _HISTORY.c.id) < sa.tuple_(*after))
        with self._engine.connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    sa.select(
                        _HISTORY.c.id,
                        _HISTORY.c.source,
                        _HISTORY.c.thread_id,
                        _HISTORY.c.user_id,
                        _HISTORY.c.rated_at,
                        _HISTORY.c.provider,
                        _HISTORY.c.status,
                        _HISTORY.c.decision,
                        _HISTORY.c.categories,
                        _HISTORY.c.versions,
                    )
                    .where(*conditions)
                    .order_by(_HISTORY.c.rated_at.desc(), _HISTORY.c.id.desc())
                    .limit(limit + 1)
                ).mappings()
            ]
            return rows[:limit], len(rows) > limit

    def restrict_chat(self, chat_id: str) -> bool:
        with self._engine.begin() as conn:
            where = (_TABLE.c.source == CHAT_SOURCE, _TABLE.c.thread_id == chat_id)
            if conn.execute(sa.select(_TABLE.c.thread_id).where(*where)).first() is not None:
                conn.execute(sa.update(_TABLE).where(*where).values(owner_restricted=True))
                return True
            owner = conn.execute(
                sa.text(
                    "select "
                    + _CHAT_OWNER
                    + " from chat_sessions cs where cs.id = :id and cs.channel_thread_id is null"
                ),
                {"id": chat_id},
            ).scalar()
            if owner is None:
                return False
            conn.execute(
                pg_insert(_TABLE).values(
                    source=CHAT_SOURCE,
                    thread_id=chat_id,
                    user_id=str(owner),
                    decision="restrict",
                    thresholds_version=0,
                    owner_restricted=True,
                )
            )
        return True

    def set_owner_restricted(self, source: str, thread_id: str, user_id: str, restricted: bool) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.select(_TABLE.c.user_id, _TABLE.c.thresholds_version, _TABLE.c.override_decision).where(
                    _TABLE.c.source == source, _TABLE.c.thread_id == thread_id
                )
            ).first()
            if row is None:
                owner = conn.execute(
                    sa.text(
                        "select user_id from session_facets "
                        f"where {visible_sql('session_facets')} and source = :source and thread_id = :thread"
                    ),
                    with_run({"source": source, "thread": thread_id}),
                ).scalar()
                if owner is None or str(owner) != user_id or not restricted:
                    return False
                conn.execute(
                    pg_insert(_TABLE).values(
                        source=source,
                        thread_id=thread_id,
                        user_id=user_id,
                        decision="restrict",
                        thresholds_version=0,
                        owner_restricted=True,
                    )
                )
                return True
            if row.user_id != user_id:
                return False
            if not restricted and row.thresholds_version == 0 and row.override_decision is None:
                conn.execute(sa.delete(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id))
                return True
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(owner_restricted=restricted)
            )
        return True
