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

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_facets import SessionFacet

#: Hard ceiling on a single list_facets page, whatever the caller asks for.
MAX_PAGE = 500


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
        corpus — the queue dedupes a pending key, not a running one — and each
        reads and extracts independently, so completion order is not read
        order. Job A reads a thread ending 10:00, a turn lands, job B reads and
        stores the 10:05 version, then A finishes last. An unguarded upsert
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

        Within one generation the version comparison is ``>=``, never ``>``: a
        re-extraction at the same version is an equivalent result, and a
        prompt-version BUMP must rewrite at the same ``conversation_end`` —
        that rewrite is the entire point of the bump.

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
        insert = pg_insert(table).values(**row)
        update_cols = {c.name: insert.excluded[c.name] for c in table.columns if c.name not in ("source", "thread_id")}
        stmt = insert.on_conflict_do_update(
            index_elements=["source", "thread_id"],
            set_=update_cols,
            where=sa.or_(
                table.c.conversation_end.is_(None),
                sa.and_(
                    insert.excluded.conversation_end.isnot(None),
                    sa.or_(
                        insert.excluded.conversation_end > table.c.conversation_end,
                        # Same state: the newer EXTRACTION GENERATION wins.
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
        returning False, which the caller counts rather than raising on. The
        conversation is not lost: its feedback is unchanged, so the next
        sweep past that watermark position, or the re-extraction itself
        (which reads ``feedback_json`` and reconciles Rule 1 inline), reaches
        the same verdict.

        ``IS NOT DISTINCT FROM``, not ``=``: ``conversation_end`` is
        genuinely NULL for a session whose messages carry no timestamp, and
        ``= NULL`` is never true — such a row could never be swept at all.
        """
        table = SessionFacet.__table__
        stmt = (
            sa.update(table)
            .where(
                sa.and_(
                    table.c.source == source,
                    table.c.thread_id == thread_id,
                    table.c.conversation_end.is_not_distinct_from(expected_conversation_end),
                    table.c.prompt_version.is_not_distinct_from(expected_prompt_version),
                )
            )
            .values(
                extracted_at=extracted_at,
                task_succeeded=task_succeeded,
                failure_type=failure_type,
                failure_detail=failure_detail,
                failure_category=failure_category,
                is_technical_failure=is_technical_failure,
                success_signal_source=success_signal_source,
            )
            .returning(table.c.thread_id)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).first() is not None

    # -- reads ----------------------------------------------------------

    def rows_for_threads(self, source: str, thread_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Stored rows for an explicit list of thread ids, keyed by thread id.

        The late-feedback sweep's read. It needs the WHOLE row (the stored
        verdict, its provenance, and the freshness pair to compare-and-set
        on), for a handful of ids the feedback table named — so neither
        :meth:`get_cache_keys` (keys only, whole corpus) nor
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
        stmt = sa.select(table).where(sa.and_(table.c.source == source, table.c.thread_id.in_(list(thread_ids))))
        with self._engine.connect() as conn:
            return {r.thread_id: dict(r._mapping) for r in conn.execute(stmt)}

    def get_cache_keys(self, source: str) -> dict[str, tuple[datetime | None, int | None]]:
        """``{thread_id: (conversation_end, prompt_version)}`` for one corpus.

        Read once per driver tick rather than once per conversation — a
        per-conversation existence check is one round trip per candidate and
        was the obvious source of a slow tick.

        ``prompt_version`` is part of the key, not decoration. Bumping the
        processor's ``version`` makes the session-pipeline framework re-offer
        every file, and the same bump raises ``PROMPT_VERSION`` — but if the
        cache compared only ``conversation_end``, every re-offered session
        would match its stored row and be skipped, so a deliberate prompt
        change would silently rewrite nothing. Comparing the version too is
        what makes a bump actually reprocess the backlog.
        """
        table = SessionFacet.__table__
        stmt = sa.select(table.c.thread_id, table.c.conversation_end, table.c.prompt_version).where(
            table.c.source == source
        )
        with self._engine.connect() as conn:
            return {r.thread_id: (r.conversation_end, r.prompt_version) for r in conn.execute(stmt)}

    def get_cache_key(self, source: str, thread_id: str) -> tuple[datetime | None, int | None] | None:
        """The cache key for ONE conversation, or ``None`` if it has none.

        The analyst driver is handed one session at a time by the runner, so
        it must not call :meth:`get_cache_keys` — that selects every stored
        key for the corpus, and doing it per candidate makes a tick read the
        whole corpus once per session (20k rows x a 500-session cap is 10M
        rows transferred to answer 500 one-row questions). The chat driver
        walks a page itself and correctly loads the map once; this is the
        per-session equivalent, served by the (source, conversation_end)
        index.
        """
        table = SessionFacet.__table__
        stmt = sa.select(table.c.conversation_end, table.c.prompt_version).where(
            sa.and_(table.c.source == source, table.c.thread_id == thread_id)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).first()
        return (row.conversation_end, row.prompt_version) if row else None

    def count_rows(self, source: str | None) -> int:
        table = SessionFacet.__table__
        stmt = sa.select(sa.func.count()).select_from(table)
        if source:
            stmt = stmt.where(table.c.source == source)
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())

    def summary(self, since: datetime | None, source: str | None) -> dict[str, Any]:
        """Aggregates for the admin page, computed in SQL."""
        table = SessionFacet.__table__

        def _filtered(stmt):
            if since is not None:
                stmt = stmt.where(table.c.conversation_start >= since)
            if source:
                stmt = stmt.where(table.c.source == source)
            return stmt

        succeeded_sum = sa.func.sum(sa.case((table.c.task_succeeded.is_(True), 1), else_=0))

        # Count the technical/behavioral split from the STORED column, not
        # from a second copy of the failure-type vocabulary. Reconciliation
        # already decided this per row (`is_technical_failure`); anything
        # that re-derives it — including the admin page's JavaScript — is a
        # duplicate definition that silently diverges the first time the
        # vocabulary changes.
        technical_sum = sa.func.sum(sa.case((table.c.is_technical_failure.is_(True), 1), else_=0))
        behavioral_sum = sa.func.sum(
            sa.case(
                (
                    sa.and_(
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
                sa.func.count().label("total"),
                succeeded_sum.label("succeeded"),
                technical_sum.label("technical"),
                behavioral_sum.label("behavioral"),
            )
        )

        by_category_stmt = (
            _filtered(
                sa.select(
                    table.c.task_category,
                    sa.func.count().label("total"),
                    succeeded_sum.label("succeeded"),
                )
            )
            .group_by(table.c.task_category)
            .order_by(sa.desc(sa.func.count()))
        )

        by_failure_stmt = (
            _filtered(sa.select(table.c.failure_type, sa.func.count().label("total")))
            .where(table.c.task_succeeded.is_(False))
            .where(table.c.failure_type.isnot(None))
            .where(table.c.failure_type != "")
            .group_by(table.c.failure_type)
            .order_by(sa.desc(sa.func.count()))
        )

        by_sentiment_stmt = _filtered(sa.select(table.c.user_sentiment, sa.func.count().label("total"))).group_by(
            table.c.user_sentiment
        )

        by_source_stmt = _filtered(
            sa.select(
                table.c.source,
                sa.func.count().label("total"),
                succeeded_sum.label("succeeded"),
            )
        ).group_by(table.c.source)

        with self._engine.connect() as conn:
            totals = conn.execute(totals_stmt).one()
            return {
                "total": int(totals.total or 0),
                "succeeded": int(totals.succeeded or 0),
                "technical_failures": int(totals.technical or 0),
                "behavioral_failures": int(totals.behavioral or 0),
                "by_category": [
                    {
                        "task_category": r.task_category,
                        "total": int(r.total),
                        "succeeded": int(r.succeeded or 0),
                    }
                    for r in conn.execute(by_category_stmt)
                ],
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

    def daily_trend(self, since: datetime, source: str | None) -> list[dict[str, Any]]:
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

    def list_facets(
        self,
        *,
        source: str | None,
        category: str | None,
        succeeded: bool | None,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        """One page of rows, newest conversation first."""
        table = SessionFacet.__table__
        stmt = sa.select(table)
        if source:
            stmt = stmt.where(table.c.source == source)
        if category:
            stmt = stmt.where(table.c.task_category == category)
        if succeeded is not None:
            stmt = stmt.where(table.c.task_succeeded.is_(succeeded))
        stmt = (
            stmt.order_by(sa.desc(table.c.conversation_start))
            .limit(max(1, min(limit, MAX_PAGE)))
            .offset(max(0, offset))
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]
