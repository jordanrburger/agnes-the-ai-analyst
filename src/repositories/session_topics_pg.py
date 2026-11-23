"""Run / topic / assignment tier for session-analysis clustering.

PG-ONLY under the A3 ratchet.

``complete_run`` is ONE transaction that writes the topics, writes the
assignments, flips this run to ``active`` and supersedes the previous one. A
fit that dies before it therefore leaves a ``failed`` run beside an untouched
``active`` one, rather than a corpus half-old and half-new with nothing
recording which half is which.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db_transient import is_transient_db_error
from src.models.session_facets import SessionFacet
from src.models.session_topics import SessionTopic, SessionTopicAssignment, SessionTopicRun
from src.repositories.session_taxonomy_pg import apply_fit_match, not_private_sql
from src.session_analysis.taxonomy import ClusterLink, MatchPolicy

# Same 384-dim bge-small space as SessionFacetEmbedding.embedding (see
# session_facet_embeddings_pg.py's own ``_EMBED_DIM``, itself mirroring
# corpus_chunks_pg.py) — duplicated per-module rather than cross-imported, by
# the same convention. ``SessionTopic.centroid``'s docstring claims it is
# "length-validated on the same rule" as the embedding column; this constant
# and the check in ``complete_run`` are what make that claim true.
_EMBED_DIM = 384

# Bounded retry for the SERIALIZABLE conflict ``complete_run`` deliberately
# invites (see its docstring). Short and local like the equivalent retry in
# ``sharepoint_crawl_items_pg.py``'s ``apply_delta`` — a conflict here
# resolves the instant the other fit's transaction commits or rolls back,
# which has already happened by the time this call gets to retry.
_COMPLETE_RUN_RETRY_ATTEMPTS = 5
_COMPLETE_RUN_RETRY_BASE_S = 0.02
_COMPLETE_RUN_RETRY_MAX_S = 0.2


def _complete_run_retry_sleep(seconds: float) -> None:
    """The retry loop's only wall-clock wait, behind one seam — a test can
    monkeypatch this to assert the retry COUNT without spending the time."""
    time.sleep(seconds)


def _link_columns(link: ClusterLink | None) -> dict[str, Any]:
    if link is None:
        return {"node_id": None, "match_kind": None, "match_cosine": None}
    return {"node_id": link.node_id, "match_kind": link.match_kind, "match_cosine": link.match_cosine}


class SessionTopicsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def active_run(self) -> dict[str, Any] | None:
        stmt = (
            select(SessionTopicRun)
            .where(SessionTopicRun.status == "active")
            .order_by(SessionTopicRun.completed_at.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def last_cold_completed_at(self) -> datetime | None:
        stmt = sa.select(sa.func.max(SessionTopicRun.completed_at)).where(
            SessionTopicRun.status.in_(("active", "superseded")),
            SessionTopicRun.fit_mode == "cold",
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def start_run(
        self,
        run_id: str,
        *,
        created_at: datetime,
        random_seed: int,
        n_init: int,
        embedding_model: str,
        embedding_version: int,
        fit_mode: str = "cold",
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(SessionTopicRun.__table__).values(
                    id=run_id,
                    created_at=created_at,
                    status="running",
                    algorithm="kmeans",
                    fit_mode=fit_mode,
                    random_seed=random_seed,
                    n_init=n_init,
                    embedding_model=embedding_model,
                    embedding_version=embedding_version,
                )
            )

    def complete_run(
        self,
        run_id: str,
        *,
        topics: list[dict[str, Any]],
        assignments: list[dict[str, Any]],
        k: int,
        n_conversations: int,
        mean_distance: float,
        completed_at: datetime,
        match_policy: MatchPolicy | None = None,
        seed_run_id: str | None = None,
    ) -> None:
        """See the class docstring for the one-transaction contract.

        Validates every topic's ``centroid`` length BEFORE opening the
        transaction — the same up-front, pre-round-trip shape as
        ``SessionFacetEmbeddingsPgRepository.upsert_many`` and
        ``corpus_chunks_pg.py``'s ``add_many`` — so a wrong-dimension
        centroid never reaches a partially-written run.

        Two fits can legitimately be in flight at once (the job queue is
        at-least-once, and a stale-lease retry runs alongside the original —
        see ``app/worker/kinds_session_topics.py``'s ``FIT_IDEMPOTENCY_KEY``
        comment). Under READ COMMITTED, "supersede whatever is 'active', then
        activate me" is two separate statements, each reading a snapshot taken
        at ITS OWN start: fit A's supersede can run, and fit A's activate can
        commit, entirely invisibly to fit B's supersede, which took its
        snapshot before A committed anything. Both fits then see "nothing to
        supersede" and both commit themselves 'active' — a classic write-skew
        anomaly, not a plain lost update, so a row-level lock alone cannot
        catch it (there is no shared row to lock when neither run was active
        yet). The transaction below runs at ``SERIALIZABLE`` instead of the
        engine default (``READ COMMITTED``), which makes Postgres detect
        exactly this pattern and abort one of the two transactions with a
        serialization failure (``40001``) at commit time; :meth:`
        _complete_run_once`'s caller retries that transaction from scratch
        (:data:`_COMPLETE_RUN_RETRY_ATTEMPTS`, the same bounded-retry-on-
        transient-error shape as ``SharepointCrawlItemsPgRepository.
        apply_delta``), and the retry's fresh snapshot sees the other fit's
        already-committed run. Within the (re-)decided section, a fit whose
        OWN run started before the run that is currently active does not get
        to supersede it: that would replace newer clustering vectors with a
        stale fit's, so the stale fit is recorded as superseded instead of
        activated.
        """
        for t in topics:
            centroid = t.get("centroid")
            if centroid is not None and len(centroid) != _EMBED_DIM:
                raise ValueError(f"centroid must be {_EMBED_DIM}-dim, got {len(centroid)}")
        attempt = 0
        while True:
            attempt += 1
            try:
                self._complete_run_once(
                    run_id,
                    topics=topics,
                    assignments=assignments,
                    k=k,
                    n_conversations=n_conversations,
                    mean_distance=mean_distance,
                    completed_at=completed_at,
                    match_policy=match_policy or MatchPolicy(),
                    seed_run_id=seed_run_id,
                )
                return
            except Exception as exc:
                if attempt >= _COMPLETE_RUN_RETRY_ATTEMPTS or not is_transient_db_error(exc):
                    raise
                wait = min(_COMPLETE_RUN_RETRY_BASE_S * (2 ** (attempt - 1)), _COMPLETE_RUN_RETRY_MAX_S)
                _complete_run_retry_sleep(wait)

    def _complete_run_once(
        self,
        run_id: str,
        *,
        topics: list[dict[str, Any]],
        assignments: list[dict[str, Any]],
        k: int,
        n_conversations: int,
        mean_distance: float,
        completed_at: datetime,
        match_policy: MatchPolicy,
        seed_run_id: str | None,
    ) -> None:
        """One SERIALIZABLE attempt at :meth:`complete_run` — split out so
        the retry loop there can re-run exactly this (idempotent: a failed
        attempt's writes never commit, so retrying from scratch is safe)."""
        with self._engine.connect().execution_options(isolation_level="SERIALIZABLE") as conn, conn.begin():
            this_run = conn.execute(
                select(
                    SessionTopicRun.created_at,
                    SessionTopicRun.fit_mode,
                    SessionTopicRun.embedding_model,
                    SessionTopicRun.embedding_version,
                ).where(SessionTopicRun.id == run_id)
            ).one()
            this_created_at = this_run.created_at
            # MAX, not an arbitrary row: if more than one run is ever active
            # at once, comparing against a single, unordered "first" active
            # row could pick an OLDER one and let this fit's unconditional
            # supersede below clobber a genuinely newer active run.
            current_active_created_at = conn.execute(
                select(func.max(SessionTopicRun.created_at)).where(SessionTopicRun.status == "active")
            ).scalar_one()
            if current_active_created_at is not None and current_active_created_at > this_created_at:
                # A run that started later is already active; this fit
                # was working from older vectors, so leave it alone.
                self._insert_members(conn, run_id, topics, assignments)
                conn.execute(
                    update(SessionTopicRun.__table__)
                    .where(SessionTopicRun.id == run_id)
                    .values(
                        status="superseded",
                        k=k,
                        n_conversations=n_conversations,
                        mean_distance=mean_distance,
                        completed_at=completed_at,
                    )
                )
                return
            match = apply_fit_match(
                conn,
                run_id=run_id,
                fit_mode=this_run.fit_mode,
                seed_run_id=seed_run_id,
                embedding=(this_run.embedding_model, this_run.embedding_version),
                topics=topics,
                policy=match_policy,
                now=completed_at,
            )
            linked = [{**t, **_link_columns(match.links.get(t["topic_id"]))} for t in topics]
            self._insert_members(conn, run_id, linked, assignments)
            # Supersede first, activate second: two active runs must
            # never coexist, not even inside this transaction's own
            # ordering.
            conn.execute(
                update(SessionTopicRun.__table__).where(SessionTopicRun.status == "active").values(status="superseded")
            )
            conn.execute(
                update(SessionTopicRun.__table__)
                .where(SessionTopicRun.id == run_id)
                .values(
                    status="active",
                    k=k,
                    n_conversations=n_conversations,
                    mean_distance=mean_distance,
                    completed_at=completed_at,
                )
            )

    @staticmethod
    def _insert_members(
        conn: Any, run_id: str, topics: list[dict[str, Any]], assignments: list[dict[str, Any]]
    ) -> None:
        if topics:
            conn.execute(
                pg_insert(SessionTopic.__table__),
                [{"run_id": run_id, **t} for t in topics],
            )
        if assignments:
            conn.execute(
                pg_insert(SessionTopicAssignment.__table__),
                [{"run_id": run_id, **a} for a in assignments],
            )

    def fail_run(self, run_id: str, *, error: str, completed_at: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(SessionTopicRun.__table__)
                .where(SessionTopicRun.id == run_id)
                .values(status="failed", error=error[:2000], completed_at=completed_at)
            )

    def rows_needing_assignment(self, run_id: str, embedding_version: int) -> list[dict[str, Any]]:
        """Embeddings with no assignment for this run, or one older than them.

        ``assigned_at < embedded_at`` is the whole point: a re-extracted
        conversation already HAS an assignment — a stale one, pointing at the
        topic its previous facet text landed in — so selecting only unassigned
        rows would leave it stale forever.
        """
        from src.models.session_topics import SessionFacetEmbedding

        e = SessionFacetEmbedding
        a = SessionTopicAssignment
        stmt = (
            select(e.source, e.thread_id, e.embedding)
            .select_from(
                e.__table__.outerjoin(
                    a.__table__,
                    (a.run_id == run_id) & (a.source == e.source) & (a.thread_id == e.thread_id),
                )
            )
            .where(e.embedding_version == embedding_version)
            .where(a.run_id.is_(None) | (a.assigned_at < e.embedded_at))
            .order_by(e.source, e.thread_id)
        )
        with self._engine.connect() as conn:
            return [{"source": r[0], "thread_id": r[1], "embedding": list(r[2])} for r in conn.execute(stmt)]

    def assign_many(self, run_id: str, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        table = SessionTopicAssignment.__table__
        stmt = pg_insert(table).values([{"run_id": run_id, **r} for r in rows])
        update_cols = {
            c.name: stmt.excluded[c.name] for c in table.columns if c.name not in ("run_id", "source", "thread_id")
        }
        stmt = stmt.on_conflict_do_update(index_elements=["run_id", "source", "thread_id"], set_=update_cols)
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(rows)

    def delete_orphaned_assignments(self, run_id: str) -> int:
        """Drop this run's assignments for conversations with no embedding left.

        The second half of a retraction: ``_embed_pending`` deletes the
        embedding of a conversation whose facet text composed to nothing,
        and this deletes the topic membership that would otherwise outlive
        it. Topic sizes are counted LIVE from assignment rows, so a
        conversation left assigned keeps inflating its topic until some
        unrelated age or drift trigger forces a refit.

        Two properties, both of them Devin-review findings on PR #2746 that
        an earlier key-list version of this method got wrong:

        RUN-SCOPED. A completed run is a clustering snapshot — its topics,
        counts and medoids describe the corpus AT FIT TIME, and that is what
        makes a past run reproducible. Deleting across every run would
        rewrite superseded history to match today's corpus, and the deleted
        rows cannot be reconstructed from current facets. Only the caller's
        run (in practice the active one) is a live answer worth correcting.

        DISCOVERED BY ANTI-JOIN, not from a key list. The embedding delete
        and this one commit in separate transactions, so a crash between
        them used to strand the assignment forever: the next tick derived
        its keys from embeddings that still EXISTED, and this conversation's
        was already gone. Asking the assignment table which of its own rows
        have no embedding is idempotent — every tick rediscovers the
        leftover and converges, whatever happened last time.

        The predicate is "no embedding row at all", deliberately not "none
        at the current ``embedding_version``": a version bump leaves every
        row present but stale, and scoping by version would delete the
        active run's ENTIRE membership on the tick the version changed,
        blanking the page until the refit lands.
        """
        from src.models.session_topics import SessionFacetEmbedding

        a = SessionTopicAssignment
        e = SessionFacetEmbedding
        orphan = ~sa.exists().where((e.source == a.source) & (e.thread_id == a.thread_id))
        stmt = delete(a.__table__).where(a.run_id == run_id).where(orphan)
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).rowcount or 0)

    def topics_for(self, run_id: str) -> list[dict[str, Any]]:
        """Every column, ``centroid`` included — the FIT-CONSUMING shape.

        ``_assign_pending`` (``app/worker/kinds_session_topics.py``) needs the
        raw 384-dim vectors to run ``nearest_centroid`` against; that is the
        ONLY caller that should reach for this method. A browser-facing
        caller wants :meth:`topics_for_display` instead — see its docstring
        for why shipping ``centroid`` to the API is a real cost, not a
        theoretical one.
        """
        stmt = (
            select(SessionTopic)
            .where(SessionTopic.run_id == run_id)
            .order_by(SessionTopic.size.desc(), SessionTopic.topic_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def _private_medoids(self, rows: list[dict[str, Any]]) -> set[tuple[str, str]]:
        keys = {(r["medoid_source"], r["medoid_thread_id"]) for r in rows if r.get("medoid_thread_id")}
        if not keys:
            return set()
        stmt = sa.text(
            "SELECT e.source, e.thread_id FROM unnest(CAST(:sources AS text[]), CAST(:threads AS text[])) "
            f"AS e(source, thread_id) WHERE NOT ({not_private_sql('e')})"
        )
        params = {"sources": [s for s, _ in keys], "threads": [t for _, t in keys]}
        with self._engine.connect() as conn:
            return {(row.source, row.thread_id) for row in conn.execute(stmt, params)}

    def topics_for_display(self, run_id: str) -> list[dict[str, Any]]:
        """Every column EXCEPT ``centroid`` — the API/page-consuming shape.

        ``GET /api/admin/session-analysis/topics`` renders a table (name,
        size, mean distance, medoid link) and never plots or compares
        vectors, so it has no use for ``centroid`` — a 384-``REAL`` array per
        topic. At the default ``k=125`` that column alone is ~48,000 floats,
        roughly 1 MB of JSON, shipped to the browser on every page load for
        nothing: it also puts the run's whole vector space in a client that
        has no business seeing it. ``_assign_pending`` is the one caller that
        actually needs the vectors; it uses :meth:`topics_for` instead.
        """
        cols = [c for c in SessionTopic.__table__.columns if c.name != "centroid"]
        stmt = (
            select(*cols).where(SessionTopic.run_id == run_id).order_by(SessionTopic.size.desc(), SessionTopic.topic_id)
        )
        with self._engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings()]
        hidden = self._private_medoids(rows)
        for row in rows:
            if (row.get("medoid_source"), row.get("medoid_thread_id")) in hidden:
                row.update(medoid_source=None, medoid_thread_id=None, provisional_name=None)
        return rows

    def topic_source_breakdown(self, run_id: str, *, visible_only: bool = False) -> dict[int, dict[str, int]]:
        """Each topic's LIVE per-source assignment counts, in ONE grouped query.

        Two Devin-review findings on PR #2746 share this one method:

        FIX 9 — the design (decision 3, joint single fit over both corpora)
        explicitly promises a per-topic ``source`` breakdown on the page,
        specifically so corpus dominance is visible if one corpus ever
        outnumbers the other by enough to skew ``k``. Neither the repository
        nor the page provided it before this method.

        FIX 5 — summing one topic's counts here also gives its LIVE size,
        which is what the admin page must render instead of the stored
        ``session_topics.size`` column: ``assign_many`` upserts assignment
        rows but never touches that column, so it freezes at fit time while
        incremental (nearest-centroid) assignment keeps moving members
        between topics. Reusing this query for both needs means the page
        pays ONE extra grouped query per load, not two, and not one per topic
        (which would be N+1 at ``k`` around 125).
        """
        a = SessionTopicAssignment
        stmt = select(a.topic_id, a.source, func.count()).where(a.run_id == run_id).group_by(a.topic_id, a.source)
        if visible_only:
            stmt = stmt.where(sa.text(not_private_sql(a.__tablename__)))
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
        out: dict[int, dict[str, int]] = {}
        for topic_id, source, count in rows:
            out.setdefault(int(topic_id), {})[source] = int(count)
        return out

    def drift_for(self, run_id: str, *, visible_only: bool = False) -> dict[str, int]:
        """Total assignments and how many were placed after the fit."""
        a = SessionTopicAssignment
        stmt = select(
            func.count(),
            func.count().filter(a.assigned_by == "nearest_centroid"),
        ).where(a.run_id == run_id)
        if visible_only:
            stmt = stmt.where(sa.text(not_private_sql(a.__tablename__)))
        with self._engine.connect() as conn:
            total, incremental = conn.execute(stmt).one()
        return {"total": int(total), "incremental": int(incremental)}

    def sample_conversations(
        self, run_id: str, topic_id: int, limit: int, *, spread: bool = False
    ) -> list[dict[str, Any]]:
        """Members of one topic, most representative (nearest centroid) first."""
        a = SessionTopicAssignment
        f = SessionFacet
        t = SessionTopic
        is_medoid = sa.and_(t.medoid_source == a.source, t.medoid_thread_id == a.thread_id)
        stmt = (
            select(
                a.source,
                a.thread_id,
                a.distance,
                a.assigned_by,
                sa.func.coalesce(is_medoid, False).label("is_medoid"),
                f.task_label,
                f.task_summary,
                f.task_succeeded,
                f.conversation_start,
            )
            .select_from(
                a.__table__.join(f.__table__, (a.source == f.source) & (a.thread_id == f.thread_id)).outerjoin(
                    t.__table__, (t.run_id == a.run_id) & (t.topic_id == a.topic_id)
                )
            )
            .where((a.run_id == run_id) & (a.topic_id == topic_id))
            .where(sa.text(not_private_sql(a.__tablename__)))
            .order_by(a.distance.asc(), a.thread_id.asc())
        )
        if not spread:
            stmt = stmt.limit(limit)
        with self._engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings()]
        if not spread or len(rows) <= limit or limit < 2:
            return rows[:limit]
        return [rows[i * (len(rows) - 1) // (limit - 1)] for i in range(limit)]

    def topic_member_texts(self, run_id: str) -> dict[int, list[str]]:
        a = SessionTopicAssignment
        f = SessionFacet
        stmt = (
            select(a.topic_id, f.task_label, f.task_summary)
            .select_from(a.__table__.join(f.__table__, (a.source == f.source) & (a.thread_id == f.thread_id)))
            .where(a.run_id == run_id)
            .where(sa.text(not_private_sql(a.__tablename__)))
        )
        texts: dict[int, list[str]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt):
                texts.setdefault(row.topic_id, []).append(f"{row.task_label or ''} {row.task_summary or ''}")
        return texts

    def nodes_for_threads(self, thread_ids: list[str], source: str = "chat") -> dict[str, str]:
        ids = sorted({t for t in thread_ids if t})
        if not ids:
            return {}
        run = self.active_run()
        if run is None:
            return {}
        stmt = sa.text(
            "SELECT a.thread_id, t.node_id FROM session_topic_assignments a "
            "JOIN session_topics t ON t.run_id = a.run_id AND t.topic_id = a.topic_id "
            "WHERE a.run_id = :run AND a.source = :source AND a.thread_id = ANY(:ids) "
            f"AND t.node_id IS NOT NULL AND NOT t.is_misc AND {not_private_sql('a')}"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt, {"run": run["id"], "source": source, "ids": ids}).all()
        return {r[0]: r[1] for r in rows}
