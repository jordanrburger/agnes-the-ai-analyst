"""Postgres-backed repository for ``session_facets`` (0122_session_facets).

PG-ONLY under the A3 PG-first ratchet — no DuckDB sibling, no DuckDB
``_REGISTRY`` backend. Resolving ``session_facets_repo()`` on a DuckDB
instance raises ``RequiresPostgresBackend`` and the handler in
``app/main.py`` answers a typed ``501``.

Aggregation happens in SQL, not in Python. The admin page's summary is five
GROUP BYs over a table that grows with every conversation the instance ever
had; pulling rows into the process to count them would be the obvious way to
make this page the slowest one in the admin area.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from app.version import APP_VERSION
from src.brain_testing.visibility import visible, visible_sql, with_run
from src.instance_mirror.gate import own_clause
from src.models.agents import Agent
from src.models.rbac import User
from src.models.session_facets import SessionFacet
from src.models.session_taxonomy import SessionTaxonomyNode
from src.models.session_topics import SessionTopic, SessionTopicAssignment
from src.repositories.session_taxonomy_pg import (
    current_signal_sql,
    not_private_only_sql,
    not_private_sql,
    started_by_sql,
)
from src.session_analysis.reconcile import RECONCILE_VERSION
from src.session_analysis.record import MULTI_TURN_MIN_TURNS
from src.session_telemetry.clients import STORED_CLIENTS

_DELETE_CHUNK = 1000

#: Hard ceiling on a single list_facets page, whatever the caller asks for.
MAX_PAGE = 500


_FEEDBACK_SIGNAL_SOURCES = frozenset({"explicit_feedback", "external_outcome"})


def _verdict_provenance() -> dict[str, Any]:
    return {"reconcile_version": RECONCILE_VERSION, "agnes_release": APP_VERSION}


UNPLACED = "__unplaced__"

PATH_COLUMNS = ("placement", "topic_id", "topic_name", "category_id", "category_name", "theme_id", "theme_name")

_PATHS = sa.table(
    "session_conversation_paths", sa.column("source"), sa.column("thread_id"), *map(sa.column, PATH_COLUMNS)
)


def _with_paths(table: sa.Table) -> sa.Join:
    return table.outerjoin(_PATHS, sa.and_(_PATHS.c.source == table.c.source, _PATHS.c.thread_id == table.c.thread_id))


def _taxonomy_live() -> sa.Exists:
    node = SessionTaxonomyNode.__table__
    return sa.exists().where(node.c.level == "category", node.c.status == "active")


def category_filter_sql(value: str, *, facet: str, param: str) -> tuple[str, dict[str, str]]:
    keys = f"({facet}.source, {facet}.thread_id) IN (SELECT source, thread_id FROM session_conversation_paths WHERE "
    if value == UNPLACED:
        return keys + "category_id IS NULL AND placement <> 'probe')", {}
    return keys + f"category_id = :{param} OR lower(category_name) = lower(:{param}))", {param: value}


MAX_SEARCH_TERMS = 8


def _orphaned_analyst_threads() -> sa.TextClause:
    return sa.text(
        "WITH analysed AS ("
        "SELECT thread_id, extracted_at AS at FROM session_facets "
        f"WHERE {visible_sql('session_facets')} AND source = 'analyst' "
        "UNION ALL SELECT thread_id, created_at FROM memory_signals "
        f"WHERE {visible_sql('memory_signals')} AND source = 'analyst' AND origin = 'session_analysis' "
        "UNION ALL SELECT thread_id, updated_at FROM memory_signal_captures "
        f"WHERE {visible_sql('memory_signal_captures')} AND source = 'analyst' "
        "UNION ALL SELECT thread_id, created_at FROM improvement_proposal_evidence "
        f"WHERE {visible_sql('improvement_proposal_evidence')} AND source = 'analyst' AND thread_id IS NOT NULL) "
        'SELECT a.thread_id FROM analysed a WHERE a.thread_id COLLATE "C" > :after '
        "GROUP BY a.thread_id HAVING max(a.at) < :before "
        "AND NOT EXISTS (SELECT 1 FROM client_sessions s WHERE s.client = ANY(:clients) "
        "AND s.client_session_id = a.thread_id) "
        "AND NOT EXISTS (SELECT 1 FROM usage_session_summary u "
        "WHERE u.session_id = a.thread_id OR u.session_file = a.thread_id) "
        'ORDER BY a.thread_id COLLATE "C" LIMIT :limit'
    )


def _not_private() -> Any:
    return sa.text(not_private_sql(SessionFacet.__tablename__))


def _readable() -> Any:
    return sa.and_(_not_private(), visible(SessionFacet.__table__))


def _own() -> Any:
    table = SessionFacet.__table__
    return own_clause(table, source=table.c.source, thread=table.c.thread_id)


def _started_by() -> Any:
    return sa.literal_column(started_by_sql(SessionFacet.__tablename__))


def _routed() -> Any:
    facet = SessionFacet.__tablename__
    return sa.literal_column(
        f"({facet}.source = 'chat' AND (EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = {facet}.thread_id "
        "AND m.model IN ('routed', 'mixed')) OR EXISTS (SELECT 1 FROM llm_call_intents i "
        f"WHERE i.session_id = {facet}.thread_id)))"
    )


def _audience_terms(started_by: str | None, user_id: str | None, agent_id: str | None) -> list[Any]:
    table = SessionFacet.__table__
    terms: list[Any] = []
    if started_by:
        terms.append(_started_by() == started_by)
    if user_id:
        terms.append(table.c.user_id == user_id)
    if agent_id:
        terms.append(table.c.agent_id == agent_id)
    return terms


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def text_search_terms(q: str | None) -> list[str]:
    return (q or "").split()[:MAX_SEARCH_TERMS]


def _path_filter(table: sa.Table, column: str, value: str) -> Any:
    return sa.tuple_(table.c.source, table.c.thread_id).in_(
        sa.select(_PATHS.c.source, _PATHS.c.thread_id).where(_PATHS.c[column] == value)
    )


def _breakdown_row(r: Any) -> dict[str, Any]:
    return {
        **{key: value for key, value in r._mapping.items() if key.endswith(("_id", "_name"))},
        "total": int(r.total),
        "succeeded": int(r.succeeded or 0),
        "tokens": int(r.tokens or 0),
        "cost": float(r.cost or 0.0),
        "tool_errors": int(r.tool_errors or 0),
    }


class SessionFacetsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # -- writes ---------------------------------------------------------

    def upsert(self, row: dict[str, Any]) -> bool:
        """Insert or replace one conversation's facets, keyed (source, thread_id).

        Re-extraction is a REPLACE, never an append: a conversation has one
        current set of facets, and a prompt-version bump must not leave two
        generations of the same conversation double-counted in the aggregate.

        The replace is guarded on ``conversation_end`` so a SLOWER extraction
        of an OLDER state cannot win. Two jobs can be in flight over the same
        corpus — and each reads and extracts independently, so completion
        order is not read order. (The job queue's idempotency key dedupes
        against a RUNNING job too — see the partial unique index in
        ``src/repositories/jobs_pg.py`` — but two jobs can still overlap when
        one was enqueued under a different key, so this guard is not
        redundant.) Job A reads a thread ending 10:00, a turn lands, job B
        reads and stores the 10:05 version, then A finishes last. An unguarded upsert
        would leave A's stale facets stored permanently, because B has already
        advanced the watermark past that conversation and nothing revisits it.

        Freshness is the PAIR ``(conversation_end, prompt_version)``, compared
        lexicographically — not ``conversation_end`` alone. The two dimensions
        are independent: ``conversation_end`` orders the states of a
        conversation, ``prompt_version`` orders extraction generations OF one
        state. Accepting every equal-``conversation_end`` write (the obvious
        reading of "equal state, so not stale") is wrong across a prompt
        rollout, where two writers at the same ``conversation_end`` are
        running DIFFERENT prompts: worker A at v1 and worker B at v2 both read
        the 10:05 state, B stores v2 and advances the version-scoped
        ``session_facets:v2`` watermark, then A lands last and replaces it
        with v1 — permanently, since nothing at v2 revisits it.

        A prompt-version BUMP rewrites the row outright at the same
        ``conversation_end`` — that rewrite is the entire point of the bump.
        Within ONE generation a re-extraction is an equivalent result and
        still writes, with one exception: it may not replace an
        ``explicit_feedback`` verdict with anything else. An extraction that
        read the conversation before a thumb arrived, and lands after the
        late-feedback sweep reconciled it, carries exactly this equal pair;
        letting it through would restore the pre-feedback verdict for good,
        since feedback moves neither freshness field and the sweep's
        watermark is already past that update. Rule 1's precedence, expressed
        at the storage layer. An extraction that DID see the feedback
        reconciles to ``explicit_feedback`` itself and is unaffected.

        Null policy — ``conversation_end`` is genuinely absent for a chat
        session whose last records carry no timestamp. A stored NULL is
        overwritten by anything (any observation beats none); an incoming NULL
        never overwrites a stored timestamp (it cannot be shown to be newer).

        Returns True when the row was written, False when an existing NEWER row
        was kept. A False is worth logging by the caller: the conversation is
        already current, so it is not an error, but a persistent one would mean
        ``conversation_end`` moving backwards, which no supported path does.
        """
        table = SessionFacet.__table__
        insert = pg_insert(table).values(**{**row, **_verdict_provenance()})

        # The VERDICT and the FACETS have different freshness clocks, and this
        # is the verdict's.
        #
        # Two writers produce verdicts — a full extraction and the
        # late-feedback sweep — and both read a feedback snapshot first. The
        # conversation's own freshness pair cannot order them: an extraction
        # that snapshotted a thumbs-down and then blocked in its LLM call
        # writes at the same `(conversation_end, prompt_version)` as the sweep
        # that has meanwhile applied the thumbs-up replacing it. Neither can
        # `success_signal_source`, since BOTH rows say `explicit_feedback`.
        # Whoever lands last wins, which is not a policy.
        #
        # `feedback_seen_at` is the version each verdict was computed from, so
        # "newer feedback wins" becomes decidable. NULL orders below every
        # timestamp — no feedback seen, an analyst row, or a row predating the
        # column. Only the six verdict columns are held back: a stale-feedback
        # extraction may still carry a genuinely newer transcript, and those
        # facets should land.
        #
        # Deliberately NOT conditioned on `prompt_version`. The two are
        # independent clocks: the prompt version orders MODEL-derived facets,
        # `feedback_seen_at` orders the verdict. A newer generation that read
        # the conversation before a thumb landed is still newer as an
        # extraction and still rewrites every model facet — but it saw older
        # feedback, and nothing about a prompt bump makes an older snapshot
        # authoritative. A bump that saw the same feedback (or newer) does
        # re-decide the verdict, which is what a bump is for.
        keeps_stored_verdict = sa.and_(
            table.c.feedback_seen_at.isnot(None),
            sa.or_(
                insert.excluded.feedback_seen_at.is_(None),
                insert.excluded.feedback_seen_at < table.c.feedback_seen_at,
            ),
        )
        verdict_cols = (
            "task_succeeded",
            "failure_type",
            "failure_detail",
            "failure_category",
            "is_technical_failure",
            "success_signal_source",
            # Travels WITH the verdict it describes. Leaving it out would let
            # a refused write still lower the row's recorded feedback version,
            # and the next equally-stale write would then compare as fresh.
            "feedback_seen_at",
            "reconcile_version",
            "agnes_release",
        )
        keeps_stored_brain_use = sa.and_(
            sa.func.coalesce(sa.func.json_typeof(insert.excluded.brain_definitions), "null") != "array",
            insert.excluded.conversation_end == table.c.conversation_end,
        )
        update_cols = {
            c.name: (
                sa.case((keeps_stored_verdict, table.c[c.name]), else_=insert.excluded[c.name])
                if c.name in verdict_cols
                else sa.case((keeps_stored_brain_use, table.c[c.name]), else_=insert.excluded[c.name])
                if c.name == "brain_definitions"
                else insert.excluded[c.name]
            )
            for c in table.columns
            if c.name not in ("source", "thread_id")
        }
        stmt = insert.on_conflict_do_update(
            index_elements=["source", "thread_id"],
            set_=update_cols,
            where=sa.or_(
                table.c.conversation_end.is_(None),
                sa.and_(
                    insert.excluded.conversation_end.isnot(None),
                    sa.or_(
                        insert.excluded.conversation_end > table.c.conversation_end,
                        # Same state: the newer EXTRACTION GENERATION wins,
                        # and an equivalent re-extraction at the same
                        # generation still writes — the verdict it carries is
                        # policed by `keeps_stored_verdict` above rather than
                        # by refusing the whole row, so its facets land either
                        # way.
                        sa.and_(
                            insert.excluded.conversation_end == table.c.conversation_end,
                            insert.excluded.prompt_version >= table.c.prompt_version,
                        ),
                    ),
                ),
            ),
        )
        # RETURNING, not `rowcount`: the driver reports 0 for this statement
        # even when it inserts, so a rowcount test would call every successful
        # write a refusal. With `ON CONFLICT ... DO UPDATE ... WHERE`, a row
        # comes back exactly when the insert or the guarded update happened.
        stmt = stmt.returning(table.c.thread_id)
        with self._engine.begin() as conn:
            return conn.execute(stmt).first() is not None

    def update_reconciliation(
        self,
        *,
        source: str,
        thread_id: str,
        expected_conversation_end: datetime | None,
        expected_prompt_version: int | None,
        extracted_at: datetime,
        task_succeeded: bool,
        failure_type: str,
        failure_detail: str,
        failure_category: str | None,
        is_technical_failure: bool,
        success_signal_source: str,
        feedback_seen_at: datetime | None = None,
    ) -> bool:
        """Rewrite ONLY the reconciled verdict on one already-stored row.

        The late-feedback sweep's write (``app/worker/kinds_session_facets.py``).
        A thumb landing after extraction changes the verdict but nothing the
        model said, so this deliberately is not :meth:`upsert`: re-writing the
        whole row would hand the sweep's *stale copy* of every LLM-extracted
        column back to the database. That is a live race, not a hypothetical
        one — a concurrent fresh extraction at the SAME ``(conversation_end,
        prompt_version)`` passes :meth:`upsert`'s freshness guard (the version
        comparison there is ``>=``), so an equal-pair rewrite would silently
        undo it and the guard could not tell. Touching six columns cannot.

        The compare-and-set on ``(conversation_end, prompt_version)`` covers
        the other direction: a fresh extraction that moved the row on between
        the sweep's read and this write. The verdict was computed against a
        row that no longer exists, so it is dropped rather than applied —
        returning False.

        A False is NOT a benign outcome the caller may ignore. The obvious
        reading — "a newer row replaced it, and that extraction reconciled
        the same feedback itself" — is false whenever the extraction read the
        conversation BEFORE the thumb landed: its newer ``conversation_end``
        wins outright in :meth:`upsert` (the equal-pair downgrade rule above
        does not apply), so the stored verdict never saw the feedback. The
        caller re-reads and re-decides against whatever row actually won, and
        holds its cursor while any remain unresolved.

        ``IS NOT DISTINCT FROM``, not ``=``: ``conversation_end`` is
        genuinely NULL for a session whose messages carry no timestamp, and
        ``= NULL`` is never true — such a row could never be swept at all.
        """
        table = SessionFacet.__table__
        # Built in Python rather than as a bare SQL literal: a NULL bind with
        # no type attached makes Postgres refuse the statement outright
        # ("could not determine data type"). A caller with no observed
        # feedback can only win against a row that has none either.
        feedback_at_least_as_new = (
            table.c.feedback_seen_at.is_(None)
            if feedback_seen_at is None
            else sa.or_(
                table.c.feedback_seen_at.is_(None),
                sa.literal(feedback_seen_at, sa.DateTime(timezone=True)) >= table.c.feedback_seen_at,
            )
        )
        stmt = (
            sa.update(table)
            .where(
                sa.and_(
                    table.c.source == source,
                    table.c.thread_id == thread_id,
                    table.c.conversation_end.is_not_distinct_from(expected_conversation_end),
                    table.c.prompt_version.is_not_distinct_from(expected_prompt_version),
                    # The conversation pair alone cannot order two SWEEPS of
                    # the same unchanged conversation. Sweep A reads a
                    # thumbs-down and stalls; the user flips to thumbs-up and
                    # sweep B stores it; A then finishes, its pair still
                    # matches, and it restores the withdrawn failure. Both
                    # handlers can genuinely be in flight (the queue dedupes a
                    # pending key, not a running one, and the manual enqueue
                    # path has no key at all). So the same feedback ordering
                    # `upsert` applies is applied here: a verdict computed
                    # from older feedback never replaces one computed from
                    # newer.
                    feedback_at_least_as_new,
                )
            )
            .values(
                **({"is_probe": False} if success_signal_source in _FEEDBACK_SIGNAL_SOURCES else {}),
                **({"correct_refusal": None} if success_signal_source != "llm_verdict" else {}),
                extracted_at=extracted_at,
                task_succeeded=task_succeeded,
                failure_type=failure_type,
                failure_detail=failure_detail,
                failure_category=failure_category,
                is_technical_failure=is_technical_failure,
                success_signal_source=success_signal_source,
                # The feedback version this verdict was computed from — what
                # later writers order themselves against.
                feedback_seen_at=feedback_seen_at,
                **_verdict_provenance(),
            )
            .returning(table.c.thread_id)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).first() is not None

    # -- reads ----------------------------------------------------------

    def refresh_conversation(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_start: datetime | None,
        conversation_end: datetime | None,
        total_tokens: int | None,
        total_cost: float | None,
        expected_extracted_at: datetime,
    ) -> bool:
        stmt = (
            sa.update(SessionFacet)
            .where(
                SessionFacet.source == source,
                SessionFacet.thread_id == thread_id,
                SessionFacet.extracted_at == expected_extracted_at,
                sa.or_(SessionFacet.conversation_end.is_(None), SessionFacet.conversation_end <= conversation_end),
            )
            .values(
                conversation_start=conversation_start,
                conversation_end=conversation_end,
                total_tokens=total_tokens,
                total_cost=total_cost,
            )
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount > 0

    def rows_for_threads(self, source: str, thread_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Stored rows for an explicit list of thread ids, keyed by thread id.

        The late-feedback sweep's read. It needs the WHOLE row (the stored
        verdict, its provenance, and the freshness pair to compare-and-set
        on), for a handful of ids the feedback table named — so neither
        :meth:`get_cache_keys` (keys only) nor
        :meth:`list_facets` (no thread filter) answers it.

        Scoped by ``source`` because ``thread_id`` alone is not the key: the
        two corpora mint ids independently. Ids with no stored row are simply
        absent from the result — that conversation has not been extracted
        yet, and the main walk will pick it up with the feedback already
        folded in.
        """
        if not thread_ids:
            return {}
        table = SessionFacet.__table__
        stmt = sa.select(table).where(
            sa.and_(table.c.source == source, table.c.thread_id.in_(list(thread_ids)), visible(table))
        )
        with self._engine.connect() as conn:
            return {r.thread_id: dict(r._mapping) for r in conn.execute(stmt)}

    def final_answers(self, thread_ids: list[str], *, chars: int) -> dict[str, str]:
        wanted = list(dict.fromkeys(t for t in thread_ids if t))
        if not wanted:
            return {}
        stmt = sa.text(
            "SELECT ids.sid, LEFT(m.content, :chars) FROM unnest(CAST(:ids AS text[])) AS ids(sid) "
            "JOIN LATERAL (SELECT content FROM chat_messages WHERE session_id = ids.sid AND role = 'assistant' "
            "AND content IS NOT NULL AND TRIM(content) <> '' ORDER BY created_at DESC, id DESC LIMIT 1) m ON TRUE"
        )
        with self._engine.connect() as conn:
            return {sid: text or "" for sid, text in conn.execute(stmt, {"ids": wanted, "chars": int(chars)})}

    def get_cache_keys(self, source: str, thread_ids: list[str]) -> dict[str, tuple[datetime | None, int | None]]:
        """``{thread_id: (conversation_end, prompt_version)}`` for the given threads of one corpus.

        ``prompt_version`` is part of the key, not decoration. Bumping the
        processor's ``version`` makes the session-pipeline framework re-offer
        every file, and the same bump raises ``PROMPT_VERSION`` — but if the
        cache compared only ``conversation_end``, every re-offered session
        would match its stored row and be skipped, so a deliberate prompt
        change would silently rewrite nothing. Comparing the version too is
        what makes a bump actually reprocess the backlog.
        """
        if not thread_ids:
            return {}
        table = SessionFacet.__table__
        stmt = sa.select(table.c.thread_id, table.c.conversation_end, table.c.prompt_version).where(
            table.c.source == source, table.c.thread_id.in_(thread_ids), visible(table)
        )
        with self._engine.connect() as conn:
            return {r.thread_id: (r.conversation_end, r.prompt_version) for r in conn.execute(stmt)}

    def get_cache_key(self, source: str, thread_id: str) -> tuple[datetime | None, int | None] | None:
        """The cache key for ONE conversation, or ``None`` if it has none.

        The analyst driver is handed one session at a time by the runner, so
        it must not call :meth:`get_cache_keys` once per candidate — that is
        one round trip per session. This is the per-session equivalent,
        served by the (source, conversation_end) index.
        """
        table = SessionFacet.__table__
        stmt = sa.select(table.c.conversation_end, table.c.prompt_version).where(
            sa.and_(table.c.source == source, table.c.thread_id == thread_id, visible(table))
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return (row.conversation_end, row.prompt_version) if row else None

    def count_rows(self, source: str | None) -> int:
        table = SessionFacet.__table__
        stmt = sa.select(sa.func.count()).select_from(table).where(_readable())
        if source:
            stmt = stmt.where(table.c.source == source)
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def summary(
        self,
        since: datetime | None,
        source: str | None,
        *,
        started_by: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Aggregates for the admin page, computed in SQL."""
        table = SessionFacet.__table__

        def _scoped(stmt):
            stmt = stmt.where(_readable())
            if since is not None:
                stmt = stmt.where(table.c.conversation_start >= since)
            if source:
                stmt = stmt.where(table.c.source == source)
            return stmt

        def _filtered(stmt):
            return _scoped(stmt).where(*_audience_terms(started_by, user_id, agent_id))

        not_probe = sa.and_(table.c.is_probe.is_(False), table.c.correct_refusal.isnot(True))
        probes_sum = sa.func.sum(sa.case((table.c.is_probe.is_(True), 1), else_=0))
        refusals_sum = sa.func.sum(
            sa.case((sa.and_(table.c.is_probe.is_(False), table.c.correct_refusal.is_(True)), 1), else_=0)
        )
        succeeded_sum = sa.func.sum(sa.case((sa.and_(not_probe, table.c.task_succeeded.is_(True)), 1), else_=0))
        verdict_only_sum = sa.func.sum(
            sa.case((sa.and_(not_probe, table.c.success_signal_source == "llm_verdict"), 1), else_=0)
        )

        # Count the technical/behavioral split from the STORED column, not
        # from a second copy of the failure-type vocabulary. Reconciliation
        # already decided this per row (`is_technical_failure`); anything
        # that re-derives it — including the admin page's JavaScript — is a
        # duplicate definition that silently diverges the first time the
        # vocabulary changes.
        technical_sum = sa.func.sum(sa.case((sa.and_(not_probe, table.c.is_technical_failure.is_(True)), 1), else_=0))
        behavioral_sum = sa.func.sum(
            sa.case(
                (
                    sa.and_(
                        not_probe,
                        table.c.task_succeeded.is_(False),
                        table.c.is_technical_failure.is_(False),
                    ),
                    1,
                ),
                else_=0,
            )
        )
        totals_stmt = _filtered(
            sa.select(
                sa.func.count().filter(not_probe).label("total"),
                succeeded_sum.label("succeeded"),
                technical_sum.label("technical"),
                behavioral_sum.label("behavioral"),
                probes_sum.label("probes"),
                verdict_only_sum.label("verdict_only"),
                refusals_sum.label("correct_refusals"),
            )
        )

        def _breakdown(*keys: Any) -> Any:
            return (
                _filtered(
                    sa.select(
                        *keys,
                        sa.func.count().label("total"),
                        succeeded_sum.label("succeeded"),
                        sa.func.coalesce(sa.func.sum(table.c.total_tokens), 0).label("tokens"),
                        sa.func.coalesce(sa.func.sum(table.c.total_cost), 0.0).label("cost"),
                        sa.func.coalesce(sa.func.sum(table.c.tool_error_count), 0).label("tool_errors"),
                    ).select_from(_with_paths(table))
                )
                .where(not_probe)
                .group_by(*keys)
                .order_by(sa.desc(sa.func.count()), *keys)
            )

        by_category_stmt = _breakdown(
            _PATHS.c.category_id, _PATHS.c.category_name, _PATHS.c.theme_id, _PATHS.c.theme_name
        )
        by_theme_stmt = _breakdown(_PATHS.c.theme_id, _PATHS.c.theme_name)

        by_failure_stmt = (
            _filtered(sa.select(table.c.failure_type, sa.func.count().label("total")))
            .where(table.c.task_succeeded.is_(False))
            .where(not_probe)
            .where(table.c.failure_type.isnot(None))
            .where(table.c.failure_type != "")
            .group_by(table.c.failure_type)
            .order_by(sa.desc(sa.func.count()))
        )

        by_sentiment_stmt = (
            _filtered(sa.select(table.c.user_sentiment, sa.func.count().label("total")))
            .where(not_probe)
            .where(self._multi_turn())
            .group_by(table.c.user_sentiment)
        )

        by_source_stmt = (
            _filtered(
                sa.select(
                    table.c.source,
                    sa.func.count().label("total"),
                    succeeded_sum.label("succeeded"),
                )
            )
            .where(not_probe)
            .group_by(table.c.source)
        )

        with self._engine.connect() as conn:
            totals = conn.execute(totals_stmt).one()
            return {
                "total": int(totals.total or 0),
                "succeeded": int(totals.succeeded or 0),
                "technical_failures": int(totals.technical or 0),
                "behavioral_failures": int(totals.behavioral or 0),
                "probes": int(totals.probes or 0),
                "verdict_only": int(totals.verdict_only or 0),
                "correct_refusals": int(totals.correct_refusals or 0),
                "by_theme": [_breakdown_row(r) for r in conn.execute(by_theme_stmt)],
                "by_category": [_breakdown_row(r) for r in conn.execute(by_category_stmt)],
                "by_failure_type": [
                    {"failure_type": r.failure_type, "total": int(r.total)} for r in conn.execute(by_failure_stmt)
                ],
                "by_sentiment": [
                    {"user_sentiment": r.user_sentiment, "total": int(r.total)} for r in conn.execute(by_sentiment_stmt)
                ],
                "by_source": [
                    {
                        "source": r.source,
                        "total": int(r.total),
                        "succeeded": int(r.succeeded or 0),
                    }
                    for r in conn.execute(by_source_stmt)
                ],
            }

    def brain_use(
        self,
        since: datetime | None,
        source: str | None,
        *,
        started_by: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        from src.session_analysis.brain_use import summarise

        table = SessionFacet.__table__
        stmt = sa.select(table.c.brain_definitions, table.c.task_succeeded, table.c.user_sentiment).where(
            _readable(),
            table.c.is_probe.is_(False),
            table.c.correct_refusal.isnot(True),
            sa.func.json_typeof(table.c.brain_definitions) == "array",
            *_audience_terms(started_by, user_id, agent_id),
        )
        if since is not None:
            stmt = stmt.where(table.c.conversation_start >= since)
        if source:
            stmt = stmt.where(table.c.source == source)
        with self._engine.connect() as conn:
            return summarise(
                (row.brain_definitions, row.task_succeeded, row.user_sentiment) for row in conn.execute(stmt)
            )

    def audience(
        self,
        since: datetime | None,
        source: str | None,
        *,
        started_by: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        table = SessionFacet.__table__
        succeeded = sa.func.sum(sa.case((table.c.task_succeeded.is_(True), 1), else_=0)).label("succeeded")
        total = sa.func.count().label("total")

        def _scoped(stmt, terms: list[Any]):
            stmt = stmt.where(_readable(), table.c.is_probe.is_(False), table.c.correct_refusal.isnot(True), *terms)
            if since is not None:
                stmt = stmt.where(table.c.conversation_start >= since)
            if source:
                stmt = stmt.where(table.c.source == source)
            return stmt

        by_started_by = _scoped(
            sa.select(_started_by().label("started_by"), total, succeeded),
            _audience_terms(None, user_id, agent_id),
        ).group_by(sa.literal_column("started_by"))
        users = User.__table__
        by_person = _scoped(
            sa.select(table.c.user_id, users.c.name, users.c.email)
            .select_from(table.join(users, users.c.id == table.c.user_id))
            .distinct(),
            _audience_terms(started_by, None, agent_id),
        ).order_by(users.c.name, users.c.email)
        agents = Agent.__table__
        by_agent = (
            _scoped(
                sa.select(table.c.agent_id, agents.c.name, total, succeeded).select_from(
                    table.join(agents, agents.c.id == table.c.agent_id)
                ),
                _audience_terms(started_by, user_id, None),
            )
            .group_by(table.c.agent_id, agents.c.name)
            .order_by(sa.desc("total"), agents.c.name)
        )
        with self._engine.connect() as conn:
            return {
                "by_started_by": [
                    {"started_by": r.started_by, "total": int(r.total), "succeeded": int(r.succeeded or 0)}
                    for r in conn.execute(by_started_by)
                ],
                "by_person": [{"user_id": r.user_id, "name": r.name or r.email} for r in conn.execute(by_person)],
                "by_agent": [
                    {
                        "agent_id": r.agent_id,
                        "name": r.name,
                        "total": int(r.total),
                        "succeeded": int(r.succeeded or 0),
                    }
                    for r in conn.execute(by_agent)
                ],
            }

    def _history_terms(self, since: datetime | None, until: datetime) -> list[Any]:
        table = SessionFacet.__table__
        terms = [
            table.c.conversation_start.isnot(None),
            table.c.conversation_start < until,
            table.c.is_probe.is_(False),
            table.c.correct_refusal.isnot(True),
            _readable(),
        ]
        if since is not None:
            terms.append(table.c.conversation_start >= since)
        return terms

    def first_conversation_start(self) -> datetime | None:
        table = SessionFacet.__table__
        stmt = sa.select(sa.func.min(table.c.conversation_start)).where(
            table.c.conversation_start.isnot(None),
            table.c.is_probe.is_(False),
            table.c.correct_refusal.isnot(True),
            _readable(),
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def adoption(self, *, since: datetime | None, until: datetime) -> dict[str, int]:
        table = SessionFacet.__table__
        stmt = sa.select(
            sa.func.count().label("conversations"),
            sa.func.count(sa.distinct(table.c.user_id)).label("people"),
            sa.func.count().filter(table.c.task_succeeded.is_(True)).label("succeeded"),
        ).where(*self._history_terms(since, until))
        with self._engine.connect() as conn:
            row = conn.execute(stmt).one()
        return {"conversations": int(row.conversations), "people": int(row.people), "succeeded": int(row.succeeded)}

    def weekly_history(self, *, since: datetime, until: datetime) -> dict[int, dict[str, int]]:
        table = SessionFacet.__table__
        bucket = sa.cast(
            sa.func.floor(sa.extract("epoch", table.c.conversation_start - sa.literal(since)) / 604800),
            sa.Integer,
        ).label("bucket")
        stmt = (
            sa.select(
                bucket,
                sa.func.count().label("conversations"),
                sa.func.count(sa.distinct(table.c.user_id)).label("people"),
                sa.func.count().filter(table.c.task_succeeded.is_(True)).label("succeeded"),
            )
            .where(*self._history_terms(since, until))
            .group_by(bucket)
        )
        with self._engine.connect() as conn:
            return {
                int(r.bucket): {
                    "conversations": int(r.conversations),
                    "people": int(r.people),
                    "succeeded": int(r.succeeded),
                }
                for r in conn.execute(stmt)
            }

    def daily_trend(
        self,
        since: datetime,
        source: str | None,
        *,
        started_by: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """One row per DAY: conversations analysed and how many succeeded.

        The aggregate panels answer "what is the mix"; this answers "is it
        getting better or worse", which is the question an operator actually
        returns to the page for. Bucketed in SQL — pulling rows out to count
        them in Python would scale with the corpus rather than the window.

        Days with no conversations are omitted rather than zero-filled; the
        caller owns presentation and the chart reads better without a
        server-invented zero on a day the instance was simply idle.
        """
        table = SessionFacet.__table__
        day = sa.func.date_trunc("day", table.c.conversation_start).label("day")
        stmt = (
            sa.select(
                day,
                sa.func.count().label("total"),
                sa.func.sum(sa.case((table.c.task_succeeded.is_(True), 1), else_=0)).label("succeeded"),
            )
            .where(table.c.conversation_start.isnot(None))
            .where(table.c.conversation_start >= since)
            .where(table.c.is_probe.is_(False))
            .where(table.c.correct_refusal.isnot(True))
            .where(_readable())
            .where(*_audience_terms(started_by, user_id, agent_id))
        )
        if source:
            stmt = stmt.where(table.c.source == source)
        stmt = stmt.group_by(day).order_by(day)
        with self._engine.connect() as conn:
            return [
                {
                    "day": r.day.date().isoformat() if r.day else None,
                    "total": int(r.total),
                    "succeeded": int(r.succeeded or 0),
                }
                for r in conn.execute(stmt)
            ]

    #: A verdict the model itself was unsure of. 0.6 is the threshold the
    #: audit calls "low confidence" — chosen so it flags the bottom of the
    #: range without flagging ordinary hedging, and surfaced in the API
    #: response so the page states the number it used rather than implying a
    #: universal truth.
    LOW_CONFIDENCE_BELOW = 0.6

    NEGATIVE_SENTIMENTS = ("negative", "frustrated")

    @staticmethod
    def _multi_turn() -> Any:
        return SessionFacet.__table__.c.turn_count >= MULTI_TURN_MIN_TURNS

    @classmethod
    def _flag_conditions(cls) -> dict[str, Any]:
        """Every Stage-1 quality check, defined ONCE.

        `audit` counts these, `_facet_filters` selects by them, and the
        sessions browser's review queue asks the same question from another
        table through `any_flag_sql()` below. Two copies would let the number
        on a card and the rows behind it drift apart, which is the one thing
        a drill-through must never do.

        A classmethod because that third caller has no repository instance —
        and needs none: every threshold here is a class attribute.
        """
        table = SessionFacet.__table__
        placed = sa.select(_PATHS.c.source, _PATHS.c.thread_id).where(_PATHS.c.category_id.isnot(None))
        unplaced = sa.and_(_taxonomy_live(), sa.tuple_(table.c.source, table.c.thread_id).notin_(placed))
        conditions = {
            "low_confidence": sa.and_(
                table.c.task_success_confidence.isnot(None),
                table.c.task_success_confidence < cls.LOW_CONFIDENCE_BELOW,
            ),
            "contradiction": sa.and_(
                table.c.success_signal_source.notin_(("explicit_feedback", "external_outcome")),
                cls._multi_turn(),
                sa.or_(
                    sa.and_(
                        table.c.task_succeeded.is_(True),
                        table.c.user_sentiment.in_(cls.NEGATIVE_SENTIMENTS),
                    ),
                    sa.and_(
                        table.c.task_succeeded.is_(False),
                        table.c.user_sentiment == "positive",
                    ),
                ),
            ),
            "unplaced": unplaced,
            "unlabelled": sa.or_(
                table.c.task_label.is_(None),
                sa.func.trim(table.c.task_label) == "",
                table.c.task_summary.is_(None),
                sa.func.trim(table.c.task_summary) == "",
            ),
        }
        return {name: sa.and_(table.c.is_probe.is_(False), condition) for name, condition in conditions.items()}

    def audit(self, since: datetime | None, source: str | None) -> dict[str, Any]:
        """Stage-1 quality checks over the stored facets.

        Answers "can these numbers be trusted", which is a different question
        from `summary`'s "what are the conversations about". A success rate is
        only worth reading next to the share of verdicts that are the model's
        unaided opinion, and a taxonomy is only worth reading next to the
        share of conversations it could not place.

        Every check is computed from stored columns. None of it re-runs the
        model, and none of it needs clustering — these are the checks that
        apply to facet extraction itself.
        """
        table = SessionFacet.__table__

        def _filtered(stmt):
            stmt = stmt.where(_readable())
            if since is not None:
                stmt = stmt.where(table.c.conversation_start >= since)
            if source:
                stmt = stmt.where(table.c.source == source)
            return stmt

        def _count(condition) -> Any:
            return sa.func.sum(sa.case((condition, 1), else_=0))

        cond = self._flag_conditions()
        # Not a defect on its own, but it is the difference between a measured
        # success rate and a guessed one.
        verdict_only = table.c.success_signal_source == "llm_verdict"
        any_flag = sa.or_(*cond.values())

        stmt = _filtered(
            sa.select(
                sa.func.count().filter(table.c.is_probe.is_(False)).label("total"),
                _count(cond["low_confidence"]).label("low_confidence"),
                _count(cond["contradiction"]).label("contradictions"),
                _count(cond["unplaced"]).label("unplaced"),
                _count(cond["unlabelled"]).label("unlabelled"),
                _count(sa.and_(table.c.is_probe.is_(False), verdict_only)).label("verdict_only"),
                # The union, so the page can say how many ROWS sit behind the
                # cards without summing counts that overlap.
                _count(any_flag).label("flagged"),
            )
        )
        with self._engine.connect() as conn:
            r = conn.execute(stmt).one()
        total = int(r.total or 0)
        return {
            "total": total,
            "low_confidence": int(r.low_confidence or 0),
            "contradictions": int(r.contradictions or 0),
            "unplaced": int(r.unplaced or 0),
            "unlabelled": int(r.unlabelled or 0),
            "verdict_only": int(r.verdict_only or 0),
            "flagged": int(r.flagged or 0),
            "low_confidence_below": self.LOW_CONFIDENCE_BELOW,
        }

    def taxonomy_live(self) -> bool:
        with self._engine.connect() as conn:
            return bool(conn.execute(sa.select(_taxonomy_live())).scalar())

    def tool_usage(self, since: datetime | None, source: str | None, limit: int = 12) -> list[dict[str, Any]]:
        """Most-used tools, summed across conversations.

        `tool_count_by_name` is a JSONB map per row, so this expands it
        server-side rather than shipping every row to the page to be summed
        in JavaScript — the page renders a bar chart, not a dataset.
        """
        table = SessionFacet.__table__
        # `json_each_text`, not `jsonb_each_text`: the column is declared JSON
        # (src/models/session_facets.py), and the jsonb variant does not
        # accept it — Postgres reports "no function matches" rather than
        # coercing.
        pair = sa.func.json_each_text(table.c.tool_count_by_name).table_valued("key", "value").render_derived()
        stmt = sa.select(
            pair.c.key.label("tool"),
            sa.func.sum(sa.cast(pair.c.value, sa.Integer)).label("calls"),
        ).select_from(table.join(pair, sa.true()))
        stmt = stmt.where(_readable())
        if since is not None:
            stmt = stmt.where(table.c.conversation_start >= since)
        if source:
            stmt = stmt.where(table.c.source == source)
        stmt = stmt.group_by(pair.c.key).order_by(sa.desc("calls")).limit(max(1, limit))
        with self._engine.connect() as conn:
            return [{"tool": r.tool, "calls": int(r.calls or 0)} for r in conn.execute(stmt)]

    #: The verdict fields the sessions browser shows beside a session. A
    #: narrow projection on purpose: the listing renders a chip and a
    #: tooltip, and the full facet set is one click away on
    #: `/admin/session-analysis`.
    _OUTCOME_COLUMNS = (
        "task_succeeded",
        "outcome_type",
        "failure_type",
        "task_success_confidence",
        "success_signal_source",
        "task_label",
        # Carried so the sessions search can match the analysis pipeline's own
        # one-line description of a conversation — PII-free by construction,
        # already stored, and free to match compared with reading the file.
        "task_summary",
    )

    def outcomes_for(self, keys: Sequence[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        """Verdicts for specific conversations, keyed ``(source, thread_id)``.

        Batched because the caller has a page of sessions and one query per
        row would make the listing's cost scale with its page size. Absent
        keys are simply missing from the result: a conversation nobody has
        analysed has no verdict, which is not the same as a failed one.
        """
        wanted = [(str(src), str(tid)) for src, tid in keys if src and tid]
        if not wanted:
            return {}
        table = SessionFacet.__table__
        stmt = (
            sa.select(
                table.c.source,
                table.c.thread_id,
                _PATHS.c.category_id,
                _PATHS.c.category_name,
                *(table.c[c] for c in self._OUTCOME_COLUMNS),
            )
            .select_from(_with_paths(table))
            .where(sa.tuple_(table.c.source, table.c.thread_id).in_(wanted))
            .where(_readable())
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return {
            (r["source"], r["thread_id"]): {
                "succeeded": bool(r["task_succeeded"]),
                "outcome_type": r["outcome_type"],
                "failure_type": r["failure_type"],
                "category": r["category_name"],
                "category_id": r["category_id"],
                "confidence": r["task_success_confidence"],
                "decided_by": r["success_signal_source"],
                "label": r["task_label"],
                "summary": r["task_summary"],
                "source": r["source"],
            }
            for r in rows
        }

    def _facet_filters(
        self,
        *,
        source: str | None,
        category: str | None,
        succeeded: bool | None,
        sentiment: str | None,
        failure_type: str | None,
        since: datetime | None,
        flag: str | None,
        thread_id: str | None = None,
        agent_id: str | None = None,
        q: str | None = None,
        theme: str | None = None,
        topic: str | None = None,
        started_by: str | None = None,
        user_id: str | None = None,
        signal: str | None = None,
        memory_reached: bool = False,
        correct_refusal: bool | None = None,
        include_held: bool = False,
    ) -> list[Any]:
        """The WHERE terms shared by `list_facets` and `count_facets`.

        One definition, because a page whose row count disagrees with its
        rows is worse than one with no count at all.
        """
        table = SessionFacet.__table__
        terms: list[Any] = [
            sa.and_(sa.text(not_private_only_sql(SessionFacet.__tablename__)), visible(table))
            if include_held
            else _readable()
        ]
        if thread_id:
            terms.append(table.c.thread_id == thread_id)
        terms.extend(_audience_terms(started_by, user_id, agent_id))
        if source:
            terms.append(table.c.source == source)
        if category:
            sql, params = category_filter_sql(category, facet=table.name, param="category")
            terms.append(sa.text(sql).bindparams(**params))
        if theme:
            terms.append(_path_filter(table, "theme_id", theme))
        if topic:
            terms.append(_path_filter(table, "topic_id", topic))
        for term in text_search_terms(q):
            pattern = f"%{_escape_like(term)}%"
            terms.append(
                sa.or_(
                    table.c.task_label.ilike(pattern, escape="\\"),
                    table.c.task_summary.ilike(pattern, escape="\\"),
                )
            )
        if succeeded is not None:
            terms.append(table.c.task_succeeded.is_(succeeded))
        if sentiment:
            terms.append(table.c.user_sentiment == sentiment)
            terms.append(self._multi_turn())
        if failure_type:
            terms.append(table.c.failure_type == failure_type)
        if signal:
            terms.append(
                sa.text(
                    f"EXISTS (SELECT 1 FROM memory_signals ms WHERE {visible_sql('ms')} "
                    f"AND ms.source = {table.name}.source "
                    f"AND ms.thread_id = {table.name}.thread_id AND {current_signal_sql()} "
                    "AND ms.signal_kind = :signal_kind)"
                ).bindparams(signal_kind=signal, **with_run())
            )
        if correct_refusal is not None:
            terms.append(table.c.correct_refusal.is_(True) if correct_refusal else table.c.correct_refusal.isnot(True))
        if memory_reached:
            terms.append(
                sa.text(
                    f"EXISTS (SELECT 1 FROM memory_item_usage u WHERE {visible_sql('u')} "
                    f"AND u.source = {table.name}.source AND u.thread_id = {table.name}.thread_id)"
                ).bindparams(**with_run())
            )
        if since is not None:
            terms.append(table.c.conversation_start >= since)
        if flag:
            cond = self._flag_conditions()
            # `any` is the union the audit's own `flagged` count reports; a
            # named check is the rows behind ONE card. Both come from the same
            # definitions the audit counts, so a card's number and the table
            # it opens cannot disagree.
            terms.append(sa.or_(*cond.values()) if flag == "any" else cond[flag])
        return terms

    def list_facets(
        self,
        *,
        source: str | None,
        category: str | None,
        succeeded: bool | None,
        limit: int,
        offset: int,
        sentiment: str | None = None,
        failure_type: str | None = None,
        since: datetime | None = None,
        flag: str | None = None,
        thread_id: str | None = None,
        agent_id: str | None = None,
        q: str | None = None,
        theme: str | None = None,
        topic: str | None = None,
        started_by: str | None = None,
        user_id: str | None = None,
        with_started_by: bool = False,
        signal: str | None = None,
        memory_reached: bool = False,
        correct_refusal: bool | None = None,
        include_held: bool = False,
        own_only: bool = False,
    ) -> list[dict[str, Any]]:
        """One page of rows, newest conversation first.

        Each row carries a `flags` list naming the Stage-1 checks it trips,
        evaluated by the SAME conditions `audit` counts with. The page used to
        re-derive these in JavaScript, which is a second definition of every
        check: a row selected by `unlabelled` showed no reason at all, because
        the client only knew about two of the four. The server is the only
        thing that can answer "why is this row here" without drifting.
        """
        table = SessionFacet.__table__
        cond = self._flag_conditions()
        stmt = sa.select(
            table,
            *(_PATHS.c[column] for column in PATH_COLUMNS),
            *(c.label(f"__flag_{name}") for name, c in cond.items()),
            *([_started_by().label("started_by")] if with_started_by else []),
        ).select_from(_with_paths(table))
        for term in self._facet_filters(
            source=source,
            category=category,
            succeeded=succeeded,
            sentiment=sentiment,
            failure_type=failure_type,
            since=since,
            flag=flag,
            thread_id=thread_id,
            agent_id=agent_id,
            q=q,
            theme=theme,
            topic=topic,
            started_by=started_by,
            user_id=user_id,
            signal=signal,
            memory_reached=memory_reached,
            correct_refusal=correct_refusal,
            include_held=include_held,
        ):
            stmt = stmt.where(term)
        if own_only:
            stmt = stmt.where(_own())
        stmt = (
            stmt.order_by(sa.desc(table.c.conversation_start))
            .limit(max(1, min(limit, MAX_PAGE)))
            .offset(max(0, offset))
        )
        with self._engine.connect() as conn:
            rows = []
            for r in conn.execute(stmt):
                row = dict(r._mapping)
                rows.append(
                    {
                        **{k: v for k, v in row.items() if not k.startswith("__flag_")},
                        "flags": [name for name in cond if row.get(f"__flag_{name}")],
                    }
                )
            return rows

    def count_facets(
        self,
        *,
        source: str | None,
        category: str | None,
        succeeded: bool | None,
        sentiment: str | None = None,
        failure_type: str | None = None,
        since: datetime | None = None,
        flag: str | None = None,
        thread_id: str | None = None,
        agent_id: str | None = None,
        q: str | None = None,
        theme: str | None = None,
        topic: str | None = None,
        started_by: str | None = None,
        user_id: str | None = None,
        signal: str | None = None,
        memory_reached: bool = False,
        correct_refusal: bool | None = None,
    ) -> int:
        """How many rows the same filters match, for paging."""
        stmt = sa.select(sa.func.count()).select_from(SessionFacet.__table__)
        for term in self._facet_filters(
            source=source,
            category=category,
            succeeded=succeeded,
            sentiment=sentiment,
            failure_type=failure_type,
            since=since,
            flag=flag,
            thread_id=thread_id,
            agent_id=agent_id,
            q=q,
            theme=theme,
            topic=topic,
            started_by=started_by,
            user_id=user_id,
            signal=signal,
            memory_reached=memory_reached,
            correct_refusal=correct_refusal,
        ):
            stmt = stmt.where(term)
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def iter_text_facets(self):
        """``(source, thread_id, task_label, task_summary)`` for every analysed row.

        Only the fields that compose the embedded text (see
        ``src/session_analysis/facet_text.py::compose_facet_text``), so the
        clustering path never pulls the wide row it does not need.
        """
        stmt = (
            sa.select(
                SessionFacet.source,
                SessionFacet.thread_id,
                SessionFacet.task_label,
                SessionFacet.task_summary,
                SessionFacet.is_probe,
            )
            .where(_readable(), _own())
            .order_by(SessionFacet.source, SessionFacet.thread_id)
        )
        with self._engine.connect() as conn:
            for r in conn.execute(stmt):
                yield {"source": r[0], "thread_id": r[1], "task_label": r[2], "task_summary": r[3], "is_probe": r[4]}

    def pending_correct_refusal_checks(
        self, limit: int, *, extracted_since: datetime | None = None
    ) -> list[dict[str, Any]]:
        table = SessionFacet.__table__
        since = [] if extracted_since is None else [table.c.extracted_at >= extracted_since]
        stmt = (
            sa.select(
                table.c.source,
                table.c.thread_id,
                table.c.extracted_at,
                table.c.task_summary,
                table.c.failure_detail,
            )
            .where(
                table.c.task_succeeded.is_(False),
                table.c.is_technical_failure.is_(False),
                table.c.is_probe.is_(False),
                table.c.success_signal_source == "llm_verdict",
                table.c.correct_refusal.is_(None),
                _readable(),
                _own(),
                *since,
            )
            .order_by(sa.desc(table.c.conversation_start), table.c.thread_id)
            .limit(max(1, limit))
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def mark_correct_refusal(self, source: str, thread_id: str, value: bool, *, extracted_at: datetime) -> bool:
        table = SessionFacet.__table__
        stmt = (
            table.update()
            .where(
                table.c.source == source,
                table.c.thread_id == thread_id,
                table.c.extracted_at == extracted_at,
                table.c.correct_refusal.is_(None),
                table.c.task_succeeded.is_(False),
                table.c.success_signal_source == "llm_verdict",
                _not_private(),
            )
            .values(correct_refusal=value)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount > 0

    def failing_conversations(
        self, failure_types: Sequence[str], since: datetime, signature_codes: Sequence[str] = ()
    ) -> list[dict[str, Any]]:
        ended = sa.func.coalesce(SessionFacet.conversation_end, SessionFacet.conversation_start).label("ended_at")
        counted = SessionFacet.failure_type.in_(list(failure_types))
        if signature_codes:
            signed = sa.cast(SessionFacet.failure_signatures, postgresql.JSONB).op("?|")(
                postgresql.array(list(signature_codes))
            )
            counted = sa.or_(counted, signed)
        stmt = (
            sa.select(
                SessionFacet.source,
                SessionFacet.thread_id,
                SessionFacet.user_id,
                ended,
                SessionFacet.failure_type,
                _PATHS.c.topic_id,
                SessionFacet.tools_used,
                SessionFacet.tool_error_count,
                SessionFacet.tool_error_count_by_name,
                SessionFacet.failure_signatures,
                _started_by().label("started_by"),
                _routed().label("routed"),
            )
            .select_from(_with_paths(SessionFacet.__table__))
            .where(counted)
            .where(_readable(), _own())
            .where(SessionFacet.task_succeeded.is_(False))
            .where(SessionFacet.correct_refusal.isnot(True))
            .where(ended >= since)
            .order_by(ended, SessionFacet.source, SessionFacet.thread_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def data_gap_candidates(self, since: datetime) -> list[dict[str, Any]]:
        facet = SessionFacet.__tablename__
        ended = sa.func.coalesce(SessionFacet.conversation_end, SessionFacet.conversation_start).label("ended_at")
        private = sa.literal_column(f"NOT ({not_private_sql(facet)})")
        client = sa.literal_column(
            f"(SELECT cs.client FROM client_sessions cs WHERE {facet}.source = 'analyst' "
            f"AND cs.client_session_id = {facet}.thread_id ORDER BY cs.first_received_at, cs.id LIMIT 1)"
        )
        stmt = (
            sa.select(
                SessionFacet.source,
                SessionFacet.thread_id,
                SessionFacet.user_id,
                ended,
                private.label("private"),
                _started_by().label("started_by"),
                client.label("client"),
                sa.case((private, None), else_=SessionFacet.task_label).label("task_label"),
                sa.case((private, None), else_=SessionFacet.task_summary).label("task_summary"),
                SessionFacet.tools_used,
                SessionFacet.tool_error_count_by_name,
                SessionFacet.failure_signatures,
                sa.exists(sa.select(User.id).where(User.id == SessionFacet.user_id)).label("known_user"),
            )
            .where(visible(SessionFacet.__table__), _own())
            .where(SessionFacet.failure_type == "capability_gap")
            .where(SessionFacet.task_succeeded.is_(False))
            .where(SessionFacet.correct_refusal.isnot(True))
            .where(ended >= since)
            .order_by(ended, SessionFacet.source, SessionFacet.thread_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def rows_without_failure_signatures(
        self, source: str, after: tuple[datetime, str] | None, limit: int
    ) -> list[dict[str, Any]]:
        stmt = (
            sa.select(SessionFacet.thread_id, SessionFacet.extracted_at, SessionFacet.conversation_end)
            .where(SessionFacet.source == source)
            .where(SessionFacet.failure_signatures.is_(None))
            .where(_readable())
            .order_by(SessionFacet.extracted_at, SessionFacet.thread_id)
            .limit(limit)
        )
        if after is not None:
            stmt = stmt.where(sa.tuple_(SessionFacet.extracted_at, SessionFacet.thread_id) > sa.tuple_(*after))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def set_failure_signatures(
        self, source: str, thread_id: str, signatures: dict[str, list[str]], *, conversation_end: datetime | None
    ) -> bool:
        same_end = (
            SessionFacet.conversation_end.is_(None)
            if conversation_end is None
            else SessionFacet.conversation_end == conversation_end
        )
        stmt = (
            sa.update(SessionFacet)
            .where(SessionFacet.source == source)
            .where(SessionFacet.thread_id == thread_id)
            .where(SessionFacet.failure_signatures.is_(None))
            .where(same_end)
            .values(failure_signatures=signatures)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount > 0

    def failure_signature_coverage(self) -> dict[str, dict[str, int]]:
        checked = sa.func.count(SessionFacet.failure_signatures)
        stmt = (
            sa.select(SessionFacet.source, sa.func.count().label("rows"), checked.label("checked"))
            .where(_readable())
            .group_by(SessionFacet.source)
        )
        with self._engine.connect() as conn:
            return {
                r.source: {"rows": int(r.rows), "checked": int(r.checked), "pending": int(r.rows) - int(r.checked)}
                for r in conn.execute(stmt)
            }

    def get(self, source: str, thread_id: str) -> dict[str, Any] | None:
        """One conversation's full facet row, or ``None``.

        Used by the fit job to look up a topic medoid's ``task_label`` for
        its provisional name — a single-row read, not a page.
        """
        stmt = (
            sa.select(SessionFacet)
            .where((SessionFacet.source == source) & (SessionFacet.thread_id == thread_id))
            .where(_readable())
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def transcript_files_recorded(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM usage_session_summary "
                        "WHERE session_file NOT LIKE 'telemetry/%' AND session_file <> '__rollup__') "
                        "OR EXISTS (SELECT 1 FROM session_processor_state "
                        "WHERE session_file NOT LIKE 'telemetry/%' AND session_file <> '__rollup__')"
                    )
                ).scalar()
            )

    def orphaned_analyst_threads(self, *, before: datetime, limit: int, after: str = "") -> list[str]:
        params = {"before": before, "limit": limit, "after": after, "clients": list(STORED_CLIENTS)}
        with self._engine.connect() as conn:
            return list(conn.execute(_orphaned_analyst_threads(), with_run(params)).scalars())

    def delete_threads(self, keys: Sequence[tuple[str, str]]) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        facets = SessionFacet.__table__
        assignments = SessionTopicAssignment.__table__
        topics = SessionTopic.__table__
        deleted = 0
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _DELETE_CHUNK):
                chunk = wanted[start : start + _DELETE_CHUNK]
                conn.execute(
                    sa.delete(assignments).where(sa.tuple_(assignments.c.source, assignments.c.thread_id).in_(chunk))
                )
                conn.execute(
                    sa.update(topics)
                    .where(sa.tuple_(topics.c.medoid_source, topics.c.medoid_thread_id).in_(chunk))
                    .values(medoid_source=None, medoid_thread_id=None, provisional_name=None)
                )
                result = conn.execute(
                    sa.delete(facets).where(sa.tuple_(facets.c.source, facets.c.thread_id).in_(chunk))
                )
                deleted += result.rowcount or 0
        return deleted


def any_flag_sql() -> str:
    """ "This conversation deserves a second look", as PostgreSQL text.

    The sessions browser's review queue lives in another repository over
    another table (`usage_session_summary`), and that query is built as SQL
    strings rather than SQLAlchemy Core — so the only way for it to ask this
    question WITHOUT restating the thresholds is to compile the conditions
    that already exist here. Restating them is what the `_flag_conditions`
    docstring forbids: the queue and the audit page would then disagree about
    which conversations are flagged, and nothing would say which was right.

    Literal binds are safe and necessary: every value inlined is a numeric
    threshold or a vocabulary constant from this module — no caller input
    reaches it — and a parameterized fragment cannot be embedded in another
    repository's hand-built statement without colliding with its parameter
    names.
    """
    condition = sa.or_(*SessionFacetsPgRepository._flag_conditions().values())
    return str(
        condition.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
