"""Postgres repository for ``chat_message_feedback`` — the thumbs up/down
quality signal on a chat turn (design 2026-09-08, §3.5).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/chat_message_feedback.py`` DuckDB
sibling: the table landed after the DuckDB app-state backend was frozen, is
registered ``PG``-only in :data:`src.repositories._REGISTRY`, and resolving
it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)". Reach it only through
``src.repositories.chat_message_feedback_repo()``, never by instantiating
this class.

One row per ``(turn_id, user_id)`` — a second submit on the same turn
UPDATEs it (``ON CONFLICT``) rather than piling up a second opinion, which
is also what makes "the user changed their mind" show up as one current
verdict instead of a history to reconcile.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: ``chat_message_feedback.source`` vocabulary — the migration-0152 CHECK.
FEEDBACK_SOURCES = ("user", "external_outcome")


class ChatMessageFeedbackPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(
        self,
        *,
        session_id: str,
        turn_id: str,
        user_id: str,
        verdict: str,
        comment: str | None = None,
        reasons: list[str] | None = None,
        message_id: str | None = None,
        source: str = "user",
        external_ref: str | None = None,
    ) -> dict[str, Any]:
        """File (or update) one verdict for ``(turn_id, user_id)``.

        A first submit inserts a fresh row and stamps ``id``; a second
        submit for the same turn/user pair UPDATEs verdict/comment/
        message_id/``updated_at`` in place and keeps the ORIGINAL ``id`` and
        ``created_at`` — the row's identity is the (turn, user) pair, not
        this call.

        ``source`` is ``'user'`` for a person's thumb (the default, and every
        pre-0152 row) or ``'external_outcome'`` for what became of an agent
        run's work, which the outcome endpoint files under
        ``user_id='external:<run_id>:<kind>'`` — so the same ``(turn, user)`` identity
        makes a re-report of one outcome kind an update, never a second row.
        ``external_ref`` is that outcome's reference (a pull request URL).
        """
        if source not in FEEDBACK_SOURCES:
            raise ValueError(f"source must be one of {FEEDBACK_SOURCES}, got {source!r}")
        new_id = str(uuid4())
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_message_feedback
                      (id, session_id, turn_id, message_id, user_id, verdict, comment, reasons,
                       source, external_ref, created_at, updated_at)
                    VALUES
                      (:id, :session_id, :turn_id, :message_id, :user_id, :verdict, :comment, :reasons,
                       :source, :external_ref, current_timestamp, current_timestamp)
                    ON CONFLICT (turn_id, user_id) DO UPDATE
                      SET verdict = EXCLUDED.verdict,
                          comment = EXCLUDED.comment,
                          reasons = EXCLUDED.reasons,
                          message_id = EXCLUDED.message_id,
                          source = EXCLUDED.source,
                          external_ref = EXCLUDED.external_ref,
                          updated_at = current_timestamp
                    """
                ),
                {
                    "id": new_id,
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "message_id": message_id,
                    "user_id": user_id,
                    "verdict": verdict,
                    "comment": comment,
                    "reasons": reasons or None,
                    "source": source,
                    "external_ref": external_ref,
                },
            )
        row = self.get(turn_id, user_id)
        assert row is not None  # just inserted-or-updated in the same engine
        return row

    def set_verdict(self, *, session_id: str, turn_id: str, user_id: str, verdict: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO chat_message_feedback
                      (id, session_id, turn_id, user_id, verdict, source, created_at, updated_at)
                    VALUES
                      (:id, :session_id, :turn_id, :user_id, :verdict, 'user', current_timestamp, current_timestamp)
                    ON CONFLICT (turn_id, user_id) DO UPDATE
                      SET comment = CASE WHEN chat_message_feedback.verdict = EXCLUDED.verdict
                                         THEN chat_message_feedback.comment END,
                          reasons = CASE WHEN chat_message_feedback.verdict = EXCLUDED.verdict
                                         THEN chat_message_feedback.reasons END,
                          verdict = EXCLUDED.verdict,
                          source = 'user',
                          external_ref = NULL,
                          updated_at = current_timestamp
                    """
                ),
                {
                    "id": str(uuid4()),
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "user_id": user_id,
                    "verdict": verdict,
                },
            )
        row = self.get(turn_id, user_id)
        assert row is not None
        return row

    def get(self, turn_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_message_feedback WHERE turn_id = :turn_id AND user_id = :user_id"),
                    {"turn_id": turn_id, "user_id": user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_feedback(
        self,
        *,
        since: datetime | None = None,
        verdict: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """The feedback queue, newest first; ``since``/``verdict`` narrow it.

        Newest by ``updated_at``, not ``created_at``: :meth:`upsert` keeps a
        row's original ``created_at`` when someone changes their mind, so an
        admin looking at "the last day of feedback" would otherwise miss a
        verdict revised today on a turn rated last week (review finding).

        External-outcome rows are included and LABELLED by their ``source``
        column (and ``user_id='external:<run_id>:<kind>'``) rather than filtered out:
        "an agent's PR was reverted" belongs in the same review queue as a
        thumbs-down, and a reader can tell the two apart.
        """
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit}
        if since is not None:
            clauses.append("updated_at >= :since")
            params["since"] = since
        if verdict is not None:
            clauses.append("verdict = :verdict")
            params["verdict"] = verdict
        where = " AND ".join(clauses) if clauses else "TRUE"
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM chat_message_feedback WHERE {where} ORDER BY updated_at DESC LIMIT :limit"),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def prune_older_than(self, days: int) -> int:
        """Delete feedback rows older than ``days``.

        Wired to the daily ``retention-prune`` sweep as the ``chat_feedback``
        trail (``retention.chat_feedback_days``, default 0 = keep forever):
        a thumbs-down comment is a person's free text about an answer, so an
        operator has to be able to put a clock on it.

        The clock runs from ``updated_at``, the row's own change timestamp:
        :meth:`upsert` keeps the original ``created_at`` when someone revises
        a verdict, so pruning on ``created_at`` would delete a comment
        written today because the first thumb on that turn was old.
        """
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM chat_message_feedback WHERE updated_at < :cutoff"), {"cutoff": cutoff}
            )
        return result.rowcount or 0

    def list_for_sessions(self, session_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Every feedback row for ``session_ids``, grouped by session and
        ordered oldest-first -- the conversation-corpus export's bulk read
        (design 2026-09-08 §3.12), one query for a whole page of sessions.
        """
        if not session_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_message_feedback "
                        "WHERE session_id = ANY(:session_ids) ORDER BY session_id ASC, created_at ASC"
                    ),
                    {"session_ids": list(session_ids)},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["session_id"], []).append(dict(r))
        return out

    def session_ids_updated_between(
        self,
        since: datetime,
        until: datetime,
        *,
        limit: int = 500,
        surfaces: tuple[str, ...] | None = None,
        after: tuple[datetime, str] | None = None,
    ) -> list[tuple[str, datetime]]:
        """``(session_id, latest_updated_at)`` pairs whose feedback changed
        in ``[since, until)`` -- the conversation-corpus push sink's "late
        feedback" aux sweep (design 2026-09-08 §3.12, push-sink defect
        fix): a thumbs-up/down landing after its conversation already
        settled and was delivered never moves the sink's MAIN watermark
        (that one tracks ``chat_sessions.last_message_at``, which a
        feedback write never touches), so this read is what lets a SECOND
        watermark catch it and re-deliver the record with the feedback
        included.

        ``updated_at``, not ``created_at``, is the change signal:
        :meth:`upsert` refreshes ``updated_at`` on BOTH a first submit and a
        later verdict/comment change, while ``created_at`` only ever
        reflects the FIRST submit -- a verdict flip after the fact would
        never surface here on ``created_at`` alone.

        ``surfaces``, when given, joins ``chat_sessions`` and filters
        ``surface = ANY(:surfaces)`` IN THE QUERY -- the same push-down
        shape ``ChatSessionsPgRepository.list_completed_between`` uses for
        the main walk. An excluded surface's feedback must never consume a
        slot in the capped page any more than an excluded surface's
        conversation is fetched by the main walk; filtering client-side
        after this read would let it do exactly that.

        ``after``, when given, is a ``(timestamp, session_id)`` keyset
        position -- the same shape :meth:`ExportWatermarksPgRepository.get`
        returns -- and only rows strictly past it (``HAVING (MAX(updated_at),
        session_id) > (:after_ts, :after_id)``) are returned, making a
        feedback burst wider than ``limit`` resumable across runs instead of
        losing everything past the first page: the caller persists the last
        returned pair and passes it back in as ``after`` on the next call.

        Grouped (not a raw row scan) so one session with several feedback
        writes in the window still yields ONE row; ordered by each session's
        latest write ascending, tiebroken by ``session_id``, so a capped
        page is deterministic and the keyset above is well-defined.

        A seeded system identity's session is left out here too -- the same
        predicate ``ChatSessionPgRepository.list_completed_between`` applies
        to the main walk, for the same reason: the corpus is what people
        said, and feedback filed against Agnes talking to itself must
        neither re-deliver that conversation nor consume a slot in this
        capped page. The ``chat_sessions`` join is therefore unconditional;
        ``surfaces`` merely adds its clause to it.
        """
        from src.service_accounts import SYSTEM_IDENTITY_EMAILS, SYSTEM_IDENTITY_KIND

        clauses = [
            "f.updated_at >= :since",
            "f.updated_at < :until",
            "cs.channel_thread_id IS NULL",
            "lower(cs.user_email) <> ALL(:system_emails)",
            "NOT EXISTS (SELECT 1 FROM users u WHERE u.email = cs.user_email AND u.kind = :system_kind)",
        ]
        params: dict[str, Any] = {
            "since": since,
            "until": until,
            "limit": limit,
            "system_emails": list(SYSTEM_IDENTITY_EMAILS),
            "system_kind": SYSTEM_IDENTITY_KIND,
        }
        join_sql = " JOIN chat_sessions cs ON cs.id = f.session_id"
        if surfaces:
            clauses.append("cs.surface = ANY(:surfaces)")
            params["surfaces"] = list(surfaces)
        having_sql = ""
        if after is not None:
            after_ts, after_id = after
            having_sql = " HAVING (MAX(f.updated_at), f.session_id) > (:after_ts, :after_id)"
            params["after_ts"] = after_ts
            params["after_id"] = after_id
        query = (
            "SELECT f.session_id AS session_id, MAX(f.updated_at) AS latest "
            "FROM chat_message_feedback f" + join_sql + " WHERE " + " AND ".join(clauses) + " "
            "GROUP BY f.session_id" + having_sql + " "
            "ORDER BY latest ASC, session_id ASC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(query), params).mappings().all()
        return [(r["session_id"], r["latest"]) for r in rows]

    def capability_evidence(
        self, *, since: datetime, limit: int, agent_id: str | None = None, receiver_id: str | None = None
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "f.verdict = 'up'",
            "f.source = 'user'",
            "f.created_at >= :since",
            "ag.deleted_at IS NULL",
            "f.user_id <> ag.owner_user_id",
            live_person_sql("f.user_id"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if agent_id is not None:
            clauses.append("cs.agent_id = :agent")
            params["agent"] = agent_id
        if receiver_id is not None:
            clauses.append("f.user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT f.session_id AS ref, cs.agent_id AS holder_id, f.user_id AS receiver_user_id, "
                        "min(f.created_at) AS occurred_at, f.session_id AS thread_id "
                        "FROM chat_message_feedback f JOIN chat_sessions cs ON cs.id = f.session_id "
                        "JOIN agents ag ON ag.id = cs.agent_id "
                        f"WHERE {' AND '.join(clauses)} GROUP BY f.session_id, cs.agent_id, f.user_id "
                        "ORDER BY occurred_at DESC, f.session_id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
