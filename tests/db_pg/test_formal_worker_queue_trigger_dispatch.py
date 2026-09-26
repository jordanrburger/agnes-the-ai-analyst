"""Replay of a TLC counterexample on the real agent-trigger fire route.

Model: formal/worker_queue/TriggerDispatch.tla, invariant AtMostOneJob --
one delivery id's work is enqueued at most once (the promise in
``src/repositories/agent_triggers_pg.py``: a stale claim's takeover
"reus[es] a job that did in fact land ... rather than ever duplicating it").

TLC trace (a, b = two HTTP attempts of the same delivery id):

  a: Read -> Claim           delivery 'dispatching', lease 60 s
  a: stalls (GC / VM pause / starved replica) for more than 60 s
     ClaimExpires
  b: Read -> EarlyLookup(no job) -> Claim (takes the stale claim over)
  a: CheckRun, CheckPersisted (no job yet) -> about to INSERT
  b: CheckRun, CheckPersisted (no job yet) -> Enqueue: job 1
  worker: job 1 runs to 'done'
  a: Enqueue: the partial unique index only covers queued|running rows,
     job 1 is 'done', so the INSERT wins: job 2   -> the work runs twice

The dispatching lease is a lease without a fence: the stale holder is never
told it lost the claim, and its later INSERT is judged only against LIVE
jobs. Replayed here through the real ``POST /api/v1/triggers/{id}/fire``
route on real Postgres. Instrumentation: attempt A's ``enqueue`` call is
parked (it then runs the real enqueue); the 60 s of stall are simulated by
back-dating the delivery row's ``received_at`` -- the only clock the claim
takeover reads; job 1 finishing is simulated by setting its status to
'done' (what the worker does). Expected to FAIL until the stale holder's
enqueue is fenced (e.g. re-check the claim / any job with the key inside
the enqueue transaction, or carry the claim's run id into the job row).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from tests.db_pg.test_agent_triggers_pg import _agnes_fire, _created, _jobs, trig_env  # noqa: F401


def test_a_stalled_dispatch_and_its_takeover_enqueue_the_work_once(trig_env, monkeypatch):  # noqa: F811
    import app.api.agent_triggers as mod
    from src.repositories.agent_triggers_pg import _DISPATCH_LEASE_SECONDS

    env = trig_env
    t = _created(env)
    real_jobs_repo = mod.jobs_repo
    a_parked = threading.Event()
    a_release = threading.Event()
    enqueue_calls: list[int] = []

    class _ParkAttemptA:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def enqueue(self, *args, **kwargs):
            # TestClient serves every request from its own portal thread, so
            # attempt A is identified as the first caller, not by thread.
            enqueue_calls.append(1)
            if len(enqueue_calls) == 1:
                a_parked.set()
                assert a_release.wait(timeout=20), "attempt A was never released"
            return self._inner.enqueue(*args, **kwargs)

    monkeypatch.setattr(mod, "jobs_repo", lambda: _ParkAttemptA(real_jobs_repo()))
    results: dict[str, Any] = {}

    def attempt_a() -> None:
        results["a"] = _agnes_fire(env, t, delivery="stall")

    thread_a = threading.Thread(target=attempt_a)
    thread_a.start()
    assert a_parked.wait(timeout=20), "attempt A never reached its enqueue"

    # A has held the 'dispatching' claim for longer than its lease.
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_trigger_deliveries SET received_at = :at WHERE trigger_id = :t AND delivery_id = :d"),
            {"at": datetime.now(UTC) - timedelta(seconds=_DISPATCH_LEASE_SECONDS + 5), "t": t["id"], "d": "stall"},
        )

    # B: the sender's redelivery takes the stale claim over and enqueues.
    b = _agnes_fire(env, t, delivery="stall")
    assert b.status_code == 202, b.text
    assert b.json()["status"] == "accepted"
    assert len(_jobs(env)) == 1

    # The worker finishes B's job.
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'done', finished_at = now() WHERE kind = 'agent_response'"))

    # A wakes up and runs its (real) enqueue.
    a_release.set()
    thread_a.join(timeout=20)
    assert not thread_a.is_alive()

    jobs = _jobs(env)
    assert len(jobs) == 1, f"one delivery enqueued its work {len(jobs)} times: {[j['key'] for j in jobs]}"

    # A's own response must be checked too, not just the job count: a
    # request that 500s (or otherwise fails) alongside a coincidentally
    # correct job count would pass the assertion above while leaving the
    # fenced-enqueue fallback (`if job is None: ...` in
    # app/api/agent_triggers.py) completely unexercised. A's fence lost the
    # race (B's takeover holds the claim), so A must cleanly report the SAME
    # accepted run B produced -- never a 500, and no separate run of its own.
    a_result = results["a"]
    assert a_result.status_code == 202, a_result.text
    a_body = a_result.json()
    assert a_body["status"] == "accepted"
    assert a_body["run_id"] == b.json()["run_id"]
