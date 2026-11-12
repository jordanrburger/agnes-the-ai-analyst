"""A watch batch dispatches at most ONE agent run, whatever became of it.

The job table deduplicates an idempotency key only while its job is queued or
running (a partial unique index). A digest batch whose run was enqueued but
whose acknowledgement failed is retried later; if the run finished in the
meantime, the retry must reuse it rather than start a second, paid run.
The Postgres end-to-end twin lives in
``tests/db_pg/test_artifact_watches_pg.py::test_a_retried_agent_batch_never_runs_twice``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

import app.artifacts.watch_delivery as delivery
import src.artifacts.watches as w


class _FakeJobs:
    """The two ``jobs_repo`` methods the dispatcher uses, with the real
    table's dedupe semantics: a key collides only with a queued/running job."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def enqueue(self, kind, payload, *, idempotency_key=None, max_attempts=3, **_kw):
        if idempotency_key is not None:
            for row in self.rows:
                if row["idempotency_key"] == idempotency_key and row["status"] in ("queued", "running"):
                    return {**row, "deduped": True}
        row = {
            "id": uuid.uuid4().hex,
            "kind": kind,
            "payload": payload,
            "status": "queued",
            "idempotency_key": idempotency_key,
            "max_attempts": max_attempts,
            "created_at": datetime.now(UTC),
        }
        self.rows.append(row)
        return dict(row)

    def list_by_idempotency_prefix(self, prefix, *, statuses=None):
        return [
            dict(r)
            for r in self.rows
            if (r["idempotency_key"] or "").startswith(prefix) and (not statuses or r["status"] in statuses)
        ]


@pytest.fixture
def jobs(monkeypatch):
    fake = _FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: fake)
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: True)
    monkeypatch.setattr(w, "agent_runs_available", lambda: True)
    monkeypatch.setattr(
        w, "runnable_agent", lambda user_id, ref: {"id": "agent_1", "slug": "bot", "owner_user_id": "u1"}
    )
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: True)

    def _create_legacy_job(payload, *, run, idempotency_key=None, **_kw):
        from app.worker.registry import job_max_attempts

        row = fake.enqueue(
            "agent_response",
            payload,
            idempotency_key=idempotency_key,
            max_attempts=job_max_attempts("agent_response", payload),
        )
        return {**row, "run_id": None if row.get("deduped") else "run_x"}

    monkeypatch.setattr("app.chat.agent_jobs.create_legacy_job", _create_legacy_job)
    return fake


CHANNEL = {"id": "ch_1", "agent_id": "agent_1", "agent_slug": "bot"}
USER = {"id": "u1", "email": "u1@example.com"}
KEY = "artifact-watch-run:ch_1:evt_1"


def _dispatch(key=KEY):
    return delivery.dispatch_agent_run(CHANNEL, USER, "prompt", metadata={}, idempotency_key=key)


@pytest.mark.parametrize("final_status", ["done", "failed", "dead", "cancelled"])
def test_a_retried_batch_reuses_a_finished_run(jobs, final_status):
    first = _dispatch()
    assert first["run_id"] == "run_x"
    jobs.rows[0]["status"] = final_status  # the run finished before the ack

    again = _dispatch()

    assert len(jobs.rows) == 1
    assert again == {"job_id": first["job_id"], "run_id": None}


def test_a_retried_batch_reuses_a_queued_run(jobs):
    first = _dispatch()
    assert _dispatch()["job_id"] == first["job_id"]
    assert len(jobs.rows) == 1


def test_another_batch_still_gets_its_own_run(jobs):
    _dispatch()
    jobs.rows[0]["status"] = "done"
    other = _dispatch("artifact-watch-run:ch_1:evt_2")
    assert len(jobs.rows) == 2
    assert other["run_id"] == "run_x"


def test_a_key_that_merely_shares_a_prefix_is_not_a_prior_run(jobs):
    _dispatch(KEY + "0")
    jobs.rows[0]["status"] = "done"
    _dispatch(KEY)
    assert len(jobs.rows) == 2


def test_no_key_never_looks_for_a_prior_run(jobs):
    _dispatch(None)
    _dispatch(None)
    assert len(jobs.rows) == 2


def test_a_watch_run_is_never_resent_by_a_lease_reclaim(jobs):
    _dispatch()
    assert jobs.rows[0]["payload"]["mode"] == "fresh"
    assert jobs.rows[0]["max_attempts"] == 1
