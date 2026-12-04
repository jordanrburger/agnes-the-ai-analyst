"""Postgres-backed chat-session repository.

Mirrors the ``chat_sessions`` operations of
``app/chat/persistence.py::ChatRepository``. Public surface returns the same
``app.chat.types`` dataclasses so ChatRepository can delegate transparently.

Unlike the DuckDB path, Postgres has no FK+index false-violation bug, so
``message_count`` / ``last_message_at`` are kept current here (maintained by
the chat-message repo on append) and read straight off the row rather than
re-derived via LEFT JOIN. Per-surface Slack uniqueness is enforced by the
partial unique indexes created in migration 0015 (not by application code).
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Collection, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from app.chat.types import ChatSession, Surface, validate_chat_session_id
from src.brain_testing.context import stamp_value
from src.brain_testing.visibility import visible_sql, with_run


class RunnerOwnerClaim:
    def __init__(self, conn: Any, transaction: Any, owner_gateway: str, owner_generation: int) -> None:
        self._conn = conn
        self._transaction = transaction
        self._owner_gateway = owner_gateway
        self._owner_generation = owner_generation
        self._retiring_ref: tuple[str, tuple[str, int, int]] | None = None

    def lock_ref(self, session_id: str, expected: tuple[str, int, int], *, retirement: bool = False) -> bool:
        sandbox_id, runner_pid, protocol_version = expected
        lock = "FOR UPDATE" if retirement else "AND NOT archived FOR SHARE"
        found = (
            self._conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_sessions WHERE id = :id AND sandbox_id = :sandbox "
                    f"AND runner_pid = :pid AND relay_protocol_version = :version {lock}"
                ),
                {"id": session_id, "sandbox": sandbox_id, "pid": runner_pid, "version": protocol_version},
            ).first()
            is not None
        )
        if found and retirement:
            self._retiring_ref = (session_id, expected)
        return found

    def commit_retirement_intent(self) -> bool:
        if self._retiring_ref is None:
            return False
        session_id, (sandbox_id, _runner_pid, _version) = self._retiring_ref
        applied = (
            self._conn.execute(
                sa.text(
                    "UPDATE chat_owner SET quiesce_generation = :generation, quiesce_sandbox_id = :sandbox, "
                    "quiesce_started_at = COALESCE(quiesce_started_at, now()), updated_at = now() "
                    "WHERE chat_id = :id AND owner_gateway = :owner AND generation = :generation "
                    "AND (quiesce_generation IS NULL OR (quiesce_generation <= :generation AND quiesce_sandbox_id = :sandbox))"
                ),
                {
                    "id": session_id,
                    "owner": self._owner_gateway,
                    "generation": self._owner_generation,
                    "sandbox": sandbox_id,
                },
            ).rowcount
            == 1
        )
        if applied:
            self._transaction.commit()
        return applied

    def retirement_intent_matches(self) -> bool:
        if self._retiring_ref is None:
            return False
        session_id, (sandbox_id, _runner_pid, _version) = self._retiring_ref
        return (
            self._conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_owner WHERE chat_id = :id AND owner_gateway = :owner "
                    "AND generation = :generation AND quiesce_generation = :generation AND quiesce_sandbox_id = :sandbox"
                ),
                {
                    "id": session_id,
                    "owner": self._owner_gateway,
                    "generation": self._owner_generation,
                    "sandbox": sandbox_id,
                },
            ).first()
            is not None
        )

    def clear_retired_ref(self) -> bool:
        if (
            self._retiring_ref is None
            or self._retiring_ref[1][2] not in (0, 4, 5)
            or not self.retirement_intent_matches()
        ):
            return False
        session_id, (sandbox_id, runner_pid, version) = self._retiring_ref
        applied = (
            self._conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET sandbox_id = NULL, runner_pid = NULL, "
                    "sandbox_paused_at = NULL, relay_protocol_version = NULL "
                    "WHERE id = :id AND sandbox_id = :sandbox AND runner_pid = :pid AND relay_protocol_version = :version"
                ),
                {"id": session_id, "sandbox": sandbox_id, "pid": runner_pid, "version": version},
            ).rowcount
            == 1
        )
        if applied:
            self._conn.execute(
                sa.text(
                    "UPDATE chat_owner SET quiesce_generation = NULL, quiesce_sandbox_id = NULL, "
                    "quiesce_started_at = NULL, updated_at = now() WHERE chat_id = :id AND owner_gateway = :owner "
                    "AND generation = :generation AND quiesce_generation = :generation AND quiesce_sandbox_id = :sandbox"
                ),
                {
                    "id": session_id,
                    "owner": self._owner_gateway,
                    "generation": self._owner_generation,
                    "sandbox": sandbox_id,
                },
            )
            self._transaction.commit()
        return applied

    def release(self) -> None:
        try:
            if self._transaction.is_active:
                self._transaction.rollback()
        finally:
            self._conn.close()


def _gen_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _row_to_session(row) -> ChatSession:
    return ChatSession(
        id=row["id"],
        user_email=row["user_email"],
        surface=Surface(row["surface"]),
        slack_channel_id=row["slack_channel_id"],
        slack_thread_ts=row["slack_thread_ts"],
        title=row["title"],
        started_at=row["started_at"],
        last_message_at=row["last_message_at"],
        message_count=int(row["message_count"]) if row["message_count"] is not None else 0,
        archived=bool(row["archived"]),
        ephemeral=bool(row["ephemeral"]),
        sandbox_id=row["sandbox_id"],
        runner_pid=int(row["runner_pid"]) if row["runner_pid"] is not None else None,
        sandbox_paused_at=row["sandbox_paused_at"],
        agent_id=row["agent_id"],
        relay_protocol_version=(
            int(row["relay_protocol_version"]) if row["relay_protocol_version"] is not None else None
        ),
        pinned_at=row["pinned_at"],
        # `.get`, not `[...]`: these arrive with migration 0145 and a repo
        # reading a row from a database one revision behind must degrade to
        # "not a builder session", not raise.
        profile=row.get("profile"),
        profile_subject_id=row.get("profile_subject_id"),
        # Delegation-depth migration; `.get` for the same one-revision-behind reason.
        # NULL / absent = unknown depth, which the delegation guard refuses.
        delegation_depth=row.get("delegation_depth"),
        memory_off=row.get("memory_off"),
        # 0171, same posture: absent on a database one revision behind.
        profile_context=_binding_or_none(row.get("profile_context")),
        origin=row.get("origin"),
        private_since=row.get("private_since"),
        knowledge_repository_touched_at=row.get("knowledge_repository_touched_at"),
        model=row.get("model"),
        model_provider=row.get("model_provider"),
        delegated_from=row.get("delegated_from"),
        agent_thread=row.get("agent_thread"),
        thread_agent_post_seq=int(row.get("thread_agent_post_seq") or 0),
        thread_read_seq=int(row.get("thread_read_seq") or 0),
        thread_segment_started_at=row.get("thread_segment_started_at"),
        thread_segment_token_base=int(row.get("thread_segment_token_base") or 0),
        thread_closed_at=row.get("thread_closed_at"),
        thread_created_by=row.get("thread_created_by"),
        channel_thread_id=row.get("channel_thread_id"),
        acting_user_id=row.get("acting_user_id"),
        brain_score_run_id=row.get("brain_score_run_id"),
        brain_score_attempt_id=row.get("brain_score_attempt_id"),
        initiator_user_id=row.get("initiator_user_id"),
        test_run_id=row.get("test_run_id"),
    )


#: What a stored ``profile_context`` that is not a JSON object reads back as:
#: never ``None`` — on an ``artifact-discuss`` row ``None`` means UNBOUND, so
#: a ``'[]'::jsonb`` there would spawn without its artifact's gates. Every
#: binding parser refuses this dict as malformed (it has none of their keys).
MALFORMED_BINDING: dict = {"kind": "__malformed__"}


def _binding_or_none(raw: Any) -> dict | None:
    """The stored binding as a dict, ``None`` for SQL NULL, or
    :data:`MALFORMED_BINDING` for anything else.

    psycopg decodes ``jsonb`` to a Python value already; a value that is
    not an object (a row hand-written wrong, a driver that hands the text
    back undecodable) reads as a malformed binding, so the validator refuses
    it rather than the row mapping raising on every listing of the user's
    sessions — and rather than a bound row reading as an unbound one.
    """
    if raw is None:
        return None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes)):
        try:
            decoded = json.loads(raw)
        except ValueError:
            return dict(MALFORMED_BINDING)
        return decoded if isinstance(decoded, dict) else dict(MALFORMED_BINDING)
    return dict(MALFORMED_BINDING)


#: See ``app.chat.persistence._NULL_TS_SENTINEL`` — the same "below every
#: real timestamp" stand-in for a NULL, tz-aware because these columns are
#: ``timestamptz``.
_NULL_TS_SENTINEL = datetime(1, 1, 1, tzinfo=timezone.utc)  # noqa: UP017 — module-wide style


_AGENT_USED_SQL = (
    "SELECT 1 FROM chat_sessions s WHERE s.agent_id = :agent_id AND (s.channel_thread_id IS NOT NULL "
    "OR EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = s.id AND m.role = 'user')) LIMIT 1"
)


def scrub_deleted_session_on(conn: sa.engine.Connection, chat_id: str) -> None:
    from src.repositories.copilot_background_runs_pg import scrub_bindings_on

    scrub_bindings_on(conn, session_ids=[chat_id])
    conn.execute(sa.text("DELETE FROM chat_message_feedback WHERE session_id = :id"), {"id": chat_id})
    conn.execute(
        sa.text("UPDATE llm_calls SET session_id = NULL, turn_id = NULL, user_id = NULL WHERE session_id = :id"),
        {"id": chat_id},
    )


class ChatSessionPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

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
        acting_user_id: str | None = None,
        brain_score_run_id: str | None = None,
        brain_score_attempt_id: str | None = None,
        initiator_user_id: str | None = None,
    ) -> ChatSession:
        """``session_id`` lets a caller own the id — see the DuckDB sibling's
        docstring for why an external turn engine needs it. Omitted ⇒
        generated, as before.

        ``profile``/``profile_subject_id`` (0145) mark a builder conversation
        and what it is building, so the rail can leave it out and the builder
        can find it again. The DuckDB sibling accepts and drops them.

        ``delegation_depth`` (delegation-depth migration) is the depth-1 delegation guard's durable
        input: 1 for a delegate-target session, 0 otherwise. Written here, at
        creation, so every later rebuild of the session reads it back.

        ``profile_context`` (0171) is the companion binding — stored verbatim
        as JSON, never interpreted here. The DuckDB sibling REFUSES it
        (``RequiresPostgresBackend``) rather than dropping it: a companion
        without its binding would spawn as a plain chat."""
        chat_id = validate_chat_session_id(session_id) if session_id else _gen_id("chat")
        now = datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_sessions "
                    "(id, user_email, surface, slack_channel_id, slack_thread_ts, "
                    "title, started_at, last_message_at, message_count, archived, agent_id, "
                    "profile, profile_subject_id, delegation_depth, profile_context, origin, memory_off, "
                    "delegated_from, private_since, knowledge_repository_touched_at, "
                    "acting_user_id, brain_score_run_id, brain_score_attempt_id, initiator_user_id, test_run_id) "
                    "VALUES (:id, :user_email, :surface, :slack_channel_id, "
                    ":slack_thread_ts, :title, :started_at, NULL, 0, FALSE, :agent_id, "
                    ":profile, :profile_subject_id, :delegation_depth, CAST(:profile_context AS jsonb), :origin, :memory_off, "
                    ":delegated_from, :private_since, "
                    "(SELECT par.knowledge_repository_touched_at FROM chat_sessions par WHERE par.id = :parent_id), "
                    ":acting_user_id, :brain_score_run_id, :brain_score_attempt_id, :initiator_user_id, :test_run_id)"
                ),
                {
                    "id": chat_id,
                    "user_email": user_email,
                    "surface": surface.value,
                    "slack_channel_id": slack_channel_id,
                    "slack_thread_ts": slack_thread_ts,
                    "title": title,
                    "started_at": now,
                    "agent_id": agent_id,
                    "profile": profile,
                    "profile_subject_id": profile_subject_id,
                    "delegation_depth": delegation_depth,
                    "profile_context": None if profile_context is None else json.dumps(profile_context),
                    "origin": origin,
                    "memory_off": bool(memory_off),
                    "delegated_from": delegated_from,
                    "parent_id": delegated_from,
                    "private_since": now if private else None,
                    "acting_user_id": acting_user_id,
                    "brain_score_run_id": brain_score_run_id,
                    "brain_score_attempt_id": brain_score_attempt_id,
                    "initiator_user_id": initiator_user_id,
                    "test_run_id": stamp_value(),
                },
            )
        fetched = self.get_session(chat_id)
        assert fetched is not None
        return fetched

    def get_session(self, chat_id: str) -> Optional[ChatSession]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_sessions WHERE id = :id"),
                    {"id": chat_id},
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def find_agent_message_session(self, parent_id: str, agent_id: str, user_email: str) -> Optional[ChatSession]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE delegated_from = :parent AND agent_id = :agent "
                        "AND lower(user_email) = lower(:email) AND archived = FALSE "
                        "ORDER BY started_at DESC LIMIT 1"
                    ),
                    {"parent": parent_id, "agent": agent_id, "email": user_email},
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def list_runtime_migration_sessions(self) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT * FROM chat_sessions ORDER BY id")).mappings().all()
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
        keep_main_of: str | None = None,
    ) -> list[ChatSession]:
        """See ``app.chat.persistence.ChatRepository.list_sessions`` — same
        contract, same ordering, same keyset semantics (one page of work per
        page of output). The NULL sentinel is tz-aware here because these
        columns are ``timestamptz``."""
        sql = "SELECT * FROM chat_sessions WHERE user_email = :user_email"
        params: dict = {"user_email": user_email, "null_ts": _NULL_TS_SENTINEL}
        if not include_profiled:
            # Only the builders whose own page can find the conversation
            # again — see RESUMABLE_PROFILES. A profiled session with no
            # restore path stays in the rail, which is the only way back to
            # it (Devin Review, #2736).
            from app.chat.profiles import RESUMABLE_PROFILES

            # ...and only a row the lookup can actually return: the subject is
            # what it keys on, so a builder session created without a context
            # (`profile` set, `profile_subject_id` NULL) is reachable from
            # nowhere else and stays in the rail (Devin Review, #2736).
            sql += " AND (profile IS NULL OR profile_subject_id IS NULL OR profile <> ALL(:resumable))"
            params["resumable"] = list(RESUMABLE_PROFILES)
        if hide_agent_threads:
            sql += " AND (agent_thread IS NULL OR agent_thread <> ALL(:hidden_threads)"
            if keep_main_of:
                sql += " OR (agent_thread = 'main' AND agent_id = :keep_main_of)"
                params["keep_main_of"] = keep_main_of
            sql += ")"
            params["hidden_threads"] = list(hide_agent_threads)
        if archived_only:
            sql += " AND archived = TRUE"
        elif not include_archived:
            sql += " AND archived = FALSE"
        if after is not None:
            sql += (
                " AND (COALESCE(pinned_at, :null_ts), COALESCE(last_message_at, :null_ts), started_at, id)"
                " < (COALESCE(:a_pinned, :null_ts), COALESCE(:a_last, :null_ts), :a_started, :a_id)"
            )
            params["a_pinned"], params["a_last"], params["a_started"], params["a_id"] = after
        # COALESCE rather than NULLS LAST so the ordering and the keyset
        # predicate above are the same expression; `id` closes the order.
        sql += (
            " ORDER BY COALESCE(pinned_at, :null_ts) DESC, COALESCE(last_message_at, :null_ts) DESC,"
            " started_at DESC, id DESC"
        )
        if limit is not None:
            sql += " LIMIT :limit"
            params["limit"] = int(limit)
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [_row_to_session(r) for r in rows]

    def recently_active_session_ids(self, user_email: str, since: datetime) -> list[tuple[str, str | None]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, agent_id FROM chat_sessions WHERE user_email = :user_email "
                    "AND (last_message_at >= :since OR started_at >= :since)"
                ),
                {"user_email": user_email, "since": since},
            ).all()
        return [(r[0], r[1]) for r in rows]

    def agent_was_used(self, agent_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(_AGENT_USED_SQL), {"agent_id": agent_id}).first()
        return row is not None

    def list_agent_sessions(self, user_email: str, agent_id: str) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE user_email = :user_email AND agent_id = :agent_id "
                        "ORDER BY started_at DESC, id DESC"
                    ),
                    {"user_email": user_email, "agent_id": agent_id},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(r) for r in rows]

    def list_delegated_children(self, parent_id: str, user_email: str, *, limit: int = 20) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE delegated_from = :parent AND user_email = :user_email "
                        "ORDER BY started_at DESC, id DESC LIMIT :limit"
                    ),
                    {"parent": parent_id, "user_email": user_email, "limit": int(limit)},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(r) for r in rows]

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
        """The caller's live builder conversation for this subject, if any.

        ``version`` (an ``artifact-companion`` lookup) keeps only the row
        whose stored binding names that artifact version — a companion is
        bound to ONE version, so a page showing an older version asks for
        that version's conversation, not the newest one on the subject.

        Live, so an archived one is not resurrected under the reader — that is
        what archiving a builder conversation means here: start over.

        At most one row can qualify: creating a builder session releases the
        earlier ones for its subject (``ChatManager.create_session``), which
        is what keeps a second tab's transcript reachable rather than hidden
        behind this query. The ordering is the belt under that — a row
        predating that rule, or written by another writer, still resolves to
        the most recent rather than an arbitrary one.

        A row WITH a message outranks a newer EMPTY one: "New conversation"
        on the companion page drops the adoption and the next Send creates
        a fresh session, and a fresh session the server refused before its
        first message is empty and newer — on reload the reader must get the
        conversation they were having back, not an empty row hiding it. An
        only-empty row is still found (there is nothing else to continue).

        ``artifact_bound`` (an artifact-bound ``artifact-discuss`` lookup,
        #2983) keeps only rows carrying the ``artifact_chat`` binding and
        answers the NEWEST of them by start — "New conversation" creates a
        fresh bound row, and adopting it (empty or not) is the point.
        ``subject_aliases`` are further identifiers of the same subject (an
        artifact's internal id and current share id — the row stores the
        reference it was opened by), matched like ``profile_subject_id``.
        """
        subjects = [profile_subject_id, *[str(a) for a in subject_aliases if a]]
        params: dict = {"user_email": user_email, "profile": profile, "subjects": subjects}
        version_clause = ""
        if version is not None:
            version_clause = " AND (profile_context ->> 'version') = :version"
            params["version"] = str(int(version))
        order = (
            "ORDER BY EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = chat_sessions.id) DESC, "
            "started_at DESC, id DESC LIMIT 1"
        )
        if artifact_bound:
            version_clause += " AND (profile_context ->> 'kind') = :bound_kind"
            params["bound_kind"] = "artifact_chat"
            order = "ORDER BY started_at DESC, id DESC LIMIT 1"
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE user_email = :user_email AND profile = :profile "
                        "AND profile_subject_id = ANY(:subjects) AND archived = FALSE" + version_clause + " " + order
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def find_profile_sessions(self, user_email: str, profile: str, profile_subject_id: str) -> list[ChatSession]:
        params = {"user_email": user_email, "profile": profile, "subject": profile_subject_id}
        live = (
            "SELECT * FROM chat_sessions WHERE user_email = :user_email AND profile = :profile "
            "AND profile_subject_id = :subject AND archived = FALSE"
        )
        newest = " ORDER BY started_at DESC, id DESC LIMIT 1"
        with self._engine.connect() as conn:
            current = conn.execute(sa.text(live + newest), params).mappings().first()
            if current is None:
                return []
            earlier = (
                conn.execute(
                    sa.text(
                        live + " AND (started_at, id) < (:started_at, :id) "
                        "AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = chat_sessions.id)" + newest
                    ),
                    {**params, "started_at": current["started_at"], "id": current["id"]},
                )
                .mappings()
                .first()
            )
        return [_row_to_session(row) for row in (current, earlier) if row is not None]

    def list_profile_conversations(
        self, user_email: str, profile: str, profile_subject_id: str, limit: int = 20
    ) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE user_email = :user_email AND profile = :profile "
                        "AND profile_subject_id = :subject AND archived = FALSE "
                        "AND EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = chat_sessions.id) "
                        "ORDER BY COALESCE(last_message_at, started_at) DESC, id DESC LIMIT :limit"
                    ),
                    {"user_email": user_email, "profile": profile, "subject": profile_subject_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(row) for row in rows]

    def release_profile_subject(self, profile_subject_id: str) -> int:
        """Let go of the sessions that were building ``profile_subject_id``.

        Called when the thing being built is deleted. The marker is what
        keeps a builder conversation out of the rail, and it is justified by
        the builder being able to hand it back — which a deleted draft's
        builder cannot. Left as it was, the transcript would be reachable
        from nowhere at all (Devin Review, #2736).

        So the subject is dropped and the row archived: the conversation
        returns to a listing the owner can reach, in the archive rather than
        the live rail, because the work it was about is over. ``profile``
        stays — it WAS a builder conversation, and the corpus exclusions that
        read it are about what it is, not about who can open it.

        Only a conversation whose profile still hides it is released: one
        that already sits in the rail, such as a retired builder's, keeps its
        place and its pin.

        Returns how many rows were released.
        """
        from app.chat.profiles import RESUMABLE_PROFILES

        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    # `pinned_at` goes with the archive, exactly as
                    # `archive_session` does it one method up: pinned means
                    # "keep this at the top of my list" and archived means
                    # "this is not in my list", so a row cannot be both. A
                    # bulk archive that bypasses that method has to keep its
                    # invariant itself, or a later restore revives a pin for
                    # a draft that no longer exists (Devin Review, #2736).
                    "UPDATE chat_sessions SET profile_subject_id = NULL, archived = TRUE, "
                    "pinned_at = NULL "
                    "WHERE profile_subject_id = :subject AND profile = ANY(:resumable)"
                ),
                {"subject": profile_subject_id, "resumable": list(RESUMABLE_PROFILES)},
            )
        return int(result.rowcount or 0)

    def get_slack_dm_session(self, slack_channel_id: str) -> Optional[ChatSession]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE surface = 'slack_dm' AND slack_channel_id = :cid "
                        "AND archived = FALSE"
                    ),
                    {"cid": slack_channel_id},
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def get_teams_dm_session(self, user_email: str) -> Optional[ChatSession]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE surface = 'teams_dm' AND user_email = :email AND archived = FALSE "
                        "ORDER BY started_at DESC, id DESC LIMIT 1"
                    ),
                    {"email": user_email},
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def get_slack_thread_session(
        self, slack_channel_id: str, slack_thread_ts: str, user_email: Optional[str] = None
    ) -> Optional[ChatSession]:
        params: dict[str, Any] = {"cid": slack_channel_id, "ts": slack_thread_ts}
        user_clause = ""
        if user_email is not None:
            user_clause = "AND user_email = :email "
            params["email"] = user_email
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE surface = 'slack_thread' AND slack_channel_id = :cid "
                        "AND slack_thread_ts = :ts AND archived = FALSE "
                        + user_clause
                        + "ORDER BY started_at, id LIMIT 1"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def archive_session(self, chat_id: str) -> None:
        """Mirrors ``ChatRepository.archive_session`` — including clearing
        ``pinned_at``, because pinned and archived are contradictory states (see
        the docstring there for why the invariant lives at the write rather than
        per surface)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET archived = TRUE, pinned_at = NULL WHERE id = :id AND agent_thread IS NULL"
                ),
                {"id": chat_id},
            )

    def restore_session(self, chat_id: str) -> None:
        """Un-archive a session. Mirrors ``ChatRepository.restore_session`` —
        idempotent, and the way back from the Chats page's Archived filter."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET archived = FALSE WHERE id = :id"),
                {"id": chat_id},
            )

    def last_message_at_for(self, session_ids: list[str]) -> dict:
        """``{session_id: last_message_at}`` for the ids that have one.

        The conversation-corpus push sink asks this before rebuilding a
        record the LATE-FEEDBACK sweep selected: that sweep picks sessions
        by when their feedback changed, which says nothing about whether
        the conversation itself has settled, and a thumbs verdict on an old
        answer must not ship a transcript whose newest turn is still being
        written (design 2026-09-08 §3.12, settle window).
        """
        if not session_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, last_message_at FROM chat_sessions WHERE id = ANY(:ids) AND last_message_at IS NOT NULL"
                ),
                {"ids": list(session_ids)},
            ).all()
        return {r[0]: r[1] for r in rows}

    def openable_session_ids(self, session_ids: list[str], user_email: str) -> set[str]:
        if not session_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT s.id FROM chat_sessions s WHERE s.id = ANY(:ids) AND s.user_email = :email"),
                {"ids": list(session_ids), "email": user_email},
            ).all()
        return {r[0] for r in rows}

    def restore_session_if_archived(self, chat_id: str) -> bool:
        """Un-archive ``chat_id`` only if it IS archived — mirrors
        ``ChatRepository.restore_session_if_archived`` (see it for why the
        conditional matters). One statement here; ``rowcount`` is the verdict.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE chat_sessions SET archived = FALSE WHERE id = :id AND archived = TRUE"),
                {"id": chat_id},
            )
        return bool(result.rowcount)

    def hard_delete_session(self, chat_id: str, *, require_archived: bool = False) -> bool:
        """Permanently delete ONE session; returns whether a row existed.

        Mirrors ``ChatRepository.hard_delete_session``. Postgres has
        ``ON DELETE CASCADE`` on ``chat_messages`` (migration 0015), so the
        deletes the DuckDB sibling has to spell out happen here for free — the
        observable contract is identical.

        The two tables migration 0117 added carry no such cascade and are
        handled explicitly, in the SAME transaction, because they are not
        the same kind of data: ``chat_message_feedback`` holds a person's
        free-text comment ABOUT this conversation and must not outlive it,
        while ``llm_calls`` is the spend record — deleting those rows would
        rewrite cost history retroactively, so the row stays and only its
        identity (session, turn, user) is scrubbed.

        ``require_archived=True`` puts the condition INSIDE the delete
        (Devin Review on #2529, round 10), which is what makes the
        permanent-delete precondition safe against a concurrent restore: the
        route cannot check `archived` and delete afterwards without a gap,
        because the awaited sandbox teardown sits between the two. The
        cascade means the parent can be deleted FIRST here, so when the
        condition does not hold nothing at all is touched — the two
        non-cascading tables are only reached once the row is known to be
        going.
        """
        sql = "DELETE FROM chat_sessions WHERE id = :id AND agent_thread IS NULL"
        if require_archived:
            sql += " AND archived = TRUE"
        from src.repositories.copilot_background_runs_pg import lock_privacy_on

        with self._engine.begin() as conn:
            lock_privacy_on(conn, exclusive=True)
            result = conn.execute(sa.text(sql), {"id": chat_id})
            if not result.rowcount:
                return False
            scrub_deleted_session_on(conn, chat_id)
        return True

    def escalate_origin(
        self, chat_id: str, origin: str, *, keep: tuple[str, ...], unless_private: bool = False
    ) -> bool:
        if unless_private:
            return self._escalate_unless_private(chat_id, origin, keep=keep)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET origin = :origin "
                    "WHERE id = :id AND (origin IS NULL OR NOT (origin = ANY(:keep)))"
                ),
                {"origin": origin, "id": chat_id, "keep": list(keep)},
            )
            return (result.rowcount or 0) > 0

    def _escalate_unless_private(self, chat_id: str, origin: str, *, keep: tuple[str, ...]) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET origin = CASE WHEN origin = ANY(:keep) THEN origin ELSE :origin END "
                    "WHERE id = :id AND private_since IS NULL RETURNING id"
                ),
                {"id": chat_id, "origin": origin, "keep": list(keep)},
            ).first()
            if row is not None:
                return True
            private = conn.execute(
                sa.text("SELECT 1 FROM chat_sessions WHERE id = :id AND private_since IS NOT NULL"),
                {"id": chat_id},
            ).first()
        return private is None

    @staticmethod
    def _private_eligibility(t: str, *, parent_clause: bool = True, refused: bool = False) -> str:
        clause = (
            f"{t}.surface <> 'slack_thread' "
            f"AND ({t}.origin = ANY(:allowed) "
            f"OR ({t}.origin IS NULL AND {t}.surface = ANY(:legacy_surfaces)) "
            f"OR ({t}.origin = :legacy_slack AND {t}.surface = 'slack_dm')) "
            "AND :uid = COALESCE("
            f"(SELECT u.id FROM users u WHERE u.email = {t}.user_email ORDER BY u.id LIMIT 1), "
            f"(SELECT u.id FROM users u WHERE lower(u.email) = lower({t}.user_email) ORDER BY u.id LIMIT 1)) "
            f"AND ({t}.agent_id IS NULL OR EXISTS (SELECT 1 FROM agents a WHERE a.id = {t}.agent_id "
            "AND a.owner_user_id = :uid))"
        )
        if refused:
            clause += (
                f" AND ({t}.origin IS NULL OR NOT ({t}.origin = ANY(:refused))) "
                f"AND ({t}.delegated_from IS NULL OR NOT EXISTS (SELECT 1 FROM chat_sessions rp "
                f"WHERE rp.id = {t}.delegated_from AND rp.origin = ANY(:refused)))"
            )
        if not parent_clause:
            return clause
        return (
            f"{clause} AND (({t}.delegated_from IS NULL AND {t}.delegation_depth = 0) "
            f"OR EXISTS (SELECT 1 FROM chat_sessions par WHERE par.id = {t}.delegated_from "
            f"AND par.private_since IS NOT NULL AND lower(par.user_email) = lower({t}.user_email)))"
        )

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
        refused = refused_origins is not None
        params = {
            "id": chat_id,
            "uid": user_id,
            "allowed": allowed_origins,
            "legacy_surfaces": legacy_surfaces,
            "legacy_slack": legacy_slack,
            **({"refused": refused_origins} if refused else {}),
        }
        eligible = self._private_eligibility("cs", refused=refused)
        with self._engine.connect() as conn, conn.begin() as tx:
            newly = [
                row[0]
                for row in conn.execute(
                    sa.text(
                        "UPDATE chat_sessions cs SET private_since = now() "
                        "WHERE cs.id = (SELECT ch.delegated_from FROM chat_sessions ch WHERE ch.id = :id) "
                        "AND cs.private_since IS NULL AND cs.delegated_from IS NULL "
                        "AND cs.delegation_depth = 0 AND "
                        + self._private_eligibility("cs", parent_clause=False, refused=refused)
                        + " AND EXISTS (SELECT 1 FROM chat_sessions ch WHERE ch.id = :id AND "
                        + self._private_eligibility("ch", parent_clause=False, refused=refused)
                        + ") RETURNING cs.id"
                    ),
                    params,
                )
            ]
            claimed = conn.execute(
                sa.text(
                    "UPDATE chat_sessions cs SET private_since = now() "
                    f"WHERE cs.id = :id AND cs.private_since IS NULL AND {eligible} RETURNING cs.id"
                ),
                params,
            ).first()
            if claimed is not None:
                newly = [*newly, claimed[0]]
            else:
                held = conn.execute(
                    sa.text(
                        f"SELECT cs.id FROM chat_sessions cs WHERE cs.id = :id AND cs.private_since IS NOT NULL AND {eligible}"
                    ),
                    params,
                ).first()
                if held is None:
                    tx.rollback()
                    return None
            if mark_repository:
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET knowledge_repository_touched_at = now() "
                        "WHERE knowledge_repository_touched_at IS NULL AND (id = :id OR delegated_from = :id OR id = "
                        "(SELECT ch.delegated_from FROM chat_sessions ch WHERE ch.id = :id))"
                    ),
                    {"id": chat_id},
                )
            return newly

    def mark_repository_touched(self, chat_ids: list[str]) -> None:
        if not chat_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET knowledge_repository_touched_at = now() "
                    "WHERE id = ANY(:ids) AND knowledge_repository_touched_at IS NULL"
                ),
                {"ids": list(chat_ids)},
            )

    def record_shared_reads(self, chat_id: str, owner_user_id: str, paths: list[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions cs SET shared_reads = COALESCE(cs.shared_reads, '{}'::jsonb) || "
                    "jsonb_build_object(CAST(:owner AS text), (SELECT COALESCE(jsonb_agg(DISTINCT p), '[]'::jsonb) FROM "
                    "(SELECT jsonb_array_elements_text(COALESCE(cs.shared_reads->CAST(:owner AS text), '[]'::jsonb)) AS p "
                    "UNION SELECT unnest(CAST(:paths AS text[]))) merged)) "
                    "WHERE cs.id = :id OR cs.id = (SELECT ch.delegated_from FROM chat_sessions ch WHERE ch.id = :id)"
                ),
                {"id": chat_id, "owner": owner_user_id, "paths": list(paths)},
            )

    def shared_reads(self, chat_id: str) -> dict[str, list[str]]:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT shared_reads FROM chat_sessions WHERE id = :id"), {"id": chat_id}
            ).scalar()
        return dict(value) if isinstance(value, dict) else {}

    def repository_touched_ids(self, chat_ids: list[str]) -> set[str]:
        if not chat_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM chat_sessions WHERE id = ANY(:ids) AND knowledge_repository_touched_at IS NOT NULL"
                ),
                {"ids": list(chat_ids)},
            ).all()
        return {row[0] for row in rows}

    def private_ids(self, chat_ids: list[str]) -> set[str]:
        if not chat_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id FROM chat_sessions WHERE id = ANY(:ids) AND private_since IS NOT NULL"),
                {"ids": list(chat_ids)},
            ).all()
        return {row[0] for row in rows}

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
        params = {
            "id": chat_id,
            "uid": user_id,
            "allowed": allowed_origins,
            "legacy_surfaces": legacy_surfaces,
            "legacy_slack": legacy_slack,
            "refused": refused_origins,
        }
        own = self._private_eligibility("cs", refused=True)
        orphan_parent = self._private_eligibility("par", parent_clause=False, refused=True)
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT 1 FROM chat_sessions cs WHERE cs.id = :id AND ({own} OR ("
                    + self._private_eligibility("cs", parent_clause=False, refused=True)
                    + " AND cs.delegation_depth <> 0 AND EXISTS (SELECT 1 FROM chat_sessions par "
                    f"WHERE par.id = cs.delegated_from AND par.private_since IS NULL AND par.delegated_from IS NULL "
                    f"AND par.delegation_depth = 0 AND {orphan_parent})))"
                ),
                params,
            ).first()
        return row is not None

    def set_title(self, chat_id: str, title: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET title = :title WHERE id = :id"),
                {"title": title, "id": chat_id},
            )

    def set_model(self, chat_id: str, model: str | None, model_provider: str | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET model = :model, model_provider = :model_provider WHERE id = :id"),
                {"model": model, "model_provider": model_provider if model is not None else None, "id": chat_id},
            )

    def set_title_if_unset(self, chat_id: str, title: str) -> bool:
        """Set ``title`` only while the session still has none; ``True`` if
        this call wrote it. One conditional UPDATE, so a rename that landed
        while the caller was busy (auto-title awaiting the model while the
        user renamed the chat) is never overwritten. Mirrors
        ``ChatRepository.set_title_if_unset``."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE chat_sessions SET title = :title WHERE id = :id AND (title IS NULL OR title = '')"),
                {"title": title, "id": chat_id},
            )
            return (result.rowcount or 0) > 0

    def set_pinned(self, chat_id: str, pinned: bool) -> None:
        """Pin (``pinned_at = now``) or unpin (``pinned_at = NULL``) a session.

        Mirrors ``ChatRepository.set_pinned``: re-pinning re-stamps the
        timestamp, moving the session to the front of the Pinned group.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET pinned_at = :ts WHERE id = :id"),
                {"ts": datetime.now(timezone.utc) if pinned else None, "id": chat_id},
            )

    def archive_empty_user_sessions(
        self,
        user_email: str,
        *,
        surface: Optional[Surface] = None,
        exclude_ids: Optional[Collection[str]] = None,
    ) -> int:
        """Soft-archive every empty (zero-message) session owned by
        ``user_email``, except ``exclude_ids``. Returns the number archived.

        Empty = no rows in chat_messages. ``message_count`` is kept current
        on PG, but we filter on the actual child count via NOT EXISTS so the
        semantics match the DuckDB LEFT JOIN exactly.
        """
        params: dict = {"user_email": user_email}
        sql = (
            "UPDATE chat_sessions s SET archived = TRUE "
            "WHERE s.user_email = :user_email "
            "  AND s.archived = FALSE "
            "  AND s.agent_thread IS NULL "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM chat_messages m WHERE m.session_id = s.id)"
        )
        if surface is not None:
            sql += " AND s.surface = :surface"
            params["surface"] = surface.value
        keep = list(dict.fromkeys(exclude_ids or ()))
        if keep:
            names = [f"keep_{i}" for i in range(len(keep))]
            sql += " AND s.id NOT IN (" + ", ".join(f":{n}" for n in names) + ")"
            params.update(dict(zip(names, keep)))
        with self._engine.begin() as conn:
            result = conn.execute(sa.text(sql), params)
        return result.rowcount if result.rowcount is not None else 0

    def hard_delete_user_sessions(self, user_email: str) -> int:
        from src.repositories.copilot_background_runs_pg import lock_privacy_on, scrub_bindings_on

        with self._engine.begin() as conn:
            lock_privacy_on(conn, exclusive=True)
            session_ids = list(
                conn.execute(
                    sa.text("SELECT id FROM chat_sessions WHERE user_email = :ue"), {"ue": user_email}
                ).scalars()
            )
            scrub_bindings_on(conn, session_ids=session_ids)
            n = (
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM chat_sessions WHERE user_email = :ue"),
                    {"ue": user_email},
                ).scalar()
                or 0
            )
            # ON DELETE CASCADE removes child chat_messages automatically;
            # migration 0117's tables have no cascade, so they are handled
            # here (see `hard_delete_session` for why one is deleted and the
            # other only loses its identity columns).
            conn.execute(
                sa.text(
                    "DELETE FROM chat_message_feedback WHERE session_id IN "
                    "(SELECT id FROM chat_sessions WHERE user_email = :ue)"
                ),
                {"ue": user_email},
            )
            conn.execute(
                sa.text(
                    "DELETE FROM agent_thread_post_receipts WHERE session_id IN "
                    "(SELECT id FROM chat_sessions WHERE user_email = :ue)"
                ),
                {"ue": user_email},
            )
            conn.execute(
                sa.text(
                    "UPDATE llm_calls SET session_id = NULL, turn_id = NULL, user_id = NULL "
                    "WHERE session_id IN (SELECT id FROM chat_sessions WHERE user_email = :ue)"
                ),
                {"ue": user_email},
            )
            conn.execute(
                sa.text("DELETE FROM chat_sessions WHERE user_email = :ue"),
                {"ue": user_email},
            )
        return int(n)

    # --- sandbox pause/resume refs -----------------------------------------

    def set_sandbox_ref(self, session_id: str, *, sandbox_id: str, runner_pid: int, fresh_runner: bool = False) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET relay_protocol_version = CASE "
                    "WHEN NOT :fresh_runner AND sandbox_id = :sandbox_id AND runner_pid = :runner_pid "
                    "THEN relay_protocol_version ELSE NULL END, "
                    "sandbox_id = :sandbox_id, runner_pid = :runner_pid, sandbox_paused_at = NULL WHERE id = :id"
                ),
                {"sandbox_id": sandbox_id, "runner_pid": runner_pid, "fresh_runner": fresh_runner, "id": session_id},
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
        if version == 5 or sandbox_id.startswith("copilot-gateway:"):
            return False
        with self._engine.begin() as conn:
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, lease_expires_at > now() AS lease_live, quiesce_generation "
                        "FROM chat_owner WHERE chat_id = :id FOR SHARE"
                    ),
                    {"id": session_id},
                )
                .mappings()
                .first()
            )
            if owner_gateway is None and owner_generation is None:
                if owner is not None and owner["lease_live"]:
                    return False
            elif (
                owner is None
                or owner["owner_gateway"] != owner_gateway
                or owner["generation"] != owner_generation
                or not owner["lease_live"]
            ):
                return False
            if (require_not_quiescing or version == 4) and (
                owner_gateway is None
                or owner_generation is None
                or owner is None
                or not owner["lease_live"]
                or owner["quiesce_generation"] is not None
            ):
                return False
            return (
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET relay_protocol_version = :version "
                        "WHERE id = :id AND sandbox_id = :sandbox_id AND runner_pid = :runner_pid "
                        "AND :version <> 0 "
                        "AND (relay_protocol_version IS NULL OR relay_protocol_version NOT IN (0, 4, 5) OR :version = 4) "
                        "AND (:version <> 4 OR relay_protocol_version IN (0, 4)) "
                        "AND (CAST(:owner_gateway AS text) IS NOT NULL OR NOT EXISTS "
                        "(SELECT 1 FROM chat_owner WHERE chat_id = :id AND lease_expires_at > now())) "
                        "RETURNING id"
                    ),
                    {
                        "version": version,
                        "id": session_id,
                        "sandbox_id": sandbox_id,
                        "runner_pid": runner_pid,
                        "owner_gateway": owner_gateway,
                    },
                ).first()
                is not None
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
        idle_timeout_ms: int = 60000,
    ) -> RunnerOwnerClaim | None:
        conn = self._engine.connect()
        try:
            transaction = conn.begin()
            conn.execute(sa.text("SET LOCAL lock_timeout = 2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout = 2000"))
            conn.execute(sa.text(f"SET LOCAL idle_in_transaction_session_timeout = {int(idle_timeout_ms)}"))
            if (retirement and (lock_ref is None or lock_ref[2] not in (0, 4, 5))) or (
                require_expired and not retirement
            ):
                transaction.rollback()
                conn.close()
                return None
            lease = "lease_expires_at <= now()" if require_expired else "lease_expires_at > now()"
            lock = "FOR UPDATE" if retirement else "FOR SHARE"
            found = conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_owner WHERE chat_id = :id AND owner_gateway = :owner "
                    f"AND generation = :generation AND {lease} {lock}"
                ),
                {"id": session_id, "owner": owner_gateway, "generation": owner_generation},
            ).first()
            if found is not None:
                claim = RunnerOwnerClaim(conn, transaction, owner_gateway, owner_generation)
                if lock_ref is None or claim.lock_ref(session_id, lock_ref, retirement=retirement):
                    return claim
            transaction.rollback()
        except sa.exc.OperationalError:
            conn.close()
            if retirement:
                return None
            raise
        except BaseException:
            conn.close()
            raise
        conn.close()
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
        from app.chat.copilot_gateway_authority import gateway_reference

        if not gateway_reference(executor_ref) or type(capacity) is not int or not 1 <= capacity <= 32:
            raise ValueError("Invalid Copilot foreground reservation")
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = 2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout = 2000"))
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('copilot-gateway-capacity'))"))
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, lease_expires_at > now() AS live, quiesce_generation "
                        "FROM chat_owner WHERE chat_id=:id FOR UPDATE"
                    ),
                    {"id": session_id},
                )
                .mappings()
                .first()
            )
            if (
                owner is None
                or (owner["owner_gateway"], owner["generation"]) != (owner_gateway, owner_generation)
                or not owner["live"]
                or owner["quiesce_generation"] is not None
            ):
                return "fenced"
            row = (
                conn.execute(
                    sa.text(
                        "SELECT sandbox_id, runner_pid, relay_protocol_version, archived FROM chat_sessions WHERE id=:id FOR UPDATE"
                    ),
                    {"id": session_id},
                )
                .mappings()
                .first()
            )
            if row is None or row["archived"]:
                return "fenced"
            current = (row["sandbox_id"], row["runner_pid"], row["relay_protocol_version"])
            if current[0] == executor_ref and current[2] == 5 and current == expected_ref:
                return "reserved"
            if current != expected_ref:
                return "fenced"
            retained = conn.execute(
                sa.text(
                    "SELECT count(*) FROM chat_sessions WHERE sandbox_id LIKE 'copilot-gateway:%' OR relay_protocol_version=5"
                )
            ).scalar_one()
            if retained >= capacity:
                return "capacity"
            if current != (None, None, None):
                return "fenced"
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET sandbox_id=:ref, runner_pid=NULL, relay_protocol_version=5, sandbox_paused_at=NULL WHERE id=:id"
                ),
                {"id": session_id, "ref": executor_ref},
            )
            return "reserved"

    def bind_gateway_pid(
        self,
        session_id: str,
        *,
        executor_ref: str,
        runner_pid: int,
        owner_gateway: str,
        owner_generation: int,
    ) -> bool:
        from app.chat.copilot_gateway_authority import gateway_reference

        if not gateway_reference(executor_ref) or type(runner_pid) is not int or runner_pid <= 0:
            return False
        with self._engine.begin() as conn:
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, lease_expires_at > now() AS live, quiesce_generation FROM chat_owner WHERE chat_id=:id FOR SHARE"
                    ),
                    {"id": session_id},
                )
                .mappings()
                .first()
            )
            if (
                owner is None
                or (owner["owner_gateway"], owner["generation"]) != (owner_gateway, owner_generation)
                or not owner["live"]
                or owner["quiesce_generation"] is not None
            ):
                return False
            return (
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET runner_pid=:pid WHERE id=:id AND sandbox_id=:ref AND relay_protocol_version=5 AND (runner_pid IS NULL OR runner_pid=:pid) AND NOT archived"
                    ),
                    {"id": session_id, "ref": executor_ref, "pid": runner_pid},
                ).rowcount
                == 1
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
    ) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = 2000"))
            conn.execute(sa.text("SET LOCAL statement_timeout = 2000"))
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, lease_expires_at > now() AS lease_live, quiesce_generation "
                        "FROM chat_owner WHERE chat_id = :id FOR SHARE"
                    ),
                    {"id": session_id},
                )
                .mappings()
                .first()
            )
            if owner_gateway is None and owner_generation is None:
                if owner is not None and owner["lease_live"]:
                    return False
            elif (
                owner is None
                or owner["owner_gateway"] != owner_gateway
                or owner["generation"] != owner_generation
                or not owner["lease_live"]
            ):
                return False
            result = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET sandbox_id = :sandbox, runner_pid = :pid, "
                    "sandbox_paused_at = NULL, relay_protocol_version = NULL "
                    "WHERE id = :id AND sandbox_id IS NOT DISTINCT FROM :expected_sandbox "
                    "AND runner_pid IS NOT DISTINCT FROM CAST(:expected_pid AS integer) "
                    "AND relay_protocol_version IS NOT DISTINCT FROM CAST(:expected_version AS integer) "
                    "AND ((CAST(:owner AS text) IS NULL AND NOT EXISTS "
                    "(SELECT 1 FROM chat_owner WHERE chat_id = :id AND lease_expires_at > now())) "
                    "OR EXISTS (SELECT 1 FROM chat_owner WHERE chat_id = :id AND owner_gateway = :owner "
                    "AND generation = :generation AND lease_expires_at > now()))"
                ),
                {
                    "id": session_id,
                    "sandbox": sandbox_id,
                    "pid": runner_pid,
                    "expected_sandbox": expected_sandbox_id,
                    "expected_pid": expected_runner_pid,
                    "owner": owner_gateway,
                    "generation": owner_generation,
                    "expected_version": expected_protocol_version,
                },
            )
            return result.rowcount == 1

    def clear_sandbox_ref(self, session_id: str) -> None:
        """Wipe all three sandbox columns plus relay_protocol_version —
        called on real kill/error teardown."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions "
                    "SET sandbox_id = NULL, runner_pid = NULL, sandbox_paused_at = NULL, "
                    "relay_protocol_version = NULL "
                    "WHERE id = :id"
                ),
                {"id": session_id},
            )

    def set_sandbox_paused_at(self, session_id: str, paused_at: Optional[datetime]) -> None:
        """Set or clear the paused timestamp. Pass None to clear (resume path)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET sandbox_paused_at = :paused_at WHERE id = :id"),
                {"paused_at": paused_at, "id": session_id},
            )

    def list_paused_sessions(self, *, paused_before: datetime) -> list[ChatSession]:
        """Return sessions whose sandbox_paused_at is set and older than paused_before."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE sandbox_paused_at IS NOT NULL AND sandbox_paused_at < :cutoff"
                    ),
                    {"cutoff": paused_before},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(r) for r in rows]

    def list_agent_computer_sessions(self, agent_id: str) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_sessions WHERE agent_id = :agent_id AND sandbox_id LIKE 'computer:%'"),
                    {"agent_id": agent_id},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(r) for r in rows]

    def list_recently_active(self, *, limit: int = 200) -> list[ChatSession]:
        """Sessions with at least one message, most-recently-active first,
        capped at *limit*. Cross-user (no owner filter) — same shape as
        ``list_paused_sessions`` above, just ordered/capped instead of
        filtered on the pause marker. ``last_message_at`` is maintained
        directly on this table on Postgres (see module docstring), so this
        is a plain indexless scan+sort, no derived aggregate.

        Used by the session-pipeline chat-export sweep
        (``services/session_pipeline/runner.py``, F4 — audit-full-coverage
        plan) to find export candidates without an O(users) fan-out over
        every registered user.

        A seeded system identity's sessions are left out BEFORE the cap,
        with the same predicate ``list_completed_between`` uses: the sweep
        cannot export them anyway (``export_chat_session_jsonl`` refuses
        them), and letting them occupy the capped page would let a run of
        drafter turns starve an older analyst session the kill hook missed
        out of every sweep, for as long as the drafter stays busier.
        """
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS, SYSTEM_IDENTITY_KIND

        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE last_message_at IS NOT NULL "
                        # A builder conversation is left out here for the
                        # same two reasons as in `list_completed_between`
                        # (it is someone configuring Agnes, not talking
                        # about their data) and as the system identity
                        # below (it must not occupy the capped page and
                        # starve an older analyst session out of every
                        # sweep). Devin Review, #2736.
                        "AND profile IS NULL "
                        "AND channel_thread_id IS NULL "
                        "AND lower(user_email) <> ALL(:system_emails) "
                        "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.email = chat_sessions.user_email "
                        "AND u.kind = :system_kind) "
                        "ORDER BY last_message_at DESC LIMIT :limit"
                    ),
                    {
                        "limit": limit,
                        "system_emails": list(SYSTEM_IDENTITY_EMAILS),
                        "system_kind": SYSTEM_IDENTITY_KIND,
                    },
                )
                .mappings()
                .all()
            )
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
        """One page of sessions "completed" in ``[since, until)`` -- the
        conversation-corpus export's cursor source (design 2026-09-08 §3.12).

        A session counts as completed for the window purely by
        ``last_message_at`` falling in it, regardless of ``archived``: the
        export reads what happened, not what is still open in a sidebar.
        Ordered ``(last_message_at, id)`` ascending -- deterministic
        regardless of how many sessions share a timestamp -- and ``after``
        (from a prior page's last row) resumes strictly past that position,
        the same keyset shape ``corpus_file_events_pg.py::list_for_corpus_ids``
        uses. Returns lean rows (id/surface/agent_id/user_email/
        last_message_at), not a full :class:`ChatSession` -- the export never
        needs the other columns and a ``SELECT *`` would carry them for
        nothing.

        ``surfaces`` (a tuple, ``surface = ANY(:surfaces)``) filters IN the
        query itself -- one or many surfaces, or ``None``/empty for no
        filter -- rather than the caller fetching every surface and
        discarding rows client-side after the fact: a client-side filter on
        a resumable walk lets an excluded row's position get skipped
        without ever being reflected in what the caller can safely resume
        from (push-sink defect fix, design 2026-09-08 §3.12).

        A session owned by a seeded system identity is left out here, in
        the query, for the same keyset reason: the semantic drafter's
        headless auto-draft turns (``app.auth.system_users``) are Agnes
        talking to itself, and every consumer of this page -- the
        conversation-corpus export, the chat-corpus facet extraction --
        reads it as what people said. Filtering the returned rows instead
        would let a page consist entirely of plumbing and hand the caller
        nothing to advance its watermark past. The predicate is
        ``src.service_accounts.is_system_identity`` in SQL: ``users.kind =
        'system'`` OR the e-mail on the canonical list, so a row that
        predates the 0098 backfill is still recognised.
        """
        from src.instance_mirror.gate import own_sql
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS, SYSTEM_IDENTITY_KIND

        clauses = [
            "last_message_at IS NOT NULL",
            "last_message_at >= :since",
            "last_message_at < :until",
            # A builder conversation is the same class of exclusion as the
            # system-identity one below, arriving by a different door: it runs
            # under the OWNER's identity on purpose (that is what makes its
            # tool access theirs), so no identity predicate can see it. It is
            # still someone configuring an agent rather than a conversation
            # about their data, and it was being extracted and billed as one.
            "profile IS NULL",
            "channel_thread_id IS NULL",
            "private_since IS NULL",
            own_sql(source="'chat'", thread="chat_sessions.id"),
            "lower(user_email) <> ALL(:system_emails)",
            "NOT EXISTS (SELECT 1 FROM users u WHERE u.email = chat_sessions.user_email AND u.kind = :system_kind)",
            visible_sql("chat_sessions"),
        ]
        params: dict = with_run(
            {
                "since": since,
                "until": until,
                "limit": limit,
                "system_emails": list(SYSTEM_IDENTITY_EMAILS),
                "system_kind": SYSTEM_IDENTITY_KIND,
            }
        )
        if surfaces:
            clauses.append("surface = ANY(:surfaces)")
            params["surfaces"] = list(surfaces)
        if agent_id is not None:
            clauses.append("agent_id = :agent_id")
            params["agent_id"] = agent_id
        if after is not None:
            after_ts, after_id = after
            clauses.append("(last_message_at, id) > (:after_ts, :after_id)")
            params["after_ts"] = after_ts
            params["after_id"] = after_id
        query = (
            "SELECT id, surface, agent_id, user_email, last_message_at FROM chat_sessions "
            "WHERE " + " AND ".join(clauses) + " ORDER BY last_message_at ASC, id ASC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(query), params).mappings().all()
        return [dict(r) for r in rows]
