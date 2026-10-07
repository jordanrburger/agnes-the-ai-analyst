"""Replay of TLC counterexamples: two executions of ONE session-topics-fit job.

Models: formal/worker_queue/JobQueue.tla (NoConcurrentExec) and
formal/worker_queue/TopicsFit.tla (AtMostOneActive).

1. JobQueue.tla, NoConcurrentExec -- the queue is at-least-once, by design:

     Enqueue(fit) ; Claim(w2) ; Expire ; Claim(w1)   -> w1 and w2 both run it

   A lease that expires while its handler thread is still running (heartbeat
   failing for a lease period, a paused process) is reclaimed and the first
   thread keeps going (app/worker/runtime.py module docstring). The fixed
   ``FIT_IDEMPOTENCY_KEY`` only dedups the ENQUEUE, so it does not prevent
   this -- contrary to the comment on the constant ("cannot spawn two
   concurrent KMeans runs"). The jobs row itself stays fenced (the stale
   ``complete()`` is a no-op); the fit's DOMAIN write is not.
   ``test_one_fit_job_can_run_on_two_workers`` pins that precondition on the
   real repository (it passes: this is documented behaviour).

2. TopicsFit.tla, AtMostOneActive -- ``complete_run`` supersedes with
   ``UPDATE .. SET status='superseded' WHERE status='active'`` under READ
   COMMITTED. That statement never sees the OTHER fit's run, which is only
   'active' in an uncommitted transaction (first fit), or which it skips
   after waiting on the row lock because the row was not 'active' in its
   snapshot (refit). Both fits commit their own run as 'active':

     first fit: F2.Snap{} ; F2.Apply ; F1.Snap{} ; F1.Apply ; F1.Activate ;
                F1.Commit ; F2.Activate ; F2.Commit   -> runs 1 and 2 active
     refit:     F1.Snap{0}; F2.Snap{0}; F1.Apply(locks 0) ; F1.Activate ;
                F1.Commit ; F2.Apply (waited on 0, re-check: superseded,
                skip) ; F2.Activate ; F2.Commit        -> runs 1 and 2 active

   Replayed below on the real ``SessionTopicsPgRepository.complete_run``
   against real Postgres; the only instrumentation is an engine event hook
   that parks fit 1's transaction right after its own "activate" UPDATE,
   i.e. before COMMIT. Expected to FAIL until complete_run serializes (or
   fences) the activation.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def engine(pg_engine_with_schema):
    return pg_engine_with_schema


def _repo(engine):
    from src.repositories.session_topics_pg import SessionTopicsPgRepository

    return SessionTopicsPgRepository(engine)


def _start(repo, run_id: str) -> None:
    repo.start_run(run_id, created_at=NOW, random_seed=0, n_init=3, embedding_model="m", embedding_version=1)


def _complete(repo, run_id: str) -> None:
    repo.complete_run(
        run_id, topics=[], assignments=[], k=2, n_conversations=10, mean_distance=0.5, completed_at=datetime.now(UTC)
    )


def _active(engine) -> list[str]:
    with engine.connect() as conn:
        return sorted(r[0] for r in conn.execute(sa.text("SELECT id FROM session_topic_runs WHERE status = 'active'")))


class _ParkAfterActivate:
    """Engine hook: park the transaction of the thread that runs
    ``complete_run(run_id)`` right after its activate UPDATE executed."""

    def __init__(self, engine, run_id: str) -> None:
        self.engine = engine
        self.run_id = run_id
        self.thread_ident: int | None = None
        self.parked = threading.Event()
        self.release = threading.Event()

    def __call__(self, conn, cursor, statement, parameters, context, executemany):
        if threading.get_ident() != self.thread_ident:
            return
        if not statement.lstrip().upper().startswith("UPDATE SESSION_TOPIC_RUNS"):
            return
        if not isinstance(parameters, dict) or "k" not in parameters or self.run_id not in parameters.values():
            return
        self.parked.set()
        assert self.release.wait(timeout=20), "fit 1 was never released"

    def __enter__(self):
        sa.event.listen(self.engine, "after_cursor_execute", self)
        return self

    def __exit__(self, *exc):
        self.release.set()
        sa.event.remove(self.engine, "after_cursor_execute", self)


def _blocked_on_lock(engine) -> bool:
    with engine.connect() as conn:
        n = conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND query ILIKE 'UPDATE session_topic_runs%'"
            )
        ).scalar()
    return bool(n)


def _race(engine, *, previous_active: str | None) -> list[str]:
    repo = _repo(engine)
    if previous_active is not None:
        _start(repo, previous_active)
        _complete(repo, previous_active)
    _start(repo, "fit-1")
    _start(repo, "fit-2")

    errors: list[Exception] = []

    with _ParkAfterActivate(engine, "fit-1") as hook:

        def fit1() -> None:
            hook.thread_ident = threading.get_ident()
            try:
                _complete(repo, "fit-1")
            except Exception as exc:  # noqa: BLE001 -- surfaced by the assert below
                errors.append(exc)

        def fit2() -> None:
            try:
                _complete(repo, "fit-2")
            except Exception as exc:  # noqa: BLE001 -- surfaced by the assert below
                errors.append(exc)

        t1 = threading.Thread(target=fit1)
        t1.start()
        assert hook.parked.wait(timeout=20), "fit 1 never reached its activate UPDATE"
        t2 = threading.Thread(target=fit2)
        t2.start()
        if previous_active is None:
            # Nothing for fit 2 to wait on: it commits while fit 1 is parked.
            t2.join(timeout=20)
            assert not t2.is_alive()
        else:
            # Fit 2's supersede waits on the row lock fit 1 holds on the
            # previous active run; release fit 1 once fit 2 is waiting.
            deadline = time.monotonic() + 20
            while not _blocked_on_lock(engine) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert _blocked_on_lock(engine), "fit 2 never blocked on fit 1's row lock"
        hook.release.set()
        t1.join(timeout=20)
        t2.join(timeout=20)
    assert not errors, errors
    return _active(engine)


def test_one_fit_job_can_run_on_two_workers(engine):
    """Precondition (documented at-least-once behaviour, passes): a fit job
    whose lease expired is handed to a second worker while the first still
    holds it; only the jobs row is fenced."""
    from app.worker.kinds_session_topics import FIT_IDEMPOTENCY_KEY
    from src.repositories.jobs_pg import JobsPgRepository

    jobs = JobsPgRepository(engine)
    job = jobs.enqueue("session-topics-fit", {"reason": "no_active_run"}, idempotency_key=FIT_IDEMPOTENCY_KEY)
    first = jobs.claim_next(kinds=["session-topics-fit"], worker_id="w1", lease_seconds=300)
    assert first["id"] == job["id"]
    # The lease runs out while w1's handler is still running (Expire).
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET lease_expires_at = :t WHERE id = :i"),
            {"t": datetime.now(UTC) - timedelta(seconds=1), "i": job["id"]},
        )
    # A second enqueue of the same key still dedups onto the SAME job ...
    assert jobs.enqueue("session-topics-fit", {"reason": "drift"}, idempotency_key=FIT_IDEMPOTENCY_KEY)["deduped"]
    # ... yet that job is now claimed a second time: two concurrent fits.
    second = jobs.claim_next(kinds=["session-topics-fit"], worker_id="w2", lease_seconds=300)
    assert second is not None and second["id"] == job["id"]
    assert second["lease_token"] != first["lease_token"]
    # The jobs row is fenced: the stale claimant's completion is a no-op.
    assert jobs.complete(job["id"], "w1", first["lease_token"]) is False
    assert jobs.complete(job["id"], "w2", second["lease_token"]) is True


def test_concurrent_first_fits_leave_one_active_run(engine):
    active = _race(engine, previous_active=None)
    assert len(active) <= 1, f"two active clustering runs after concurrent first fits: {active}"


def test_concurrent_refits_leave_one_active_run(engine):
    active = _race(engine, previous_active="run-0")
    assert len(active) <= 1, f"two active clustering runs after concurrent refits: {active}"
