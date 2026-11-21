"""Chat persistence — sessions, messages, and per-user workdir markers.

DuckDB 1.5.3 bug: updating a column that is part of a secondary index
on the parent table triggers a false FK constraint violation if any
child rows exist. ``last_message_at`` is part of the
``idx_chat_sessions_user(user_email, last_message_at)`` index, so
``UPDATE chat_sessions SET last_message_at = …`` after any
``INSERT INTO chat_messages`` fails. ``message_count`` and ``archived``
are not indexed and can be UPDATEd safely. Workaround: compute both
``last_message_at`` and ``message_count`` at read time via LEFT JOIN.
When DuckDB ships the fix, this module's reads can be simplified
back to plain ``SELECT … FROM chat_sessions WHERE …``.
"""

from __future__ import annotations

import logging
import json
import secrets
import threading
from collections.abc import Collection, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

import duckdb

from app.chat.types import (
    ChatMessage,
    ChatSession,
    ConversationHead,
    SessionParticipant,
    Surface,
    UserWorkdir,
    validate_chat_session_id,
)


logger = logging.getLogger(__name__)


def _gen_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _row_to_session(row: tuple) -> ChatSession:
    # Row order matches _SESSION_SELECT below:
    # 0  id, 1 user_email, 2 surface, 3 slack_channel_id, 4 slack_thread_ts,
    # 5  title, 6 started_at,
    # 7  last_message_at (derived via LEFT JOIN),
    # 8  message_count   (derived via LEFT JOIN),
    # 9  archived, 10 is_co_session, 11 ephemeral,
    # 12 sandbox_id, 13 runner_pid, 14 sandbox_paused_at,
    # 15 relay_protocol_version, 16 agent_id, 17 pinned_at
    return ChatSession(
        id=row[0],
        user_email=row[1],
        surface=Surface(row[2]),
        slack_channel_id=row[3],
        slack_thread_ts=row[4],
        title=row[5],
        started_at=row[6],
        last_message_at=row[7],
        message_count=int(row[8]) if row[8] is not None else 0,
        archived=bool(row[9]),
        is_co_session=bool(row[10]),
        ephemeral=bool(row[11]),
        sandbox_id=row[12],
        runner_pid=int(row[13]) if row[13] is not None else None,
        sandbox_paused_at=row[14],
        relay_protocol_version=int(row[15]) if row[15] is not None else None,
        agent_id=row[16],
        pinned_at=row[17],
    )


# Session columns derived via LEFT JOIN to compute live stats.
# DuckDB 1.5.3 FK+index bug prevents UPDATE on chat_sessions after any
# INSERT into chat_messages — so message_count / last_message_at are never
# stored; they are always computed from chat_messages at read time.
_SESSION_SELECT = (
    "SELECT s.id, s.user_email, s.surface, s.slack_channel_id, s.slack_thread_ts, "
    "s.title, s.started_at, "
    "MAX(m.created_at) AS last_message_at, "
    "COUNT(m.id) AS message_count, "
    "s.archived, s.is_co_session, s.ephemeral, "
    # Sandbox pause/resume refs — NOT indexed (DuckDB 1.5.3 FK+index bug).
    "s.sandbox_id, s.runner_pid, s.sandbox_paused_at, s.relay_protocol_version, "
    # Owning agent profile — NOT indexed (same DuckDB 1.5.3 FK+index bug).
    "s.agent_id, "
    # Pin marker — NOT indexed, and unlike the columns above this one is
    # actually UPDATEd post-INSERT, so indexing it would be the FK+index bug.
    "s.pinned_at "
    "FROM chat_sessions s "
    "LEFT JOIN chat_messages m ON m.session_id = s.id"
)
#: Stands in for a NULL `pinned_at` / `last_message_at` in both the
#: ordering and the keyset predicate — below every real timestamp, so a
#: NULL sorts last under DESC exactly as `NULLS LAST` did, while staying a
#: plain comparable value a row comparison can use. Naive here to match the
#: DuckDB columns; the Postgres sibling has its own, tz-aware.
_NULL_TS_SENTINEL = datetime(1, 1, 1)  # noqa: DTZ001 — naive, matching this backend's TIMESTAMP columns

#: Serializes the three statements that change a conversation's LIFECYCLE on
#: the DuckDB backend — archive, restore, and the conditional permanent
#: delete. DuckDB's FK check does not see the child deletes of the same open
#: transaction, so the delete cannot be one atomic statement sequence: it has
#: to remove `chat_messages`/`chat_session_participants` before it can remove
#: the parent, and a restore landing in that gap used to leave a LIVE
#: conversation with no transcript (Devin Review on #2529, round 11).
#:
#: A process-wide lock is the whole answer here and not a half-measure: this
#: backend is single-process BY CONSTRUCTION (see this module's docstring —
#: DuckDB app-state is the single-worker deploy, one writer), so "every
#: mutator in the process" is every mutator there is. The Postgres backend,
#: which is the canonical one and the only multi-process one, needs no lock:
#: its conditional delete is one statement.
_SESSION_LIFECYCLE_LOCK = threading.RLock()
_STEERING_MUTATION_LOCK = threading.RLock()

_AGENT_USED_SQL = (
    "SELECT 1 FROM chat_sessions s WHERE s.agent_id = ? "
    "AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = s.id AND m.role = 'user') LIMIT 1"
)

_SESSION_GROUP = (
    " GROUP BY s.id, s.user_email, s.surface, s.slack_channel_id, s.slack_thread_ts, "
    "s.title, s.started_at, s.archived, s.is_co_session, s.ephemeral, "
    "s.sandbox_id, s.runner_pid, s.sandbox_paused_at, s.relay_protocol_version, "
    "s.agent_id, s.pinned_at"
)


