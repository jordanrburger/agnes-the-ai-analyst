"""A caller-supplied ``timeout_s`` reaches the remote engines' own knobs.

``run_catalog_query``'s DuckDB watchdog can only interrupt the analytics
connection; a statement shipped straight to BigQuery's jobs API (the
policied-remote arm) or to a Databricks SQL warehouse never runs on it. The
artifacts refresh passes a per-query deadline, so both transports must be
told about it themselves -- and must stay exactly as they were when no
deadline is given (plain ``POST /api/query``).
"""

from __future__ import annotations

import concurrent.futures

import pyarrow as pa
import pytest


class _FakeJob:
    job_id = "j-1"
    total_bytes_processed = 10
    total_bytes_billed = 12

    def __init__(self, *, finishes: bool = True) -> None:
        self.finishes = finishes
        self.result_timeouts: list = []
        self.cancelled = False

    def result(self, timeout=None):
        self.result_timeouts.append(timeout)
        if not self.finishes:
            raise concurrent.futures.TimeoutError()
        return self

    def cancel(self):
        self.cancelled = True
        return True

    def to_arrow(self, create_bqstorage_client=True):
        return pa.table({"c": [1]})


def _bq(job: _FakeJob, captured: dict):
    from connectors.bigquery.access import BqAccess, BqProjects

    class _FakeClient:
        def query(self, sql, job_config=None):
            captured["job_config"] = job_config
            return job

    return BqAccess(BqProjects(billing="bp", data="dp"), client_factory=lambda projects: _FakeClient())


# -- BigQuery ------------------------------------------------------------


def test_bq_without_a_deadline_is_unchanged():
    from connectors.bigquery.access import run_bq_query_to_arrow

    captured: dict = {}
    job = _FakeJob()
    run_bq_query_to_arrow(_bq(job, captured), "SELECT 1")
    assert captured["job_config"].job_timeout_ms is None
    assert job.result_timeouts == []


def test_bq_deadline_reaches_the_job_and_the_wait():
    from connectors.bigquery.access import run_bq_query_to_arrow

    captured: dict = {}
    job = _FakeJob()
    table, _info = run_bq_query_to_arrow(_bq(job, captured), "SELECT 1", timeout_s=42.5)
    assert table.num_rows == 1
    # Server-side: BigQuery itself stops the job past this.
    assert int(captured["job_config"].job_timeout_ms) == 42500
    # Client-side: the worker thread is not held past it either.
    assert job.result_timeouts == [42.5]


def test_bq_deadline_expiry_cancels_the_job_and_raises_a_timeout():
    from connectors.bigquery.access import BqQueryTimeout, run_bq_query_to_arrow

    job = _FakeJob(finishes=False)
    with pytest.raises(BqQueryTimeout) as exc:
        run_bq_query_to_arrow(_bq(job, {}), "SELECT 1", timeout_s=5)
    assert job.cancelled is True
    assert "5s" in str(exc.value)


def test_policied_remote_bq_passes_the_deadline_and_lets_a_timeout_through(monkeypatch):
    """A timeout carries no policy literal, so it is not flattened into a
    ``policy_error`` -- the caller answers it like any interrupted query."""
    from app.api import query as q
    from connectors.bigquery.access import BqQueryTimeout

    monkeypatch.setattr(q, "_bq_policied_execution_sql", lambda *a, **k: ("SELECT 1", {}, {"t1"}))
    seen: dict = {}

    def _run(bq, sql, *, query_parameters=None, labels=None, timeout_s=None):
        seen["timeout_s"] = timeout_s
        raise BqQueryTimeout(timeout_s)

    monkeypatch.setattr(q, "run_bq_query_to_arrow", _run)
    with pytest.raises(BqQueryTimeout):
        q._execute_policied_remote_bq(
            "SELECT 1", {"id": "u"}, object(), name_lookups=[], labels={}, expected_ids={"t1"}, timeout_s=7
        )
    assert seen["timeout_s"] == 7


# -- Databricks ----------------------------------------------------------


def _capture_execute_select(monkeypatch) -> dict:
    seen: dict = {}

    def _execute_select(sql, **kw):
        seen.update(kw)
        return (["c"], [(1,)], False, 1)

    monkeypatch.setattr("connectors.databricks.remote.execute_select", _execute_select)
    monkeypatch.setattr("app.api.query._databricks_statement_timeout_s", lambda: 120.0)
    return seen


def test_databricks_without_a_deadline_uses_the_configured_timeout(monkeypatch):
    from app.api.query import _execute_databricks_plan

    seen = _capture_execute_select(monkeypatch)
    _execute_databricks_plan({"sql": "SELECT 1", "settings": {}}, 10, "u@example.com")
    assert seen["timeout_s"] == 120.0


def test_databricks_deadline_caps_the_statement_timeout(monkeypatch):
    from app.api.query import _execute_databricks_plan

    seen = _capture_execute_select(monkeypatch)
    _execute_databricks_plan({"sql": "SELECT 1", "settings": {}}, 10, "u@example.com", timeout_s=30)
    assert seen["timeout_s"] == 30


def test_databricks_deadline_never_extends_the_configured_cap(monkeypatch):
    from app.api.query import _execute_databricks_plan

    seen = _capture_execute_select(monkeypatch)
    _execute_databricks_plan({"sql": "SELECT 1", "settings": {}}, 10, "u@example.com", timeout_s=900)
    assert seen["timeout_s"] == 120.0
