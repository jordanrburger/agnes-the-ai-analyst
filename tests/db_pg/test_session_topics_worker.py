"""The assign and fit job handlers (design 2026-09-16).

Everything here runs against fakes: a fake embedder, and the real repos on a
real test Postgres. No torch, no sklearn model download — ``clustering_on``
and ``fake_embedder`` patch every extra-gated call the brief's tests exercise.

Lives under ``tests/db_pg/`` rather than ``tests/`` because it needs the
``pg_engine`` fixture, which is scoped to this directory
(``tests/db_pg/conftest.py`` — there is no such fixture at ``tests/
conftest.py``). ``pg_app`` below follows the same local-fixture pattern Task 5
used in the sibling ``test_session_topics_repo.py``: a per-test Postgres
schema, Alembic-upgraded to head, wired into the repository factory so
production code (``session_facets_repo()`` / ``session_facet_embeddings_
repo()`` / ``session_topics_repo()`` / ``jobs_repo()``) is exercised exactly
as it runs in production, not a repo class instantiated directly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text as sa_text

from app.worker import kinds_session_topics as worker
from src.db_pg import get_engine

REPO_ROOT = Path(__file__).resolve().parents[2]

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)


def _make_pg_repos(pg_engine_at_head, monkeypatch):
    """Upgrade a fresh PG schema to head and point the factory at it."""

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    """Schema-ready Postgres engine wired into the repository factory.

    Named ``pg_app`` for parity with the brief's tests and with Task 5's own
    local fixture of the same name in ``test_session_topics_repo.py``.
    """
    _make_pg_repos(pg_engine_at_head, monkeypatch)
    return pg_engine_at_head


def _facet(pg_app, source, thread_id, label="a label"):
    """Insert the parent ``session_facets`` row an embedding cascades from.

    Verbatim shape from ``tests/db_pg/test_session_topics_repo.py::_facet``.
    """
    from src.repositories import session_facets_repo

    session_facets_repo().upsert(
        {
            "source": source,
            "thread_id": thread_id,
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": label,
            "conversation_end": NOW,
        }
    )


@pytest.fixture
def seed_facets(pg_app):
    """``seed_facets([(source, thread_id, label), ...])`` — bulk ``_facet``."""

    def _seed(rows):
        for source, thread_id, label in rows:
            _facet(pg_app, source, thread_id, label)

    return _seed


@pytest.fixture
def clustering_on(monkeypatch):
    monkeypatch.setattr(
        worker,
        "get_session_analysis_clustering_config",
        lambda: {
            "target_topic_size": 2,
            "min_topic_size": 1,
            "min_conversations": 2,
            "max_topics": 500,
            "refit_interval_days": 7,
            "cold_refit_interval_days": 30,
            "refit_drift_threshold": 0.20,
            "random_seed": 42,
            "max_embed_per_run": 2000,
        },
    )


@pytest.fixture
def fake_embedder(monkeypatch):
    """Deterministic 384-dim 'embeddings' derived from the text itself.

    Only the first two coordinates carry any signal (``len(t) % 7`` and a
    char-sum hash); the remaining 382 are zero-padding. FIX 3 (whole-branch
    review) made ``upsert_many``/``complete_run`` validate vector length
    against the real 384-dim bge-small space, so a fake short vector would
    now raise ``ValueError`` on the very first write. Padding with a
    CONSTANT tail changes no test's relative distances — every vector gets
    the identical zero contribution in the padded dimensions — so this is
    purely a dimension fix, not a behavior change.
    """
    calls = []

    def _embed(texts):
        calls.append(list(texts))
        return [[float(len(t) % 7), float(sum(map(ord, t)) % 11), *([0.0] * 382)] for t in texts]

    monkeypatch.setattr(worker, "embed_builtin_texts", _embed)
    monkeypatch.setattr(worker, "builtin_available", lambda: True)
    monkeypatch.setattr(worker, "clustering_available", lambda: True)
    return calls


@pytest.fixture(autouse=True)
def fake_kmeans(monkeypatch):
    """Deterministic stand-in for the scikit-learn adapter.

    These tests are about the WORKER's logic — the three cache tiers, the
    refit triggers, the degradation channel — not about KMeans. Calling the
    real `kmeans_fit` here would make the whole file require the
    `agnes[embeddings]` extra, which CI deliberately does not install (it
    pulls torch), so the suite silently skipped in CI while passing locally.

    This fake assigns by the first vector component so a caller that seeds
    distinguishable vectors gets distinguishable clusters, and returns the
    exact `KMeansResult` shape the handler consumes.
    """
    from src.session_analysis.fit import KMeansResult

    def _fit(vectors, k, *, seed, n_init=3, init=None):
        if not vectors:
            raise ValueError("kmeans_fit needs at least one vector")
        if k > len(vectors):
            raise ValueError(f"k={k} exceeds n={len(vectors)}")
        labels = [i % k for i in range(len(vectors))]
        dim = len(vectors[0])
        centroids = []
        for c in range(k):
            members = [v for v, lab in zip(vectors, labels) if lab == c] or [vectors[0]]
            centroids.append([sum(vals) / len(members) for vals in zip(*members)] if dim else [])
        distances = [0.1 for _ in vectors]
        return KMeansResult(labels=labels, centroids=centroids, distances=distances)

    monkeypatch.setattr(worker, "kmeans_fit", _fit)
    return _fit


@pytest.fixture(autouse=True)
def _reset_degradation(monkeypatch):
    """``worker._DEGRADATION`` is a module global, not per-test state.

    Without resetting it, a test earlier in the file that degrades the
    embedder would leak that state into a LATER test that expects a clean
    "extra not installed" gate result (fix round 1: FIX 2's new
    degradation-first branch in ``_gate`` reads this same global).
    """
    monkeypatch.setattr(worker, "_DEGRADATION", None)


def test_skips_cleanly_when_clustering_is_off(monkeypatch, pg_app):
    monkeypatch.setattr(worker, "get_session_analysis_clustering_config", lambda: None)
    assert worker.run_assign({})["status"] == "skipped"
    assert worker.run_fit({})["status"] == "skipped"


def test_skips_cleanly_without_the_embeddings_extra(monkeypatch, pg_app, clustering_on):
    """The extra is genuinely absent — nothing to degrade, so a clean skip.

    `embedding_extra_installed` is patched rather than left to the host: the
    gate now branches on it, and without this the test would assert "skip" on
    CI (no extra) and "raise" on a developer machine that has the extra with
    a broken model — passing for a reason that has nothing to do with it.
    """
    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    monkeypatch.setattr(worker, "embedding_extra_installed", lambda: False)
    result = worker.run_assign({})
    assert result["status"] == "skipped"
    assert "embeddings" in result["reason"]
    assert worker.degradation_state() is None, "a missing package is not a degradation"


def test_assign_embeds_only_new_or_changed_facets(pg_app, clustering_on, fake_embedder, seed_facets):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    worker.run_assign({})
    assert len(fake_embedder[0]) == 2

    fake_embedder.clear()
    worker.run_assign({})
    assert fake_embedder == [], "unchanged facets must be a cache hit"


def test_assign_embeds_in_slices_and_leaves_the_rest_when_the_run_budget_is_spent(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    monkeypatch.setattr(worker, "EMBED_SLICE", 1)
    monkeypatch.setattr(worker, "EMBED_SECONDS_PER_RUN", 0.0)
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])

    embedded = []
    for _ in range(3):
        embedded.append(worker.run_assign({})["embedded"])
    assert embedded == [1, 1, 1]
    assert sorted(text for call in fake_embedder for text in call) == ["alpha", "beta", "gamma"]

    fake_embedder.clear()
    assert worker.run_assign({})["embedded"] == 0
    assert fake_embedder == []


def test_assign_embeds_every_slice_while_the_run_budget_lasts(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    monkeypatch.setattr(worker, "EMBED_SLICE", 1)
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])

    assert worker.run_assign({})["embedded"] == 3
    assert [len(call) for call in fake_embedder] == [1, 1, 1]


def test_embedding_version_bump_re_embeds_unchanged_text(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """The silent-failure case a two-clause predicate would miss.

    text_sha256 is computed from the composed text alone, so it does NOT move
    when only EMBEDDING_VERSION does. Without the version clause these rows
    would stay embedded under the old model forever and the next fit would
    blend two vector spaces.
    """
    seed_facets([("chat", "t1", "alpha")])
    worker.run_assign({})
    fake_embedder.clear()

    monkeypatch.setattr(worker, "EMBEDDING_VERSION", 2)
    worker.run_assign({})

    assert fake_embedder and fake_embedder[0] == ["alpha"]


def test_run_assign_enqueues_a_fit_with_the_no_active_run_reason(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """Renamed from ``test_fit_is_enqueued_once_under_a_fixed_idempotency_key``
    (FIX 4, whole-branch review): this test patches ``_enqueue_fit`` itself
    and asserts on a tuple the lambda constructs, so it only ever proved that
    ``_refit_reason`` returns ``"no_active_run"`` here and that the
    ``FIT_IDEMPOTENCY_KEY`` constant exists — never that two overlapping
    enqueues actually dedupe to one job. That real property now has its own
    test, ``test_two_overlapping_fit_enqueues_under_the_fixed_key_dedupe_to_one_job``
    below, which drives the live ``jobs_repo()`` rather than a fake.
    """
    enqueued = []
    monkeypatch.setattr(worker, "_enqueue_fit", lambda reason: enqueued.append((reason, worker.FIT_IDEMPOTENCY_KEY)))
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    worker.run_assign({})

    assert enqueued == [("no_active_run", "session-topics-fit")]


def test_two_overlapping_fit_enqueues_under_the_fixed_key_dedupe_to_one_job(pg_app):
    """The REAL property the design requires (FIX 4, whole-branch review):
    "two overlapping assign ticks, and a manual refit during a running fit,
    each produce exactly one fit, proving the fixed idempotency key." Drives
    the live ``jobs_repo().enqueue()`` against a real Postgres ``jobs`` table
    — not a fake ``_Jobs`` class and not a patched ``_enqueue_fit`` — because
    the dedup guarantee lives in the jobs table's partial unique index
    (``idx_jobs_idem``, ``WHERE idempotency_key IS NOT NULL AND status IN
    ('queued', 'running')``), not in anything ``app.worker.kinds_session_
    topics`` itself does.
    """
    from src.repositories import jobs_repo

    jobs = jobs_repo()

    # Two overlapping assign ticks both discovering "no active run" ...
    first = jobs.enqueue("session-topics-fit", {"reason": "no_active_run"}, idempotency_key=worker.FIT_IDEMPOTENCY_KEY)
    # ... and an operator clicking "Refit now" while that fit is still queued.
    second = jobs.enqueue(
        "session-topics-fit", {"reason": "admin_requested"}, idempotency_key=worker.FIT_IDEMPOTENCY_KEY
    )

    assert first["deduped"] is False
    assert second["deduped"] is True
    assert second["id"] == first["id"]

    queued = jobs.list(kind="session-topics-fit")
    assert len(queued) == 1


def test_fit_produces_topics_with_medoid_provisional_names(pg_app, clustering_on, fake_embedder, seed_facets):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})

    result = worker.run_fit({})
    assert result["status"] == "ok"

    from src.repositories import session_topics_repo

    run = session_topics_repo().active_run()
    assert run["status"] == "active"
    topics = session_topics_repo().topics_for(run["id"])
    assert topics
    assert all(t["provisional_name"] for t in topics if not t["is_misc"])


def test_fit_refuses_below_min_conversations(monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets):
    # Capture the current config BEFORE patching — a lambda that calls the
    # name it is replacing recurses forever.
    base = worker.get_session_analysis_clustering_config()
    monkeypatch.setattr(worker, "get_session_analysis_clustering_config", lambda: {**base, "min_conversations": 500})
    seed_facets([("chat", "t1", "alpha")])
    worker.run_assign({})

    result = worker.run_fit({})
    assert result["status"] == "skipped"
    assert "not enough" in result["reason"].lower()


def test_a_failed_fit_leaves_the_previous_active_run_intact(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})
    worker.run_fit({})

    from src.repositories import session_topics_repo

    first = session_topics_repo().active_run()["id"]

    def _boom(*args, **kwargs):
        raise RuntimeError("kmeans exploded")

    monkeypatch.setattr(worker, "kmeans_fit", _boom)

    # run_fit RE-RAISES rather than returning a "failed" dict (Devin review
    # PR #2746, FIX 2): the worker runtime marks any handler that RETURNS as
    # complete(), so returning here left the queue row `done` with an empty
    # jobs.error while the domain run was failed — queue-level alerting and
    # job history missed the failure entirely.
    with pytest.raises(RuntimeError, match="kmeans exploded"):
        worker.run_fit({})

    # The invariant this test exists for, unchanged by the re-raise: the run
    # status is written BEFORE the exception escapes, so the previous active
    # run is untouched and the failed one is recorded as failed.
    assert session_topics_repo().active_run()["id"] == first


def test_an_encode_failure_records_a_distinguishable_degradation_signal(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """embed_texts returns None (never raises) when it degrades. The page runs
    in the api process and cannot see the worker's cached model, so a
    persisted signal is the ONLY channel — and it must not be conflated with
    'the extra is not installed'.

    Fix round 1 (FIX 3): run_assign now RAISES EmbedderDegraded instead of
    returning a "failed" dict — that message (prefixed "embedder_degraded:")
    is what the worker runtime persists into ``jobs.error``, the actual
    cross-process channel a different process reads via
    ``last_degradation_from_jobs()``. ``degradation_state()`` remains the
    in-process signal this same worker can consult immediately.
    """
    seed_facets([("chat", "t1", "alpha")])
    monkeypatch.setattr(worker, "embed_builtin_texts", lambda texts: None)

    with pytest.raises(worker.EmbedderDegraded, match=r"^embedder_degraded:"):
        worker.run_assign({})

    state = worker.degradation_state()
    assert state is not None
    assert state["reason"] == "embedder_degraded"


def test_a_second_tick_after_degradation_reports_restart_not_missing_extra(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """Fix round 1 (FIX 2): once degraded, embedding_available() ALSO returns
    False from here on (src/ingest/embeddings.py's real degradation is
    sticky) — so without a degradation-first check in _gate, every tick after
    the first would misreport a live degradation as "the extra was never
    installed". One fix is a restart; the other is rebuilding the image.

    Fix wave (CRITICAL FIX 1): the second tick must RAISE again, not return a
    "skipped" dict. A skip completes the job "done" with ``jobs.error`` left
    ``NULL``, and the next hourly enqueue then creates a brand-new
    ``session-topics-assign`` row carrying no marker at all —
    ``last_degradation_from_jobs()`` orders by ``created_at DESC``, so within
    one scheduler interval it would read that clean new row and report the
    worker HEALTHY even though it is still permanently degraded. Raising
    every tick keeps refreshing the persisted marker instead.
    """
    seed_facets([("chat", "t1", "alpha")])
    monkeypatch.setattr(worker, "embed_builtin_texts", lambda texts: None)
    with pytest.raises(worker.EmbedderDegraded):
        worker.run_assign({})

    # Simulate the real, sticky degradation this worker would now exhibit.
    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    with pytest.raises(worker.EmbedderDegraded) as exc_info:
        worker.run_assign({})

    message = str(exc_info.value).lower()
    assert message.startswith("embedder_degraded:")
    assert "restart" in message
    assert "extra" not in message


def test_fit_still_runs_on_a_process_whose_embedder_degraded(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """A dividend of the tier separation: the fit reads stored vectors and
    never calls embed_texts, so it completes over a corpus that has merely
    stopped growing.

    Fix round 1 (FIX 5): the original version of this test patched
    embed_texts to degrade but left embedding_available() mocked True (via
    fake_embedder), so it passed even before run_fit's gate stopped
    requiring the embedder — it never reached the code it claimed to. Now it
    also flips embedding_available() to False, simulating the actually
    poisoned process this test is named for.
    """
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})

    monkeypatch.setattr(worker, "embed_builtin_texts", lambda texts: None)
    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    assert worker.run_fit({})["status"] == "ok"


def test_assignment_continues_while_a_refit_is_merely_overdue(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    """Fix round 1 (FIX 4): only an EMBEDDING VERSION CHANGE makes the active
    run's centroids meaningless to assign against. Every other refit reason
    (stale by time, drift over threshold) still has an active run that is
    the best available answer — suppressing assignment for those too would
    let a corpus growing behind a stuck refit (e.g. an operator raised
    min_conversations above the embedded corpus) go silently unassigned
    forever, invisible to both `drift_for` (only counts rows that already
    have an assignment) and `pending_count` (only counts rows with no
    embedding at all).
    """
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})
    worker.run_fit({})

    # Force `run_is_stale` on the very next tick: refit_interval_days=0 means
    # any positive age (guaranteed by the DB round-trips below) trips it.
    base = worker.get_session_analysis_clustering_config()
    monkeypatch.setattr(worker, "get_session_analysis_clustering_config", lambda: {**base, "refit_interval_days": 0})

    seed_facets([("chat", "t3", "gamma")])
    result = worker.run_assign({})

    assert result["refit_enqueued"] == "run_is_stale"
    assert result["assigned"] == 1, "a stale-but-active run must still receive new assignments"


def test_an_embedding_model_change_enqueues_a_cold_refit_and_pauses_assignment(
    monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets
):
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})
    worker.run_fit({})

    monkeypatch.setattr(worker, "builtin_model_name", lambda: "another-model")
    seed_facets([("chat", "t3", "gamma")])
    result = worker.run_assign({})

    assert result["refit_enqueued"] == "embedding_model_changed"
    assert result["assigned"] == 0
    assert worker.run_fit({})["fit_mode"] == "cold"


def test_run_assign_places_a_new_conversation_via_nearest_centroid(pg_app, clustering_on, fake_embedder, seed_facets):
    """Fix round 1 (FIX 6): no prior test called run_assign with an active
    run already in place, so _assign_pending/nearest_centroid were never
    executed at handler level, and _refit_reason's None branch (no refit
    due) had no coverage either.
    """
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})
    fit_result = worker.run_fit({})
    assert fit_result["status"] == "ok"

    seed_facets([("chat", "t4", "delta")])
    result = worker.run_assign({})

    assert result["status"] == "ok"
    assert result["refit_enqueued"] is None, "a fresh run needs no refit yet"
    assert result["assigned"] == 1

    from src.repositories import session_topics_repo

    run = session_topics_repo().active_run()
    # 3 members landed via the fit ("fit"), the 4th via this incremental tick
    # ("nearest_centroid") — `drift_for` is the only repo-level view that
    # distinguishes the two populations.
    assert session_topics_repo().drift_for(run["id"]) == {"total": 4, "incremental": 1}


def test_last_degradation_from_jobs_reads_the_real_persisted_marker(pg_app):
    """Fix round 2: the one committed test for last_degradation_from_jobs().

    Every OTHER degradation test in this file exercises the in-process
    ``_DEGRADATION`` global via ``degradation_state()`` — invisible to a
    DIFFERENT process, which is exactly why Task 9's admin page needs
    ``last_degradation_from_jobs()`` instead. Without a test driving the
    real job lifecycle, three plausible regressions would all ship green:
    the marker string drifting apart between ``EmbedderDegraded``'s message
    and the ``startswith`` check, ``jobs_repo().list()``'s ordering no
    longer meaning "most recent", or ``app/worker/runtime.py`` changing what
    it persists into ``jobs.error``. Any of those silently returns ``None``
    forever and the fifth availability gate quietly stops firing.

    Drives the actual three calls ``app/worker/runtime.py`` makes —
    ``enqueue`` -> ``claim_next`` -> ``fail`` — rather than writing
    ``jobs.error`` directly, so a change to any of those real code paths is
    what this test is exercising, not a re-description of them.
    """
    from src.repositories import jobs_repo

    jobs = jobs_repo()

    job = jobs.enqueue("session-topics-assign", {})
    claimed = jobs.claim_next(kinds=["session-topics-assign"], worker_id="test-worker")
    assert claimed is not None and claimed["id"] == job["id"]

    # str(exc), not a hand-typed literal: if the marker prefix ever drifts
    # apart between EmbedderDegraded's own message and the startswith check
    # in last_degradation_from_jobs, THIS assertion is what catches it —
    # a copy-pasted literal here would just silently agree with itself.
    exc = worker.EmbedderDegraded("embedder_degraded: embed_texts returned None")
    finalized = jobs.fail(claimed["id"], "test-worker", claimed["lease_token"], str(exc))
    assert finalized is True

    result = worker.last_degradation_from_jobs()
    assert result is not None
    assert result["reason"] == "embedder_degraded"
    assert result["at"] is not None

    # Negative case, and the ordering seam in one assertion: a NEWER job of
    # the same kind failed with an UNRELATED error must make the reader
    # return None — not the older degraded job's marker. This only holds if
    # jobs_repo().list() actually orders by "most recent" correctly; an
    # ordering regression would make this assertion see the OLD degraded
    # job instead and pass for the wrong reason, so it has to run after, and
    # against a job created after, the positive case above.
    job2 = jobs.enqueue("session-topics-assign", {})
    claimed2 = jobs.claim_next(kinds=["session-topics-assign"], worker_id="test-worker")
    assert claimed2 is not None and claimed2["id"] == job2["id"]
    jobs.fail(claimed2["id"], "test-worker", claimed2["lease_token"], "some other unrelated failure")

    assert worker.last_degradation_from_jobs() is None


def test_degradation_marker_survives_the_retry_window(pg_app):
    """A requeued failure still reports as degraded.

    `JobsRepository.fail` returns a RETRYABLE job to 'queued' while keeping
    the error, so a probe that accepted only status == 'failed' cleared the
    marker for the whole 5-minute retry window and the API reported
    clustering healthy on a worker that was still degraded (Devin review
    PR #2746). Only a job that actually SUCCEEDED clears it.
    """
    from src.repositories import jobs_repo

    repo = jobs_repo()
    marker = str(worker.EmbedderDegraded("embedder_degraded: embed_texts returned None"))

    for status, expected in (("queued", True), ("running", True), ("failed", True), ("done", False)):
        job = repo.enqueue("session-topics-assign", {}, idempotency_key=f"retrywindow-{status}")
        job_id = job["id"] if isinstance(job, dict) else job
        with get_engine().begin() as conn:
            conn.execute(
                sa_text("UPDATE jobs SET status=:s, error=:e, created_at=now() WHERE id=:i"),
                {"s": status, "e": marker, "i": job_id},
            )
        got = worker.last_degradation_from_jobs()
        assert (got is not None) is expected, (
            f"status={status!r} should {'report' if expected else 'clear'} degradation"
        )
        with get_engine().begin() as conn:
            conn.execute(sa_text("DELETE FROM jobs WHERE id=:i"), {"i": job_id})


def test_a_facet_losing_its_text_loses_its_topic_membership_too(pg_app, clustering_on, fake_embedder, seed_facets):
    """Retracting an embedding must retract the assignment with it.

    Topic sizes are counted LIVE from assignment rows, so an embedding
    deleted without its assignment leaves an excluded conversation still
    inflating its topic until an unrelated age or drift trigger forces a
    refit (Devin review PR #2746). End-to-end here; the two properties of
    the sweep that does it — run-scoped, and rediscovered from the
    assignment side every tick — have a test each below.
    """
    from src.repositories import session_facets_repo, session_topics_repo

    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})
    worker.run_fit({})

    repo = session_topics_repo()
    run_id = repo.active_run()["id"]
    before = repo.drift_for(run_id)["total"]
    assert before == 3

    # t2's next extraction produces neither a label nor a summary.
    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t2",
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": None,
            "task_summary": None,
            "conversation_end": NOW,
        }
    )
    worker.run_assign({})

    assert repo.drift_for(run_id)["total"] == before - 1, (
        "a conversation with no clusterable text must lose its topic membership, not just its embedding"
    )


def test_a_superseded_runs_membership_survives_a_retraction(pg_app, clustering_on, fake_embedder, seed_facets):
    """Today's retraction must not rewrite yesterday's snapshot.

    A completed run's topics, counts and medoids describe the corpus at fit
    time, and its assignment rows are the only record of that — nothing can
    rebuild them from current facets. The sweep is therefore scoped to the
    run it is correcting (Devin review PR #2746).
    """
    from src.repositories import session_facets_repo, session_topics_repo

    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})
    worker.run_fit({})
    repo = session_topics_repo()
    superseded = repo.active_run()["id"]
    worker.run_fit({})
    active = repo.active_run()["id"]
    assert active != superseded

    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t2",
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": None,
            "task_summary": None,
            "conversation_end": NOW,
        }
    )
    worker.run_assign({})

    assert repo.drift_for(active)["total"] == 2
    assert repo.drift_for(superseded)["total"] == 3, (
        "a superseded run is a historical snapshot; retracting a conversation today "
        "must not delete it from the answer a past fit already gave"
    )


def test_an_assignment_stranded_by_a_half_finished_retraction_is_swept_next_tick(
    pg_app, clustering_on, fake_embedder, seed_facets
):
    """The embedding delete and the membership delete commit separately.

    So a crash between them leaves an assignment with no embedding behind
    it. Discovery used to run off the embedding side — the next tick built
    its key list from embeddings that still EXISTED, and this one was
    already gone, so the leftover was permanent. The sweep asks the
    assignment table instead, which makes the repair retryable (Devin review
    PR #2746).
    """
    from src.repositories import (
        session_facet_embeddings_repo,
        session_facets_repo,
        session_topics_repo,
    )

    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta"), ("chat", "t3", "gamma")])
    worker.run_assign({})
    worker.run_fit({})
    repo = session_topics_repo()
    run_id = repo.active_run()["id"]

    # The crash: `_embed_pending` committed `delete_many`, then died. Note
    # that the next tick's orphan discovery can no longer see this key at
    # all — `get_states()` has nothing for it.
    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t2",
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": None,
            "task_summary": None,
            "conversation_end": NOW,
        }
    )
    session_facet_embeddings_repo().delete_many([("chat", "t2")])
    assert repo.drift_for(run_id)["total"] == 3, "the stranded assignment is still there"

    result = worker.run_assign({})

    assert result["retracted"] == 1
    assert repo.drift_for(run_id)["total"] == 2, (
        "a cleanup interrupted after the embedding committed must finish on the next tick"
    )


def test_a_model_that_will_not_load_is_a_degradation_not_a_missing_extra(monkeypatch, pg_app, clustering_on):
    """`_load_model` caches False for BOTH states; only one is a skip.

    `src/ingest/embeddings.py` sets `_model = False` on a failed model
    CONSTRUCTION exactly as it does on a missing import, and that is sticky
    for the life of the process. So an egress-restricted host that cannot
    fetch the bge-small weights used to report "the extra is not installed"
    and skip cleanly on every tick — while the api process, whose own
    `_model` is still None, fell through `embedding_capability()` to a
    package probe, answered True, and rendered the feature as healthy
    (Devin review PR #2746).
    """
    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    monkeypatch.setattr(worker, "embedding_extra_installed", lambda: True)

    with pytest.raises(worker.EmbedderDegraded, match=r"^embedder_degraded:") as exc:
        worker.run_assign({})

    # The prefix is the whole cross-process channel: `app/worker/runtime.py`
    # persists `str(exc)` into `jobs.error`, and that is what the api process
    # reads back through `last_degradation_from_jobs()`.
    assert "would not load" in str(exc.value)
    state = worker.degradation_state()
    assert state is not None
    assert state["reason"] == "embedder_unloadable", (
        "a model that will not load must be distinguishable from an encode failure — "
        "the first needs a model cache or egress fixed, the second only a restart"
    )


def test_a_worker_whose_model_never_loaded_keeps_reporting_it(monkeypatch, pg_app, clustering_on):
    """The marker must survive into later ticks, like an encode failure does.

    Once `_DEGRADATION` is set, `_gate`'s first branch short-circuits, so the
    SECOND tick must still raise (and so still persist a fresh marker) rather
    than fall through to a clean skip that would let the page read healthy
    within one scheduler interval.
    """
    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    monkeypatch.setattr(worker, "embedding_extra_installed", lambda: True)

    with pytest.raises(worker.EmbedderDegraded):
        worker.run_assign({})
    with pytest.raises(worker.EmbedderDegraded, match="restart the worker") as second:
        worker.run_assign({})

    assert str(second.value).startswith("embedder_degraded:")


def test_fit_survives_a_model_that_never_loaded(monkeypatch, pg_app, clustering_on, fake_embedder, seed_facets):
    """The tier split's whole dividend, under the new degradation reason too.

    A fit reads already-stored vectors, so an embedder that never loaded is
    none of its business — `_gate(needs_embedder=False)` must not see this.
    """
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})

    monkeypatch.setattr(worker, "builtin_available", lambda: False)
    monkeypatch.setattr(worker, "embedding_extra_installed", lambda: True)
    with pytest.raises(worker.EmbedderDegraded):
        worker.run_assign({})

    result = worker.run_fit({})

    assert result["status"] == "ok", "a fit over stored vectors must survive an unloadable model"


def test_an_assignment_is_stamped_before_its_vector_is_read(
    pg_app, clustering_on, fake_embedder, seed_facets, monkeypatch
):
    """`assigned_at` must never postdate the read it was computed from.

    `rows_needing_assignment` repairs a re-embedded row by `assigned_at <
    embedded_at`. If the stamp is captured AFTER the vectors are read, a
    concurrent re-embed lands in between and the repair predicate reads the
    resulting later stamp as "already caught up" — so the row keeps the topic
    its OLD vector earned, permanently and invisibly (Devin review PR #2746).
    `run_fit` already captured its `now` first, with a comment explaining
    exactly this; the incremental path did not.

    Asserted as the ordering itself rather than by racing two jobs: the spy
    records when the vector read happened, and the stamp must predate it.
    """
    from sqlalchemy import text as sa_text

    from src.db_pg import get_engine
    from src.repositories import session_topics_repo

    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])
    worker.run_assign({})
    worker.run_fit({})

    repo = session_topics_repo()
    run_id = repo.active_run()["id"]

    read_at: dict[str, datetime] = {}
    real = type(repo).rows_needing_assignment

    def spy(self, rid, version, model):
        rows = real(self, rid, version, model)
        read_at["at"] = datetime.now(UTC)
        return rows

    monkeypatch.setattr(type(repo), "rows_needing_assignment", spy)

    # A third conversation arrives, so this tick has something to assign.
    _facet(pg_app, "chat", "t3", "gamma")
    worker.run_assign({})

    assert "at" in read_at, "the incremental path must have run"
    with get_engine().connect() as conn:
        assigned_at = conn.execute(
            sa_text(
                "SELECT assigned_at FROM session_topic_assignments WHERE run_id=:r AND source='chat' AND thread_id='t3'"
            ),
            {"r": run_id},
        ).scalar_one()
    if assigned_at.tzinfo is None:
        assigned_at = assigned_at.replace(tzinfo=UTC)

    assert assigned_at < read_at["at"], (
        "the assignment stamp must predate the vector read, or a concurrent re-embed in between can never be repaired"
    )


@pytest.fixture
def two_models(monkeypatch, pg_app, fake_embedder):
    from src.ingest import embeddings as emb
    from src.repositories import embedding_serving_repo, session_facet_embeddings_repo

    def _embed(texts, model_key=None):
        dim = 1024 if model_key == "bge-m3" else 384
        return [[float(len(t) % 7), float(sum(map(ord, t)) % 11), *([0.0] * (dim - 2))] for t in texts]

    monkeypatch.setattr(worker, "embed_builtin_texts", _embed)
    monkeypatch.setattr(emb, "TRANSITION_READY", True)
    monkeypatch.setattr(emb, "_source_repos", lambda: [session_facet_embeddings_repo()])
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-m3")
    monkeypatch.setattr(worker, "target_model_key", lambda: "bge-m3")
    embedding_serving_repo().ensure("bge-small")
    emb.reset_serving_cache()
    yield emb
    emb.reset_serving_cache()


def test_the_serving_model_keeps_assigning_while_the_target_vectors_are_built(
    monkeypatch, pg_app, clustering_on, two_models, seed_facets
):
    from src.ingest.embeddings import BUILTIN_MODELS
    from src.repositories import embedding_serving_repo, session_facet_embeddings_repo

    small, large = BUILTIN_MODELS["bge-small"][0], BUILTIN_MODELS["bge-m3"][0]
    embeddings = session_facet_embeddings_repo()
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    first = worker.run_assign({})
    assert first["embedded"] == 2 and first["embedded_target"] == 2
    assert worker.run_fit({})["status"] == "ok"
    assert embeddings.stored_models() == {"bge-small", "bge-m3"}
    assert embeddings.has_missing_embeddings("bge-m3") is False

    seed_facets([("chat", "t3", "gamma")])
    assert embeddings.has_missing_embeddings("bge-m3") is True
    second = worker.run_assign({})
    assert second["refit_enqueued"] is None
    assert second["assigned"] == 1
    assert second["embedded_target"] == 1
    assert [len(r["embedding"]) for r in embeddings.load_for_version(1, small)] == [384, 384, 384]
    assert [len(r["embedding"]) for r in embeddings.load_for_version(1, large)] == [1024, 1024, 1024]

    assert two_models.promote_if_complete() is True
    assert embedding_serving_repo().get() == "bge-m3"
    monkeypatch.setattr(worker, "builtin_model_name", lambda: large)
    third = worker.run_assign({})
    assert third["refit_enqueued"] == "embedding_model_changed"
    assert third["assigned"] == 0
    assert embeddings.stored_models() == {"bge-m3"}


def test_a_target_model_that_does_not_answer_leaves_the_serving_model_assigning(
    monkeypatch, pg_app, clustering_on, two_models, seed_facets
):
    from src.repositories import session_facet_embeddings_repo

    def _embed(texts, model_key=None):
        if model_key == "bge-m3":
            return None
        return [[float(len(t) % 7), float(sum(map(ord, t)) % 11), *([0.0] * 382)] for t in texts]

    monkeypatch.setattr(worker, "embed_builtin_texts", _embed)
    seed_facets([("chat", "t1", "alpha"), ("chat", "t2", "beta")])

    result = worker.run_assign({})

    assert result["embedded"] == 2
    assert result["embedded_target"] == 0
    assert session_facet_embeddings_repo().stored_models() == {"bge-small"}