class ChatRepository:
    """Dual-backend chat repository.

    On DuckDB (the default / single-worker deploy) it runs the in-process
    SQL below directly against the passed connection. When the active
    backend is Postgres (``use_pg()`` — side-car or cloud deploys) it
    delegates every operation to the per-table Postgres repositories under
    ``src/repositories/*_pg.py``; the DuckDB ``conn`` is then unused.

    Public method signatures and return types are identical across both
    backends so callers (app/chat/manager.py, app/api/*, services/slack_bot/*)
    never branch on backend.
    """

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self._conn = conn
        # Postgres delegates — populated only when the active backend is PG.
        self._sessions_pg = None
        self._messages_pg = None
        self._workdirs_pg = None
        self._participants_pg = None
        try:
            from src.repositories import use_pg

            if use_pg():
                from src.db_pg import get_engine
                from src.repositories.chat_messages_pg import ChatMessagePgRepository
                from src.repositories.chat_sessions_pg import ChatSessionPgRepository
                from src.repositories.user_workdirs_pg import UserWorkdirPgRepository
                from src.repositories.chat_session_participants_pg import (
                    ChatSessionParticipantPgRepository,
                )

                engine = get_engine()
                self._sessions_pg = ChatSessionPgRepository(engine)
                self._messages_pg = ChatMessagePgRepository(engine)
                self._workdirs_pg = UserWorkdirPgRepository(engine)
                self._participants_pg = ChatSessionParticipantPgRepository(engine)
        except Exception:
            # If backend detection or engine construction fails, fall back to
            # the DuckDB path bound to the passed connection.
            self._sessions_pg = None
            self._messages_pg = None
            self._workdirs_pg = None
            self._participants_pg = None

    @property
    def _conn(self) -> Any:
        if self._shared_conn is None:
            return None
        cursor = getattr(self._thread_cursors, "cursor", None)
        if cursor is None:
            cursor = self._shared_conn.cursor()
            self._thread_cursors.cursor = cursor
        return cursor

    @_conn.setter
    def _conn(self, conn: duckdb.DuckDBPyConnection | None) -> None:
        self._shared_conn = conn
        self._thread_cursors = threading.local()

    # --- sessions ----------------------------------------------------------

    def create_session(
        self,
        *,
        user_email: str,
        surface: Surface,
        slack_channel_id: Optional[str] = None,
        slack_thread_ts: Optional[str] = None,
        title: Optional[str] = None,
        agent_id: Optional[str] = None,
        session_id: Optional[str] = None,
        profile: Optional[str] = None,
        profile_subject_id: Optional[str] = None,
        delegation_depth: int = 0,
        profile_context: Optional[dict] = None,
        origin: Optional[str] = None,
        memory_off: bool = False,
        delegated_from: str | None = None,
        private: bool = False,
    ) -> ChatSession:
        """``session_id`` lets a caller own the id instead of taking a
        generated ``chat_<hex>`` one. Needed when an external turn engine
        shares the row's key and constrains its shape: the embedded
        ``kai-agent`` engine stores the chat id in a Postgres ``uuid`` column,
        so ``chat_<hex>`` is rejected outright and the two sides could not key
        off one value (``app/api/kai.py``). Omitted ⇒ generated, as before.

        ``profile_context`` (0171) is the companion binding; see the Postgres
        repository. On the frozen DuckDB backend it is REFUSED, not dropped.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.create_session(
                user_email=user_email,
                surface=surface,
                slack_channel_id=slack_channel_id,
                slack_thread_ts=slack_thread_ts,
                title=title,
                agent_id=agent_id,
                session_id=session_id,
                profile=profile,
                profile_subject_id=profile_subject_id,
                delegation_depth=delegation_depth,
                profile_context=profile_context,
                origin=origin,
                memory_off=memory_off,
                delegated_from=delegated_from,
                private=private,
            )
        if private:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("private chat sessions")
        if memory_off:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("a conversation without memory (chat_sessions.memory_off)")
        if profile_context is not None:
            # A3: no `profile_context` column here and none coming. Unlike
            # the 0145 marker below, this one cannot be dropped: a companion
            # session (Ask Agnes in Artifacts) exists only through its
            # binding — without it the row would spawn as an ordinary
            # full-tool chat wearing the companion's name. Typed refusal,
            # translated to a clean 501 by app/main.py; no row is written.
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("artifact companion chat (chat_sessions.profile_context)")
        # DuckDB app-state is frozen (A3): `chat_sessions` there has no
        # `profile` column and gains none, so the marker is accepted and
        # dropped. The same holds for `delegation_depth`: it reads back None
        # here and ChatManager keeps it in-process instead (fail closed for an
        # agent-API session it did not create — ChatManager._delegation_depth_of). Everything it drives — the rail's exclusion, the builder
        # finding its conversation again — then reads as "not a builder
        # session", which is this backend's behaviour before 0145.
        chat_id = validate_chat_session_id(session_id) if session_id else _gen_id("chat")
        now = datetime.now(timezone.utc)
        self._conn.execute(
            "INSERT INTO chat_sessions "
            "(id, user_email, surface, slack_channel_id, slack_thread_ts, title, "
            "started_at, last_message_at, message_count, archived, agent_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, FALSE, ?)",
            [chat_id, user_email, surface.value, slack_channel_id, slack_thread_ts, title, now, agent_id],
        )
        fetched = self.get_session(chat_id)
        assert fetched is not None
        return fetched

    @property
    def profile_context_supported(self) -> bool:
        """Whether this backend stores ``chat_sessions.profile_context`` — the
        companion binding (0171). False on the frozen DuckDB app-state
        backend, where no companion session can exist (``create_session``
        refuses one with ``RequiresPostgresBackend``); a route that only
        makes sense for a companion checks this first and answers the same
        typed 501 rather than a misleading "not a companion"."""
        return self._sessions_pg is not None

    def get_session(self, chat_id: str) -> Optional[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.get_session(chat_id)
        row = self._conn.execute(
            _SESSION_SELECT + " WHERE s.id = ?" + _SESSION_GROUP,
            [chat_id],
        ).fetchone()
        return _row_to_session(row) if row else None

    def list_runtime_migration_sessions(self) -> list[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.list_runtime_migration_sessions()
        rows = self._conn.execute(_SESSION_SELECT + _SESSION_GROUP + " ORDER BY s.id").fetchall()
        return [_row_to_session(row) for row in rows]

    def list_sessions(
        self,
        user_email: str,
        *,
        include_archived: bool = False,
        archived_only: bool = False,
        after: tuple | None = None,
        limit: int | None = None,
        include_profiled: bool = False,
        hide_agent_threads: tuple[str, ...] = (),
    ) -> list[ChatSession]:
        """The caller's conversations, pinned first then by last message.

        A builder conversation (``profile`` set, 0145) is NOT one of them: it
        belongs to the agent or package it is building, which is where it is
        reachable from, and listing it here put four "Agent builder · Untitled"
        rows in one user's rail. ``include_profiled=True`` is for the callers
        that enumerate SESSIONS rather than show a history — cross-gateway
        ownership, which must see every live session or it routes a builder
        turn to the wrong gateway. The DuckDB backend has no marker to filter
        on and lists everything, as before.

        `archived_only`, `after` and `limit` are the paging contract
        `GET /api/chat/sessions` needs (Devin Review on #2529, round 9): one
        page used to mean loading and sorting the caller's WHOLE history in
        Python. `after` is the previous page's ordering key —
        `(pinned_at, last_message_at, started_at, id)`, any of the first two
        possibly `None` — and rows are returned strictly after it in this
        list's own order.

        The NULL handling is a COALESCE to a sentinel below every real
        timestamp rather than `NULLS LAST`, so the boundary comparison and
        the ordering are the SAME expression — with `NULLS LAST` in the
        ORDER BY and a row comparison in the predicate the two would
        disagree about where a NULL sits. `s.id` closes the order, which is
        what makes a keyset cursor a position rather than a guess.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.list_sessions(
                user_email,
                include_profiled=include_profiled,
                hide_agent_threads=hide_agent_threads,
                include_archived=include_archived,
                archived_only=archived_only,
                after=after,
                limit=limit,
            )
        where = " WHERE s.user_email = ?"
        params: list = [user_email]
        if archived_only:
            where += " AND s.archived = TRUE"
        elif not include_archived:
            where += " AND s.archived = FALSE"
        sentinel = _NULL_TS_SENTINEL
        having = ""
        if after is not None:
            # `MAX(m.created_at)` is an aggregate here, so the keyset
            # predicate belongs in HAVING, not WHERE.
            having = (
                " HAVING (COALESCE(s.pinned_at, ?), COALESCE(MAX(m.created_at), ?), s.started_at, s.id)"
                " < (COALESCE(?, ?), COALESCE(?, ?), ?, ?)"
            )
            a_pinned, a_last, a_started, a_id = after
            params += [sentinel, sentinel, a_pinned, sentinel, a_last, sentinel, a_started, a_id]
        order = (
            " ORDER BY COALESCE(s.pinned_at, ?) DESC, COALESCE(MAX(m.created_at), ?) DESC, s.started_at DESC, s.id DESC"
        )
        params += [sentinel, sentinel]
        q = _SESSION_SELECT + where + _SESSION_GROUP + having + order
        if limit is not None:
            q += " LIMIT ?"
            params.append(int(limit))
        rows = self._conn.execute(q, params).fetchall()
        return [_row_to_session(r) for r in rows]

    def get_slack_dm_session(self, slack_channel_id: str) -> Optional[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.get_slack_dm_session(slack_channel_id)
        # intentional: no await between SELECT and INSERT — Slack uniqueness without DB partial unique index
        row = self._conn.execute(
            _SESSION_SELECT
            + " WHERE s.surface = 'slack_dm' AND s.slack_channel_id = ? AND s.archived = FALSE"
            + _SESSION_GROUP,
            [slack_channel_id],
        ).fetchone()
        return _row_to_session(row) if row else None

    def get_teams_dm_session(self, user_email: str) -> Optional[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.get_teams_dm_session(user_email)
        row = self._conn.execute(
            _SESSION_SELECT
            + " WHERE s.surface = 'teams_dm' AND s.user_email = ? AND s.archived = FALSE"
            + _SESSION_GROUP
            + " ORDER BY s.started_at DESC, s.id DESC LIMIT 1",
            [user_email],
        ).fetchone()
        return _row_to_session(row) if row else None

    def get_slack_thread_session(
        self,
        slack_channel_id: str,
        slack_thread_ts: str,
        user_email: Optional[str] = None,
    ) -> Optional[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.get_slack_thread_session(slack_channel_id, slack_thread_ts, user_email)
        # intentional: no await between SELECT and INSERT — Slack uniqueness without DB partial unique index
        params: list[Any] = [slack_channel_id, slack_thread_ts]
        user_clause = ""
        if user_email is not None:
            user_clause = " AND s.user_email = ?"
            params.append(user_email)
        row = self._conn.execute(
            _SESSION_SELECT
            + " WHERE s.surface = 'slack_thread'"
            + " AND s.slack_channel_id = ? AND s.slack_thread_ts = ? AND s.archived = FALSE"
            + user_clause
            + _SESSION_GROUP
            + " ORDER BY s.started_at, s.id LIMIT 1",
            params,
        ).fetchone()
        return _row_to_session(row) if row else None

    def archive_session(self, chat_id: str) -> None:
        """Put a conversation away — and UNPIN it, because the two states
        contradict each other.

        A pin means "keep this at the top of my list"; archiving means "this is
        not in my list". A row that is both is a state nothing can act on
        coherently: the rail (the only surface a pin positions anything on) lists
        no archived rows, so the pin has no effect there, while /chats would show
        a pinned row wearing an ARCHIVED badge and offer a "Pinned only" filter
        that returns it. Clearing the pin here is what keeps the invariant true
        at the source rather than papering over it per surface.

        `restore_session` deliberately does NOT put the pin back: the pin is
        gone, and re-pinning a restored conversation is one click for whoever
        wants it — guessing on their behalf would resurrect a position they may
        have long stopped wanting.
        """
        if self._sessions_pg is not None:
            self._sessions_pg.archive_session(chat_id)
            return
        with _SESSION_LIFECYCLE_LOCK:
            self._conn.execute(
                "UPDATE chat_sessions SET archived = TRUE, pinned_at = NULL WHERE id = ?",
                [chat_id],
            )

    def restore_session(self, chat_id: str) -> None:
        """Un-archive a session — the way back from the Chats page's Archived
        filter.

        ``archive_session`` has always been a soft delete (``archived = TRUE``),
        but until the Chats page there was no surface that listed archived rows,
        so there was nothing to restore them FROM and no route back. Idempotent:
        restoring a live session is a no-op UPDATE.

        Safe post-``chat_messages`` like ``set_title`` / ``set_pinned``:
        ``archived`` is not part of any secondary index on ``chat_sessions`` (see
        the module docstring's DuckDB 1.5.3 FK+index note).
        """
        if self._sessions_pg is not None:
            self._sessions_pg.restore_session(chat_id)
            return
        with _SESSION_LIFECYCLE_LOCK:
            self._conn.execute("UPDATE chat_sessions SET archived = FALSE WHERE id = ?", [chat_id])

    def restore_session_if_archived(self, chat_id: str) -> bool:
        """Un-archive ``chat_id`` only if it IS archived. Returns whether this
        call changed anything.

        The self-healing half of the empty-session GC fix: archiving is
        decided from "this conversation has no messages *right now*", and
        every such decision races the message that is about to arrive. When
        it loses, the row is archived AND has turns — a conversation missing
        from its owner's history with nothing that ever puts it back, which
        is how one disappeared for good. A user message arriving for an
        archived session says the race was lost, so the session comes back.

        Conditional rather than a plain ``restore_session`` so the normal
        path (a live conversation, not archived) is a read and no write at
        all, and so the caller can log the one case that means something.
        A deliberate archive is unaffected: it kills the sandbox, so no
        further user message can arrive on it.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.restore_session_if_archived(chat_id)
        with _SESSION_LIFECYCLE_LOCK:
            row = self._conn.execute("SELECT archived FROM chat_sessions WHERE id = ?", [chat_id]).fetchone()
            if row is None or not row[0]:
                return False
            self._conn.execute("UPDATE chat_sessions SET archived = FALSE WHERE id = ?", [chat_id])
            return True

    def hard_delete_session(self, chat_id: str, *, require_archived: bool = False) -> bool:
        """Permanently delete ONE session and its messages. Returns whether a
        row was there to delete.

        The single-session sibling of ``hard_delete_user_sessions`` (the
        account-wipe path), added for the Chats page: with Archive now a
        reversible state of its own, Delete has to mean something different from
        it, and "delete" that leaves the row in the table is the kind of promise
        a UI must not make.

        ``require_archived=True`` makes the condition part of the DELETE
        itself and returns ``False`` when it did not hold (Devin Review on
        #2529, round 10). Checking `archived` in the route and deleting
        afterwards cannot be made safe: the sandbox teardown between the two
        is awaited, so another request can restore the conversation in the
        gap and the delete then erases a LIVE one. Re-checking narrows the
        window; only deciding it inside the statement closes it.

        Child rows go first in the same order the account-wipe uses — DuckDB has
        no ``ON DELETE CASCADE``, so the FKs on ``chat_session_participants``
        and ``chat_messages`` would block the parent delete while either exists.
        That ordering is why this backend takes `_SESSION_LIFECYCLE_LOCK`
        (Devin Review on #2529, round 11). DuckDB's FK check does not see
        the child deletes of the same open transaction, so the children
        cannot be removed inside a transaction that also removes the parent
        — which left a window where a restore between the archived probe
        and the parent delete kept the conversation but lost its messages.
        Holding the lock across probe + children + parent closes it: archive
        and restore take the same lock, and on this single-process backend
        those are the only writers of `archived` there are. The Postgres
        backend needs no lock — its cascade lets the CONDITIONAL parent
        delete go first, so the decision is one statement and nothing is
        touched when the condition does not hold.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.hard_delete_session(chat_id, require_archived=require_archived)
        probe = "SELECT 1 FROM chat_sessions WHERE id = ?"
        if require_archived:
            probe += " AND archived = TRUE"
        parent_sql = "DELETE FROM chat_sessions WHERE id = ?"
        if require_archived:
            parent_sql += " AND archived = TRUE"
        parent_sql += " RETURNING id"
        with _SESSION_LIFECYCLE_LOCK:
            if self._conn.execute(probe, [chat_id]).fetchone() is None:
                return False
            self._conn.execute("DELETE FROM chat_session_participants WHERE session_id = ?", [chat_id])
            self._conn.execute("DELETE FROM chat_messages WHERE session_id = ?", [chat_id])
            # `chat_message_feedback` is Postgres-only today (migration 0117;
            # the feedback endpoint answers a typed 501 on this backend), and
            # on Postgres the FK added in 0130 cascades. Cleared here anyway,
            # inside the same lifecycle-locked sequence, so the two backends
            # agree the moment this backend ever grows the table — a person's
            # free-text comment about a conversation must not outlive it
            # (Devin Review on #2529, round 20).
            try:
                self._conn.execute("DELETE FROM chat_message_feedback WHERE session_id = ?", [chat_id])
            except duckdb.Error:
                pass  # no such table on this backend
            return bool(self._conn.execute(parent_sql, [chat_id]).fetchall())

    def escalate_origin(
        self, chat_id: str, origin: str, *, keep: tuple[str, ...], unless_private: bool = False
    ) -> bool:
        if self._sessions_pg is not None:
            return self._sessions_pg.escalate_origin(chat_id, origin, keep=keep, unless_private=unless_private)
        return unless_private

    def claim_private(
        self,
        chat_id: str,
        user_id: str,
        *,
        allowed_origins: list[str],
        legacy_surfaces: list[str],
        legacy_slack: str,
        refused_origins: list[str] | None = None,
        mark_repository: bool = False,
    ) -> list[str] | None:
        if self._sessions_pg is None:
            from src.repository_errors import RequiresPostgresBackend

            raise RequiresPostgresBackend("private chat sessions")
        return self._sessions_pg.claim_private(
            chat_id,
            user_id,
            allowed_origins=allowed_origins,
            legacy_surfaces=legacy_surfaces,
            legacy_slack=legacy_slack,
            refused_origins=refused_origins,
            mark_repository=mark_repository,
        )

    def mark_repository_touched(self, chat_ids: list[str]) -> None:
        if self._sessions_pg is not None:
            self._sessions_pg.mark_repository_touched(chat_ids)

    def record_shared_reads(self, chat_id: str, owner_user_id: str, paths: list[str]) -> None:
        if self._sessions_pg is not None:
            self._sessions_pg.record_shared_reads(chat_id, owner_user_id, paths)

    def set_model(self, chat_id: str, model: str | None) -> None:
        if self._sessions_pg is not None:
            self._sessions_pg.set_model(chat_id, model)

    def shared_reads(self, chat_id: str) -> dict[str, list[str]]:
        return self._sessions_pg.shared_reads(chat_id) if self._sessions_pg is not None else {}

    def repository_touched_ids(self, chat_ids: list[str]) -> set[str]:
        if self._sessions_pg is None:
            return set()
        return self._sessions_pg.repository_touched_ids(chat_ids)

    def may_claim_private(
        self,
        chat_id: str,
        user_id: str,
        *,
        allowed_origins: list[str],
        legacy_surfaces: list[str],
        legacy_slack: str,
        refused_origins: list[str],
    ) -> bool:
        if self._sessions_pg is None:
            return False
        return self._sessions_pg.may_claim_private(
            chat_id,
            user_id,
            allowed_origins=allowed_origins,
            legacy_surfaces=legacy_surfaces,
            legacy_slack=legacy_slack,
            refused_origins=refused_origins,
        )

    def mark_shared(self, chat_id: str, origin: str, *, keep: tuple[str, ...]) -> bool:
        if self._sessions_pg is not None:
            return self._sessions_pg.mark_shared(chat_id, origin, keep=keep)
        return True

    def set_title(self, chat_id: str, title: str) -> None:
        """Persist a new title for a session. Safe to call after
        ``chat_messages`` rows exist — ``title`` is not part of any
        secondary index on ``chat_sessions``, so it's not subject to the
        DuckDB 1.5.3 FK+index bug that prevents UPDATE of
        ``last_message_at`` / ``message_count``.

        Used by the auto-title path (Haiku-generated title after the
        first assistant turn) and would also be the home for any future
        inline-rename UI."""
        if self._sessions_pg is not None:
            self._sessions_pg.set_title(chat_id, title)
            return
        self._conn.execute("UPDATE chat_sessions SET title = ? WHERE id = ?", [title, chat_id])

    def set_title_if_unset(self, chat_id: str, title: str) -> bool:
        """Set ``title`` only while the session still has none. Returns
        ``True`` if this call wrote it, ``False`` if a title was already there
        (or the session is gone).

        The auto-title task's write: it checks for a title before scheduling,
        then awaits the model for up to several seconds — during which the
        user may rename the chat (``PUT /api/chat/sessions/{id}/title``). A
        plain ``set_title`` afterwards would replace the user's choice with
        the model's; the conditional UPDATE makes "fill only if still empty"
        atomic on both backends."""
        if self._sessions_pg is not None:
            return self._sessions_pg.set_title_if_unset(chat_id, title)
        # No RETURNING: on DuckDB 1.5.x an UPDATE ... RETURNING on a row that
        # chat_messages already references trips the FK+index limitation the
        # docstring of set_title describes (the plain UPDATE does not). DuckDB
        # answers a bare UPDATE with one row holding the affected-row count.
        try:
            row = self._conn.execute(
                "UPDATE chat_sessions SET title = ? WHERE id = ? AND (title IS NULL OR title = '')",
                [title, chat_id],
            ).fetchone()
        except Exception:
            # Never let the count read take the auto-title task down. Decide
            # by re-reading the row: the UPDATE may well have landed.
            logger.debug("set_title_if_unset: affected-row read failed for %s; re-reading", chat_id, exc_info=True)
            current = self.get_session(chat_id)
            return current is not None and current.title == title
        return bool(row and row[0])

    def set_pinned(self, chat_id: str, pinned: bool) -> None:
        """Pin (or unpin) a conversation so the history panel keeps it on top.

        ``pinned=True`` stamps ``pinned_at`` with now; ``pinned=False`` clears it
        back to NULL. Re-pinning an already-pinned session re-stamps it, which
        moves it to the front of the Pinned group — the same "most recent action
        wins" ordering the rest of the list uses.

        Safe to call after ``chat_messages`` rows exist: ``pinned_at`` is not
        part of any secondary index on ``chat_sessions``, so it dodges the
        DuckDB 1.5.3 FK+index bug (same reasoning as ``set_title`` above — but
        load-bearing here, since pinning happens on conversations that by
        definition already have messages).
        """
        if self._sessions_pg is not None:
            self._sessions_pg.set_pinned(chat_id, pinned)
            return
        self._conn.execute(
            "UPDATE chat_sessions SET pinned_at = ? WHERE id = ?",
            [datetime.now(timezone.utc) if pinned else None, chat_id],
        )

    # --- sandbox pause/resume refs -----------------------------------------
    # The three columns (sandbox_id, runner_pid, sandbox_paused_at) are
    # intentionally NOT indexed — DuckDB 1.5.3 FK+index bug causes a false FK
    # violation when UPDATE touches any indexed column on chat_sessions after
    # chat_messages rows exist. Un-indexed column UPDATEs work fine (proof:
    # set_title above). The paused-TTL reaper query is a plain scan — fine at
    # chat-session cardinality.

    def set_sandbox_ref(self, session_id: str, *, sandbox_id: str, runner_pid: int, fresh_runner: bool = False) -> None:
        if self._sessions_pg is not None:
            self._sessions_pg.set_sandbox_ref(
                session_id, sandbox_id=sandbox_id, runner_pid=runner_pid, fresh_runner=fresh_runner
            )
            return
        self._conn.execute(
            "UPDATE chat_sessions SET relay_protocol_version = CASE "
            "WHEN NOT ? AND sandbox_id = ? AND runner_pid = ? THEN relay_protocol_version ELSE NULL END, "
            "sandbox_id = ?, runner_pid = ?, sandbox_paused_at = NULL WHERE id = ?",
            [fresh_runner, sandbox_id, runner_pid, sandbox_id, runner_pid, session_id],
        )

    def confirm_runner_protocol(
        self,
        session_id: str,
        *,
        sandbox_id: str,
        runner_pid: int,
        version: int,
        owner_gateway: str | None = None,
        owner_generation: int | None = None,
        require_not_quiescing: bool = False,
    ) -> bool:
        if self._sessions_pg is not None:
            return self._sessions_pg.confirm_runner_protocol(
                session_id,
                sandbox_id=sandbox_id,
                runner_pid=runner_pid,
                version=version,
                owner_gateway=owner_gateway,
                owner_generation=owner_generation,
                require_not_quiescing=require_not_quiescing,
            )
        if (
            owner_gateway is not None
            or owner_generation is not None
            or require_not_quiescing
            or version in (4, 5)
            or sandbox_id.startswith("copilot-gateway:")
        ):
            return False
        return (
            self._conn.execute(
                "UPDATE chat_sessions SET relay_protocol_version = ? "
                "WHERE id = ? AND sandbox_id = ? AND runner_pid = ? "
                "AND ? <> 0 AND (relay_protocol_version IS NULL OR relay_protocol_version NOT IN (0, 4, 5) OR ? = 4) "
                "AND (? <> 4 OR relay_protocol_version IN (0, 4))",
                [version, session_id, sandbox_id, runner_pid, version, version, version],
            ).fetchone()[0]
            == 1
        )

    def hold_runner_owner(
        self,
        session_id: str,
        *,
        owner_gateway: str,
        owner_generation: int,
        lock_ref: tuple[str, int, int] | None = None,
        retirement: bool = False,
        require_expired: bool = False,
    ) -> Any:
        if self._sessions_pg is not None:
            return self._sessions_pg.hold_runner_owner(
                session_id,
                owner_gateway=owner_gateway,
                owner_generation=owner_generation,
                lock_ref=lock_ref,
                retirement=retirement,
                require_expired=require_expired,
            )
        return None

    def reserve_gateway_ref(
        self,
        session_id: str,
        *,
        executor_ref: str,
        owner_gateway: str,
        owner_generation: int,
        expected_ref: tuple[str | None, int | None, int | None],
        capacity: int,
    ) -> str:
        if self._sessions_pg is None:
            return "fenced"
        return self._sessions_pg.reserve_gateway_ref(
            session_id,
            executor_ref=executor_ref,
            owner_gateway=owner_gateway,
            owner_generation=owner_generation,
            expected_ref=expected_ref,
            capacity=capacity,
        )

    def bind_gateway_pid(
        self,
        session_id: str,
        *,
        executor_ref: str,
        runner_pid: int,
        owner_gateway: str,
        owner_generation: int,
    ) -> bool:
        if self._sessions_pg is None:
            return False
        return self._sessions_pg.bind_gateway_pid(
            session_id,
            executor_ref=executor_ref,
            runner_pid=runner_pid,
            owner_gateway=owner_gateway,
            owner_generation=owner_generation,
        )

    def compare_and_set_runner_ref(
        self,
        session_id: str,
        *,
        sandbox_id: str | None,
        runner_pid: int | None,
        expected_sandbox_id: str | None,
        expected_runner_pid: int | None,
        owner_gateway: str | None = None,
        owner_generation: int | None = None,
        expected_protocol_version: int | None = None,
        new_protocol_version: int | None = None,
    ) -> bool:
        if self._sessions_pg is not None:
            return self._sessions_pg.compare_and_set_runner_ref(
                session_id,
                sandbox_id=sandbox_id,
                runner_pid=runner_pid,
                expected_sandbox_id=expected_sandbox_id,
                expected_runner_pid=expected_runner_pid,
                owner_gateway=owner_gateway,
                owner_generation=owner_generation,
                expected_protocol_version=expected_protocol_version,
                new_protocol_version=new_protocol_version,
            )
        if new_protocol_version is not None:
            if type(new_protocol_version) is not int or new_protocol_version != 0:
                raise ValueError("Only a pending fast contract may be published with new runner references")
            return False
        if owner_gateway is not None or owner_generation is not None:
            return False
        return (
            self._conn.execute(
                "UPDATE chat_sessions SET sandbox_id = ?, runner_pid = ?, sandbox_paused_at = NULL, "
                "relay_protocol_version = NULL WHERE id = ? AND sandbox_id IS NOT DISTINCT FROM ? "
                "AND runner_pid IS NOT DISTINCT FROM ? AND relay_protocol_version IS NOT DISTINCT FROM ?",
                [
                    sandbox_id,
                    runner_pid,
                    session_id,
                    expected_sandbox_id,
                    expected_runner_pid,
                    expected_protocol_version,
                ],
            ).fetchone()[0]
            == 1
        )

    def clear_sandbox_ref(self, session_id: str) -> None:
        """Wipe all three sandbox columns plus relay_protocol_version —
        called on real kill/error teardown."""
        if self._sessions_pg is not None:
            self._sessions_pg.clear_sandbox_ref(session_id)
            return
        self._conn.execute(
            "UPDATE chat_sessions SET sandbox_id = NULL, runner_pid = NULL, sandbox_paused_at = NULL, "
            "relay_protocol_version = NULL WHERE id = ?",
            [session_id],
        )

    def set_sandbox_paused_at(self, session_id: str, paused_at: Optional[datetime]) -> None:
        """Set or clear the paused timestamp. Pass None to clear (resume path)."""
        if self._sessions_pg is not None:
            self._sessions_pg.set_sandbox_paused_at(session_id, paused_at)
            return
        self._conn.execute(
            "UPDATE chat_sessions SET sandbox_paused_at = ? WHERE id = ?",
            [paused_at, session_id],
        )

    def list_paused_sessions(self, *, paused_before: datetime) -> list[ChatSession]:
        """Return sessions whose sandbox_paused_at is set and older than paused_before."""
        if self._sessions_pg is not None:
            return self._sessions_pg.list_paused_sessions(paused_before=paused_before)
        rows = self._conn.execute(
            _SESSION_SELECT + " WHERE s.sandbox_paused_at IS NOT NULL AND s.sandbox_paused_at < ?" + _SESSION_GROUP,
            [paused_before],
        ).fetchall()
        return [_row_to_session(r) for r in rows]

    def list_recently_active(self, *, limit: int = 200) -> list[ChatSession]:
        """Sessions with at least one message, most-recently-active first,
        capped at *limit*. Cross-user (no owner filter) — same shape as
        ``list_paused_sessions`` above, just ordered/capped instead of
        filtered on the pause marker.

        Used by the session-pipeline chat-export sweep
        (``services/session_pipeline/runner.py``, F4 — audit-full-coverage
        plan) to find export candidates without an O(users) fan-out over
        every registered user.

        A seeded system identity's sessions are left out before the cap,
        like the Postgres sibling does (see its docstring for why) -- on
        the canonical e-mail list alone, the frozen DuckDB ``users`` table
        having no ``kind`` column.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.list_recently_active(limit=limit)
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS

        placeholders = ",".join("?" for _ in SYSTEM_IDENTITY_EMAILS)
        rows = self._conn.execute(
            _SESSION_SELECT
            + f" WHERE lower(s.user_email) NOT IN ({placeholders})"
            + _SESSION_GROUP
            + " HAVING COUNT(m.id) > 0 ORDER BY last_message_at DESC LIMIT ?",
            [*SYSTEM_IDENTITY_EMAILS, limit],
        ).fetchall()
        return [_row_to_session(r) for r in rows]

    def list_completed_between(
        self,
        since: datetime,
        until: datetime,
        *,
        surfaces: Optional[tuple[str, ...]] = None,
        agent_id: Optional[str] = None,
        limit: int = 50,
        after: Optional[tuple[datetime, str]] = None,
    ) -> list[dict]:
        """See ``ChatSessionPgRepository.list_completed_between``'s
        docstring -- same page shape (lean id/surface/agent_id/user_email/
        last_message_at dicts), same "completed by last_message_at falling
        in [since, until)" rule, same ``(last_message_at, id)`` ascending
        keyset.

        DuckDB has no stored ``last_message_at`` (see module docstring): a
        CTE derives it the same way ``_SESSION_SELECT`` does, and every
        filter/keyset clause below reads that derived column rather than a
        table one.

        A seeded system identity's sessions are left out in the query, like
        the Postgres sibling does (see its docstring for the keyset reason).
        The frozen DuckDB ``users`` table has no ``kind`` column, so this
        side matches on the canonical e-mail list alone -- exactly the
        fallback ``src.service_accounts.is_system_identity`` itself takes on
        a DuckDB row.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.list_completed_between(
                since, until, surfaces=surfaces, agent_id=agent_id, limit=limit, after=after
            )
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS

        clauses = [
            "last_message_at IS NOT NULL",
            "last_message_at >= ?",
            "last_message_at < ?",
            f"lower(user_email) NOT IN ({','.join('?' for _ in SYSTEM_IDENTITY_EMAILS)})",
        ]
        params: list = [since, until, *SYSTEM_IDENTITY_EMAILS]
        if surfaces:
            clauses.append("surface = ANY(?)")
            params.append(list(surfaces))
        if agent_id is not None:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if after is not None:
            after_ts, after_id = after
            clauses.append("(last_message_at, id) > (?, ?)")
            params.extend([after_ts, after_id])
        query = (
            "WITH agg AS ("
            "SELECT s.id AS id, s.surface AS surface, s.agent_id AS agent_id, "
            "s.user_email AS user_email, MAX(m.created_at) AS last_message_at "
            "FROM chat_sessions s LEFT JOIN chat_messages m ON m.session_id = s.id "
            "GROUP BY s.id, s.surface, s.agent_id, s.user_email"
            ") SELECT id, surface, agent_id, user_email, last_message_at FROM agg WHERE "
            + " AND ".join(clauses)
            + " ORDER BY last_message_at ASC, id ASC LIMIT ?"
        )
        params.append(limit)
        rows = self._conn.execute(query, params).fetchall()
        return [
            {"id": r[0], "surface": r[1], "agent_id": r[2], "user_email": r[3], "last_message_at": r[4]} for r in rows
        ]

    def get_message_by_client_msg_id(self, session_id: str, client_msg_id: str) -> Optional[ChatMessage]:
        """The user row a web submit landed as, or ``None`` (migration 0133,
        Postgres-only). The frozen DuckDB backend has no column to look up:
        ``None`` there means "not known", which the manager reads as "not
        confirmed" — the conservative answer."""
        if self._messages_pg is not None:
            return self._messages_pg.get_message_by_client_msg_id(session_id, client_msg_id)
        return None

    def get_first_user_message(self, chat_id: str) -> Optional[str]:
        """First user-role message content in a session (oldest by
        ``created_at``), or ``None`` if the session has no user turns yet.

        Used as the auto-title prompt: the first user message captures
        the topic better than any later turn (which is usually a
        follow-up / refinement)."""
        if self._messages_pg is not None:
            return self._messages_pg.get_first_user_message(chat_id)
        row = self._conn.execute(
            "SELECT content FROM chat_messages WHERE session_id = ? AND role = 'user' ORDER BY created_at ASC LIMIT 1",
            [chat_id],
        ).fetchone()
        return row[0] if row else None

    def archive_empty_user_sessions(
        self,
        user_email: str,
        *,
        surface: Optional[Surface] = None,
        exclude_ids: Optional[Collection[str]] = None,
    ) -> int:
        """Soft-archive every empty (zero-message) session owned by
        ``user_email``, except ``exclude_ids``. Returns the number archived.

        Called from ``POST /api/chat/sessions`` so clicking "+ New
        chat" repeatedly never accumulates Untitled-chat orphans in
        the sidebar.

        ``surface`` scopes the GC — pass ``Surface.WEB`` so a web
        click doesn't also nuke the user's empty Slack DM/thread
        placeholders, which the manager intentionally keeps around
        keyed by channel/thread id for re-attach. ``None`` (default)
        archives across every surface.

        ``exclude_ids`` is every session this sweep must not touch: the
        one the caller just created, plus the ones the caller knows
        somebody currently has OPEN. "Empty" is a property
        of this instant, not of the conversation: a second browser tab
        holds a live session that has not been typed into yet, and
        archiving it stranded a conversation that then filled up with
        real turns and never appeared in its owner's history again
        (nothing un-archives on its own). A caller with no way to know
        what is live may pass just the new id, as before.

        Implementation: a single UPDATE filtered by the same LEFT JOIN
        used in ``_SESSION_SELECT`` so we only touch sessions with
        zero messages. ``archived = FALSE`` in the WHERE keeps the
        count accurate (don't re-archive what's already archived).
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.archive_empty_user_sessions(user_email, surface=surface, exclude_ids=exclude_ids)
        params: list = [user_email]
        surface_clause = ""
        if surface is not None:
            surface_clause = " AND s.surface = ?"
        sql = (
            "UPDATE chat_sessions SET archived = TRUE "
            "WHERE user_email = ? "
            "  AND archived = FALSE "
            "  AND id IN ("
            "    SELECT s.id FROM chat_sessions s "
            "    LEFT JOIN chat_messages m ON m.session_id = s.id "
            "    WHERE s.user_email = ? AND s.archived = FALSE"
            f"{surface_clause}"
            "    GROUP BY s.id HAVING COUNT(m.id) = 0"
            "  )"
        )
        params.append(user_email)
        if surface is not None:
            params.append(surface.value)
        keep = list(dict.fromkeys(exclude_ids or ()))
        if keep:
            sql += " AND id NOT IN (" + ", ".join("?" for _ in keep) + ")"
            params.extend(keep)
        before = self._conn.execute(
            "SELECT COUNT(*) FROM chat_sessions WHERE user_email = ? AND archived = FALSE",
            [user_email],
        ).fetchone()[0]
        self._conn.execute(sql, params)
        after = self._conn.execute(
            "SELECT COUNT(*) FROM chat_sessions WHERE user_email = ? AND archived = FALSE",
            [user_email],
        ).fetchone()[0]
        return before - after

    def hard_delete_user_sessions(self, user_email: str) -> int:
        if self._sessions_pg is not None:
            return self._sessions_pg.hard_delete_user_sessions(user_email)
        n = self._conn.execute("SELECT COUNT(*) FROM chat_sessions WHERE user_email = ?", [user_email]).fetchone()[0]
        # DuckDB has no ON DELETE CASCADE. Delete participant rows first so
        # the chat_session_participants FK can't block the parent delete.
        self._conn.execute(
            "DELETE FROM chat_session_participants WHERE session_id IN ("
            " SELECT id FROM chat_sessions WHERE user_email = ?)",
            [user_email],
        )
        # FK on chat_messages.session_id blocks parent delete while
        # children exist (DuckDB has no ON DELETE CASCADE — Task 1.1
        # documented this). Delete messages first.
        self._conn.execute(
            "DELETE FROM chat_messages WHERE session_id IN ( SELECT id FROM chat_sessions WHERE user_email = ?)",
            [user_email],
        )
        self._conn.execute("DELETE FROM chat_sessions WHERE user_email = ?", [user_email])
        return n

    # --- messages ----------------------------------------------------------

    def append_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        tool_calls: Optional[list[dict]] = None,
        parts: Optional[list[dict]] = None,
        tokens_in: Optional[int] = None,
        tokens_out: Optional[int] = None,
        cache_read_tokens: Optional[int] = None,
        cache_creation_tokens: Optional[int] = None,
        llm_calls: Optional[int] = None,
        llm_duration_ms: Optional[int] = None,
        llm_ttfb_ms: Optional[int] = None,
        model: Optional[str] = None,
        sender_email: Optional[str] = None,
        turn_id: Optional[str] = None,
        client_msg_id: Optional[str] = None,
        spend_usd: Optional[float] = None,
    ) -> ChatMessage:
        if self._messages_pg is not None:
            return self._messages_pg.append_message(
                session_id=session_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                parts=parts,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
                llm_calls=llm_calls,
                llm_duration_ms=llm_duration_ms,
                llm_ttfb_ms=llm_ttfb_ms,
                model=model,
                sender_email=sender_email,
                turn_id=turn_id,
                client_msg_id=client_msg_id,
                spend_usd=spend_usd,
            )
        # DuckDB app-state path: the two prompt-cache columns (migration
        # 0092), the three completion-timing columns (migration 0117),
        # `turn_id` (migration 0117) and `client_msg_id` (migration 0133)
        # exist only on Postgres — the DuckDB
        # ladder is frozen at FROZEN_DUCKDB_SCHEMA_VERSION and takes no new
        # step, A3. The figures are accepted and dropped rather than
        # refused: recording a turn is the caller's actual job here, and
        # losing an accounting detail must not fail a chat.
        # `cost_breakdown` below reports the gap explicitly instead of
        # serving zeros as if they were measured.
        msg_id = _gen_id("msg")
        now = datetime.now(timezone.utc)
        # DuckDB 1.5.3 bug: updating a column that is part of a secondary
        # index on the parent table triggers a false FK constraint violation
        # if any child rows exist. last_message_at is part of
        # idx_chat_sessions_user(user_email, last_message_at), so
        # UPDATE chat_sessions SET last_message_at = … after any
        # INSERT INTO chat_messages fails. Workaround: don't UPDATE at all
        # — compute last_message_at and message_count at read time via
        # LEFT JOIN (see _SESSION_SELECT). message_count and archived are
        # not indexed and could be UPDATEd safely, but we keep the same
        # read-time-derivation approach for both columns for consistency.
        self._conn.execute(
            "INSERT INTO chat_messages "
            "(id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, model, sender_email, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                msg_id,
                session_id,
                role,
                content,
                json.dumps(tool_calls) if tool_calls else None,
                json.dumps(parts) if parts else None,
                tokens_in,
                tokens_out,
                model,
                sender_email,
                now,
            ],
        )
        return ChatMessage(
            id=msg_id,
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            parts=parts,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            model=model,
            created_at=now,
            sender_email=sender_email,
        )

    def update_steering_outcome(
        self, session_id: str, message_id: str, turn_id: str, client_msg_id: str, status: str, reason: str | None = None
    ) -> dict[str, Any] | None:
        if self._messages_pg is not None:
            return self._messages_pg.update_steering_outcome(
                session_id, message_id, turn_id, client_msg_id, status, reason
            )
        from app.chat.steering_state import transition_steering

        with _STEERING_MUTATION_LOCK:
            row = self._conn.execute(
                "SELECT parts FROM chat_messages WHERE session_id = ? AND id = ? AND role = 'user'",
                [session_id, message_id],
            ).fetchone()
            if not row:
                return None
            changed = transition_steering(
                json.loads(row[0]) if row[0] else None, turn_id, client_msg_id, status, reason
            )
            if changed is None:
                return None
            parts, outcome = changed
            self._conn.execute("UPDATE chat_messages SET parts = ? WHERE id = ?", [json.dumps(parts), message_id])
            return outcome

    def delete_message(self, session_id: str, message_id: str) -> None:
        if self._messages_pg is not None:
            self._messages_pg.delete_message(session_id, message_id)
            return
        self._conn.execute("DELETE FROM chat_messages WHERE id = ? AND session_id = ?", [message_id, session_id])

    def list_messages(
        self,
        session_id: str,
        *,
        after_id: Optional[str] = None,
        limit: int = 500,
    ) -> list[ChatMessage]:
        if self._messages_pg is not None:
            return self._messages_pg.list_messages(session_id, after_id=after_id, limit=limit)
        cutoff = None
        cutoff_id = None
        if after_id:
            # Resolved WITHIN this session (Devin Review on #2529, round 5):
            # an id from another conversation used to resolve that
            # conversation's `created_at` and apply it as this one's lower
            # bound, so a foreign cursor silently skipped every message
            # older than it. Out of scope now means "no cutoff", the same
            # answer an unknown id has always produced.
            row = self._conn.execute(
                "SELECT created_at FROM chat_messages WHERE id = ? AND session_id = ?",
                [after_id, session_id],
            ).fetchone()
            if row is not None:
                cutoff = row[0]
                cutoff_id = after_id

        q = (
            "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
            "model, sender_email, created_at FROM chat_messages WHERE session_id = ?"
        )
        params: list = [session_id]
        if cutoff is not None:
            # Ordering/resuming on ``created_at`` alone loses the rest of a
            # tie at a page boundary: two messages sharing one ``created_at``
            # (same-millisecond writes are routine under load) would put the
            # cursor at "after this created_at", never "after this exact
            # row", and any sibling row with the identical timestamp that
            # sorted before ``after_id`` on the previous page is simply gone
            # from every later page. Comparing the full ``(created_at, id)``
            # pair makes the cursor position representable INSIDE a tie.
            q += " AND (created_at > ? OR (created_at = ? AND id > ?))"
            params.extend([cutoff, cutoff, cutoff_id])
        q += " ORDER BY created_at ASC, id ASC LIMIT ?"
        params.append(limit)

        rows = self._conn.execute(q, params).fetchall()
        return [
            ChatMessage(
                id=r[0],
                session_id=r[1],
                role=r[2],
                content=r[3],
                tool_calls=json.loads(r[4]) if r[4] else None,
                parts=json.loads(r[5]) if r[5] else None,
                tokens_in=r[6],
                tokens_out=r[7],
                model=r[8],
                sender_email=r[9],
                created_at=r[10],
            )
            for r in rows
        ]

    def last_message_at_for(self, session_ids: list[str]) -> dict:
        """See ``ChatSessionPgRepository.last_message_at_for``. Same shape on
        the frozen backend, read from the DuckDB table."""
        if self._sessions_pg is not None:
            return self._sessions_pg.last_message_at_for(session_ids)
        if not session_ids:
            return {}
        rows = self._conn.execute(
            "SELECT id, last_message_at FROM chat_sessions WHERE id = ANY(?) AND last_message_at IS NOT NULL",
            [list(session_ids)],
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def openable_session_ids(self, session_ids: list[str], user_email: str) -> set[str]:
        if self._sessions_pg is not None:
            return self._sessions_pg.openable_session_ids(session_ids, user_email)
        if not session_ids:
            return set()
        rows = self._conn.execute(
            "SELECT s.id FROM chat_sessions s WHERE s.id = ANY(?) AND (s.user_email = ?"
            " OR EXISTS (SELECT 1 FROM chat_session_participants p WHERE p.session_id = s.id"
            " AND p.user_email = ? AND p.left_at IS NULL))",
            [list(session_ids), user_email, user_email],
        ).fetchall()
        return {r[0] for r in rows}

    def has_turn(self, session_id: str, turn_id: str) -> bool:
        """See ``ChatMessagePgRepository.has_turn``. ``turn_id`` has no
        DuckDB column (A3 freeze -- ``append_message`` drops it), so the
        frozen backend cannot vouch for any turn and answers ``False``:
        fail closed, never "cannot check, so allow". The one caller (the
        chat feedback endpoint) is Postgres-only anyway and answers a typed
        501 on this backend before it ever asks.
        """
        if self._messages_pg is not None:
            return self._messages_pg.has_turn(session_id, turn_id)
        return False

    def latest_turn_id(
        self,
        session_id: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        among: list[str] | None = None,
    ) -> str | None:
        """See ``ChatMessagePgRepository.latest_turn_id``. Same reason as
        ``has_turn``: ``turn_id`` has no DuckDB column, so the frozen backend
        knows no turn and answers ``None`` (its one caller, the external
        outcome endpoint, is Postgres-only and answers 501 first)."""
        if self._messages_pg is not None:
            return self._messages_pg.latest_turn_id(session_id, since=since, until=until, among=among)
        return None

    def has_message(self, session_id: str, message_id: str, *, sender_email: str | None = None) -> bool:
        """Whether ``message_id`` is a message of ``session_id``.

        The paged messages route's cursor check: a cursor naming a message
        this conversation does not have is not a position in it, and must
        answer `invalid_cursor` rather than silently restarting the
        transcript from the beginning (Devin Review on #2529, round 5).
        Unlike ``has_turn`` this works on both backends — ``id`` and
        ``session_id`` are columns the frozen DuckDB schema has too.
        """
        if self._messages_pg is not None:
            return self._messages_pg.has_message(session_id, message_id, sender_email=sender_email)
        if not session_id or not message_id:
            return False
        sql = "SELECT 1 FROM chat_messages WHERE id = ? AND session_id = ?"
        params = [message_id, session_id]
        if sender_email is not None:
            sql += " AND lower(sender_email) = lower(?)"
            params.append(sender_email)
        row = self._conn.execute(sql, params).fetchone()
        return row is not None

    def assistant_message_for_turn(self, session_id: str, turn_id: str) -> ChatMessage | None:
        """See ``ChatMessagePgRepository.assistant_message_for_turn``. The
        frozen DuckDB backend has no ``turn_id`` column, so it can name no
        message for a turn and answers ``None`` — fail closed, like ``has_turn``."""
        if self._messages_pg is not None:
            return self._messages_pg.assistant_message_for_turn(session_id, turn_id)
        return None

    def assistant_contents_since(
        self, since: datetime | None, *, limit: int = 50000, surface: str | None = None
    ) -> list[str]:
        """See ``ChatMessagePgRepository.assistant_contents_since``. Postgres-only
        like ``cost_breakdown``: the read exists for a telemetry surface whose
        accept events cannot exist on the frozen backend, so answering zeros
        there would read as a measurement."""
        if self._messages_pg is None:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("next-action telemetry")
        return self._messages_pg.assistant_contents_since(since, limit=limit, surface=surface)

    def list_messages_for_turn(
        self, session_id: str, turn_id: str, *, after_id: str | None = None, limit: int = 500
    ) -> list[ChatMessage]:
        if self._messages_pg is None:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("agent run transcripts")
        return self._messages_pg.list_messages_for_turn(session_id, turn_id, after_id=after_id, limit=limit)

    def turn_has_message(self, session_id: str, turn_id: str, message_id: str) -> bool:
        if self._messages_pg is not None:
            return self._messages_pg.turn_has_message(session_id, turn_id, message_id)
        return False

    def latest_message_heads(self, session_ids: list[str], *, chars: int = 600) -> dict[str, str]:
        if self._messages_pg is not None:
            return self._messages_pg.latest_message_heads(session_ids, chars=chars)
        if not session_ids:
            return {}
        rows = self._conn.execute(
            "SELECT session_id, substr(content, 1, ?) FROM chat_messages "
            "WHERE session_id = ANY(?) AND role IN ('user', 'assistant') "
            "AND trim(coalesce(content, '')) <> '' "
            "QUALIFY row_number() OVER (PARTITION BY session_id ORDER BY created_at DESC, id DESC) = 1",
            [int(chars), list(session_ids)],
        ).fetchall()
        return {r[0]: r[1] or "" for r in rows}

    def conversation_heads(self, session_ids: list[str], *, chars: int = 600) -> dict[str, ConversationHead]:
        if self._messages_pg is not None:
            return self._messages_pg.conversation_heads(session_ids, chars=chars)
        if not session_ids:
            return {}
        rows = self._conn.execute(
            "WITH m AS (SELECT session_id, role, content, "
            "row_number() OVER (PARTITION BY session_id ORDER BY created_at DESC, id DESC) AS from_end, "
            "row_number() OVER (PARTITION BY session_id, role ORDER BY created_at, id) AS nth "
            "FROM chat_messages WHERE session_id = ANY(?) AND role IN ('user', 'assistant') "
            "AND trim(coalesce(content, '')) <> '') "
            "SELECT session_id, "
            "max(substr(content, 1, ?)) FILTER (WHERE role = 'user' AND nth = 1), "
            "count(*) FILTER (WHERE role = 'user' AND nth <= 2), "
            "max(role) FILTER (WHERE from_end = 1) "
            "FROM m GROUP BY session_id",
            [list(session_ids), int(chars)],
        ).fetchall()
        return {
            r[0]: ConversationHead(first_question=r[1] or "", questions=int(r[2] or 0), last_speaker=r[3]) for r in rows
        }

    def list_for_sessions(self, session_ids: list[str]) -> dict[str, list[ChatMessage]]:
        """See ``ChatMessagePgRepository.list_for_sessions``'s docstring --
        same bulk-by-session-id shape (the conversation-corpus export's
        page read, design 2026-09-08 §3.12): one query for a whole page of
        sessions rather than one ``list_messages`` call per session. A
        session with no messages is not a key in the returned dict.

        ``cache_read_tokens`` / ``cache_creation_tokens`` / ``turn_id`` have
        no DuckDB column (A3 freeze) and are left at the ``ChatMessage``
        default of ``None`` -- the same accept-and-drop precedent as
        ``append_message`` above.
        """
        if self._messages_pg is not None:
            return self._messages_pg.list_for_sessions(session_ids)
        if not session_ids:
            return {}
        rows = self._conn.execute(
            "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
            "model, sender_email, created_at FROM chat_messages WHERE session_id = ANY(?) "
            "ORDER BY session_id ASC, created_at ASC",
            [list(session_ids)],
        ).fetchall()
        out: dict[str, list[ChatMessage]] = {}
        for r in rows:
            out.setdefault(r[1], []).append(
                ChatMessage(
                    id=r[0],
                    session_id=r[1],
                    role=r[2],
                    content=r[3],
                    tool_calls=json.loads(r[4]) if r[4] else None,
                    parts=json.loads(r[5]) if r[5] else None,
                    tokens_in=r[6],
                    tokens_out=r[7],
                    model=r[8],
                    sender_email=r[9],
                    created_at=r[10],
                )
            )
        return out

    def list_recent_messages(self, session_id: str, *, limit: int = 500) -> list[ChatMessage]:
        """Newest-first slice of the conversation — the counterpart to
        ``list_messages``'s oldest-first ``LIMIT``. A caller that only cares
        about the tail of a long conversation (redelivering the pending
        question, building a restore transcript) must use this, not
        ``list_messages``: that method's ``ORDER BY created_at ASC LIMIT``
        returns the OLDEST ``limit`` rows, so for a chat past ``limit``
        messages its last element is nowhere near the actual latest turn."""
        if self._messages_pg is not None:
            return self._messages_pg.list_recent_messages(session_id, limit=limit)
        rows = self._conn.execute(
            "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
            "model, sender_email, created_at FROM chat_messages WHERE session_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            [session_id, limit],
        ).fetchall()
        return [
            ChatMessage(
                id=r[0],
                session_id=r[1],
                role=r[2],
                content=r[3],
                tool_calls=json.loads(r[4]) if r[4] else None,
                parts=json.loads(r[5]) if r[5] else None,
                tokens_in=r[6],
                tokens_out=r[7],
                model=r[8],
                sender_email=r[9],
                created_at=r[10],
            )
            for r in rows
        ]

    # --- participants ------------------------------------------------------

    def add_session_participant(
        self,
        *,
        session_id: str,
        user_email: str,
        user_id: str,
        role: str,
    ) -> SessionParticipant:
        if self._participants_pg is not None:
            return self._participants_pg.add_session_participant(
                session_id=session_id,
                user_email=user_email,
                user_id=user_id,
                role=role,
            )
        pid = _gen_id("part")
        now = datetime.now(timezone.utc)
        self._conn.execute(
            "INSERT INTO chat_session_participants "
            "(id, session_id, user_email, user_id, role, joined_at, left_at) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL)",
            [pid, session_id, user_email, user_id, role, now],
        )
        return SessionParticipant(
            id=pid,
            session_id=session_id,
            user_email=user_email,
            user_id=user_id,
            role=role,
            joined_at=now,
            left_at=None,
        )

    def get_session_participants(self, session_id: str) -> list[SessionParticipant]:
        """Active participants (left_at IS NULL) for a session — the live
        membership set co-drive authorization reads as its source of truth."""
        if self._participants_pg is not None:
            return self._participants_pg.get_session_participants(session_id)
        rows = self._conn.execute(
            "SELECT id, session_id, user_email, user_id, role, joined_at, left_at "
            "FROM chat_session_participants "
            "WHERE session_id = ? AND left_at IS NULL "
            "ORDER BY joined_at ASC",
            [session_id],
        ).fetchall()
        return [
            SessionParticipant(
                id=r[0],
                session_id=r[1],
                user_email=r[2],
                user_id=r[3],
                role=r[4],
                joined_at=r[5],
                left_at=r[6],
            )
            for r in rows
        ]

    def remove_participant(self, session_id: str, user_email: str) -> None:
        """Stamp left_at so the participant is no longer active. Idempotent."""
        if self._participants_pg is not None:
            self._participants_pg.remove_participant(session_id, user_email)
            return
        self._conn.execute(
            "UPDATE chat_session_participants SET left_at = ? "
            "WHERE session_id = ? AND user_email = ? AND left_at IS NULL",
            [datetime.now(timezone.utc), session_id, user_email],
        )

    def update_participant_role(self, session_id: str, user_email: str, role: str) -> None:
        if self._participants_pg is not None:
            self._participants_pg.update_participant_role(session_id, user_email, role)
            return
        self._conn.execute(
            "UPDATE chat_session_participants SET role = ? WHERE session_id = ? AND user_email = ? AND left_at IS NULL",
            [role, session_id, user_email],
        )

    def release_profile_subject(self, profile_subject_id: str) -> int:
        """Let go of the sessions that were building this subject — see the
        Postgres sibling. Always 0 on the frozen DuckDB app-state backend,
        which stores no marker and therefore hides nothing to begin with.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.release_profile_subject(profile_subject_id)
        return 0

    def find_profile_session(
        self,
        user_email: str,
        profile: str,
        profile_subject_id: str,
        *,
        version: Optional[int] = None,
        subject_aliases: Sequence[str] = (),
        artifact_bound: bool = False,
    ) -> Optional[ChatSession]:
        """The caller's live builder conversation for this subject, or None.
        ``version`` narrows an ``artifact-companion`` lookup to the row bound
        to that artifact version (``profile_context.version``);
        ``artifact_bound`` asks for the newest artifact-bound Discuss
        conversation, matching ``profile_subject_id`` or any of
        ``subject_aliases`` — see the Postgres repository.

        Always None on the frozen DuckDB app-state backend, which stores no
        marker: the builder then opens a fresh session exactly as it did
        before 0145 — degraded, not broken.
        """
        if self._sessions_pg is not None:
            return self._sessions_pg.find_profile_session(
                user_email,
                profile,
                profile_subject_id,
                version=version,
                subject_aliases=subject_aliases,
                artifact_bound=artifact_bound,
            )
        return None

    def find_profile_sessions(self, user_email: str, profile: str, profile_subject_id: str) -> list[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.find_profile_sessions(user_email, profile, profile_subject_id)
        return []

    def recently_active_session_ids(self, user_email: str, since: datetime) -> list[tuple[str, str | None, bool]]:
        if self._sessions_pg is not None:
            return self._sessions_pg.recently_active_session_ids(user_email, since)
        rows = self._conn.execute(
            "SELECT s.id, s.agent_id, s.is_co_session FROM chat_sessions s WHERE s.user_email = ? "
            "AND (s.started_at >= ? OR EXISTS (SELECT 1 FROM chat_messages m "
            "WHERE m.session_id = s.id AND m.created_at >= ?))",
            [user_email, since.replace(tzinfo=None), since.replace(tzinfo=None)],
        ).fetchall()
        return [(r[0], r[1], bool(r[2])) for r in rows]

    def agent_was_used(self, agent_id: str) -> bool:
        if self._sessions_pg is not None:
            return self._sessions_pg.agent_was_used(agent_id)
        return self._conn.execute(_AGENT_USED_SQL, [agent_id]).fetchone() is not None

    def list_agent_sessions(self, user_email: str, agent_id: str) -> list[ChatSession]:
        """Every conversation (archived or not) the user has had with ``agent_id``, newest first."""
        if self._sessions_pg is not None:
            return self._sessions_pg.list_agent_sessions(user_email, agent_id)
        rows = self._conn.execute(
            _SESSION_SELECT
            + " WHERE s.user_email = ? AND s.agent_id = ?"
            + _SESSION_GROUP
            + " ORDER BY s.started_at DESC, s.id DESC",
            [user_email, agent_id],
        ).fetchall()
        return [_row_to_session(r) for r in rows]

    def list_delegated_children(self, parent_id: str, user_email: str, *, limit: int = 20) -> list[ChatSession]:
        if self._sessions_pg is not None:
            return self._sessions_pg.list_delegated_children(parent_id, user_email, limit=limit)
        return []

    def list_sessions_for_participant(self, user_email: str) -> list[ChatSession]:
        """Co-sessions where this email is an active participant."""
        if self._participants_pg is not None:
            return self._participants_pg.list_sessions_for_participant(user_email)
        ids = [
            r[0]
            for r in self._conn.execute(
                "SELECT DISTINCT session_id FROM chat_session_participants WHERE user_email = ? AND left_at IS NULL",
                [user_email],
            ).fetchall()
        ]
        out: list[ChatSession] = []
        for sid in ids:
            s = self.get_session(sid)
            if s is not None:
                out.append(s)
        return out

    def fork_session_as_co_session(
        self,
        source_id: str,
        *,
        owner_email: str,
        owner_user_id: str,
        invitee_email: str,
        invitee_user_id: str,
        seed_summary: Optional[str] = None,
        session_id: Optional[str] = None,
        origin: str | None = None,
    ) -> ChatSession:
        """Create a fresh co-session (is_co_session=TRUE, ephemeral=TRUE) with
        the owner + invitee as participants. Never blind-clones the source
        transcript (SR-8): seeds only an optional intersection-produced
        ``seed_summary`` as a system message. The source session is untouched.

        DuckDB has no multi-statement transaction guard here; steps are ordered
        so a partial failure leaves at most a harmless empty ephemeral session
        that the GC sweep (5b) reclaims.
        """
        if self._participants_pg is not None:
            return self._participants_pg.fork_session_as_co_session(
                source_id,
                owner_email=owner_email,
                owner_user_id=owner_user_id,
                invitee_email=invitee_email,
                invitee_user_id=invitee_user_id,
                seed_summary=seed_summary,
                session_id=session_id,
                origin=origin,
            )
        chat_id = validate_chat_session_id(session_id) if session_id else _gen_id("chat")
        now = datetime.now(timezone.utc)
        self._conn.execute(
            "INSERT INTO chat_sessions "
            "(id, user_email, surface, slack_channel_id, slack_thread_ts, title, "
            "started_at, last_message_at, message_count, archived, is_co_session, ephemeral) "
            "VALUES (?, ?, 'web', NULL, NULL, NULL, ?, NULL, 0, FALSE, TRUE, TRUE)",
            [chat_id, owner_email, now],
        )
        self.add_session_participant(
            session_id=chat_id,
            user_email=owner_email,
            user_id=owner_user_id,
            role="owner",
        )
        self.add_session_participant(
            session_id=chat_id,
            user_email=invitee_email,
            user_id=invitee_user_id,
            role="collaborator",
        )
        if seed_summary:
            self.append_message(
                session_id=chat_id,
                role="system",
                content=seed_summary,
            )
        fetched = self.get_session(chat_id)
        assert fetched is not None
        return fetched

    def fork_co_session_to_private(
        self,
        *,
        source_session_id: str,
        owner_email: str,
        session_id: Optional[str] = None,
        origin: str | None = None,
    ) -> str:
        """Fork a co-session into a private non-ephemeral session for ``owner_email``.

        Copies every message from the co-session (governed by the caller's own
        grants). The new session is a normal web session (is_co_session=FALSE,
        ephemeral=FALSE). Returns the new session id.

        DuckDB ordering: create session first, then copy messages, so a partial
        failure leaves at most a GC-able empty session.
        """
        if self._participants_pg is not None:
            return self._participants_pg.fork_co_session_to_private(
                source_session_id=source_session_id,
                owner_email=owner_email,
                session_id=session_id,
                origin=origin,
            )
        chat_id = validate_chat_session_id(session_id) if session_id else _gen_id("chat")
        now = datetime.now(timezone.utc)
        self._conn.execute(
            "INSERT INTO chat_sessions "
            "(id, user_email, surface, slack_channel_id, slack_thread_ts, title, "
            "started_at, last_message_at, message_count, archived, is_co_session, ephemeral) "
            "VALUES (?, ?, 'web', NULL, NULL, NULL, ?, NULL, 0, FALSE, FALSE, FALSE)",
            [chat_id, owner_email, now],
        )
        for msg in self.list_messages(source_session_id):
            self.append_message(
                session_id=chat_id,
                role=msg.role,
                content=msg.content,
                tool_calls=msg.tool_calls,
                tokens_in=msg.tokens_in,
                tokens_out=msg.tokens_out,
                model=msg.model,
                sender_email=msg.sender_email,
            )
        return chat_id

    # --- workdirs ----------------------------------------------------------

    def get_workdir(self, user_email: str) -> Optional[UserWorkdir]:
        if self._workdirs_pg is not None:
            return self._workdirs_pg.get_workdir(user_email)
        row = self._conn.execute(
            "SELECT user_email, last_init_at, marketplace_sha, initial_workspace_sha, "
            "agnes_version_at_init FROM user_workdirs WHERE user_email = ?",
            [user_email],
        ).fetchone()
        if not row:
            return None
        return UserWorkdir(
            user_email=row[0],
            last_init_at=row[1],
            marketplace_sha=row[2],
            initial_workspace_sha=row[3],
            agnes_version_at_init=row[4],
        )

    def upsert_workdir(
        self,
        *,
        user_email: str,
        marketplace_sha: Optional[str],
        initial_workspace_sha: Optional[str],
        agnes_version: str,
    ) -> None:
        if self._workdirs_pg is not None:
            self._workdirs_pg.upsert_workdir(
                user_email=user_email,
                marketplace_sha=marketplace_sha,
                initial_workspace_sha=initial_workspace_sha,
                agnes_version=agnes_version,
            )
            return
        # INCIDENT 2026-07-17: INSERT OR REPLACE deletes-then-inserts the
        # conflicting row internally on DuckDB, hitting the same PRIMARY KEY
        # index assertion (see UsageRepository.upsert_summary). ON CONFLICT
        # DO UPDATE updates in place instead.
        now = datetime.now(timezone.utc)
        self._conn.execute(
            "INSERT INTO user_workdirs "
            "(user_email, last_init_at, marketplace_sha, initial_workspace_sha, agnes_version_at_init) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (user_email) DO UPDATE SET "
            "last_init_at = EXCLUDED.last_init_at, "
            "marketplace_sha = EXCLUDED.marketplace_sha, "
            "initial_workspace_sha = EXCLUDED.initial_workspace_sha, "
            "agnes_version_at_init = EXCLUDED.agnes_version_at_init",
            [user_email, now, marketplace_sha, initial_workspace_sha, agnes_version],
        )

    def delete_workdir_row(self, user_email: str) -> None:
        if self._workdirs_pg is not None:
            self._workdirs_pg.delete_workdir_row(user_email)
            return
        self._conn.execute("DELETE FROM user_workdirs WHERE user_email = ?", [user_email])

    def session_total_tokens(self, session_id: str) -> int:
        """Tokens charged against ``max_session_tokens`` for this session.

        Postgres counts ``tokens_in + tokens_out + cache_creation_tokens``
        (``src.llm_pricing.budget_tokens``'s definition — a cache write is
        real billed input); the frozen DuckDB backend has no such column and
        counts the two it has, so a DuckDB instance under-counts a
        cache-heavy session. Documented, not silently divergent.

        Used by ChatManager.send_user_message to enforce
        ChatConfig.max_session_tokens. A session row is a slow-changing
        rollup; counting at read time on every send_user_message is fine
        — DuckDB indexes on session_id and DuckDB is in-process.
        """
        if self._messages_pg is not None:
            return self._messages_pg.session_total_tokens(session_id)
        row = self._conn.execute(
            "SELECT COALESCE(SUM(COALESCE(tokens_in, 0) + COALESCE(tokens_out, 0)), 0) "
            "FROM chat_messages WHERE session_id = ?",
            [session_id],
        ).fetchone()
        return int(row[0] or 0)

    def daily_usage_by_model(self, user_email: str) -> list[dict]:
        if self._messages_pg is not None:
            return self._messages_pg.daily_usage_by_model(user_email)
        rows = self._conn.execute(
            "SELECT m.model, COALESCE(SUM(m.tokens_in), 0), COALESCE(SUM(m.tokens_out), 0) "
            "FROM chat_messages m JOIN chat_sessions s ON m.session_id = s.id "
            "WHERE s.user_email = ? AND DATE_TRUNC('day', m.created_at) = DATE_TRUNC('day', CURRENT_TIMESTAMP) "
            "GROUP BY m.model",
            [user_email],
        ).fetchall()
        return [
            {
                "model": row[0],
                "tokens_in": int(row[1] or 0),
                "tokens_out": int(row[2] or 0),
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "spend_usd": 0.0,
            }
            for row in rows
        ]

    def cost_breakdown(
        self,
        *,
        since: Optional[datetime] = None,
        user_email: Optional[str] = None,
        session_id: Optional[str] = None,
        limit: Optional[int] = 50,
    ) -> list[dict]:
        """Per-(session, model) token and completion-timing sums for the
        cost readout.

        ``session_id`` narrows to one session — the self-service session-cost
        route's use; the admin chat-cost readout leaves it unset.

        ``limit`` caps the (session, model) groups after grouping; ``None``
        means uncapped and needs ``session_id`` (see the repository method).
        A lifetime total for one conversation must not be capped: the cap
        would drop its oldest models and understate it silently.

        Postgres-only: the two prompt-cache columns the readout exists to
        expose have no DuckDB sibling (migration 0092, A3 freeze), and
        neither do the completion-timing columns (0115). Raises
        ``RequiresPostgresBackend`` on the DuckDB backend so the route
        answers a typed ``501`` rather than serving cache-blind zeros that
        would read as a measured "this workload used no cache".
        """
        if self._messages_pg is None:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("chat cost breakdown")
        return self._messages_pg.cost_breakdown(since=since, user_email=user_email, session_id=session_id, limit=limit)
