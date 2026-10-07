from __future__ import annotations

import json

import pytest

from src import repositories
from src.wallet.catalog import SyncReport

_KIND = "wallet-catalog-sync"


@pytest.fixture
def worker_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    from src.db import close_system_db, get_system_db

    get_system_db()
    yield
    close_system_db()


@pytest.fixture
def handler(monkeypatch):
    from app.worker.kinds_wallet_catalog_sync import run_wallet_catalog_sync
    from app.worker.registry import JOB_KINDS, LIGHT_LANE, JobKind, register_kind

    real_use_pg = repositories.use_pg

    def pg_only_for_the_handler(payload):
        with monkeypatch.context() as scoped:
            scoped.setattr("src.repositories.use_pg", lambda: True)
            return run_wallet_catalog_sync(payload)

    JOB_KINDS.clear()
    register_kind(JobKind(name=_KIND, handler=pg_only_for_the_handler, lane=LIGHT_LANE, retry_in_seconds=None))
    monkeypatch.setattr("src.repositories.use_pg", real_use_pg)
    monkeypatch.setattr("app.worker.kinds_wallet_catalog_sync._wallet_enabled", lambda: True)
    monkeypatch.setattr("app.worker.kinds_wallet_catalog_sync.wallet_repo", lambda: object())
    yield
    JOB_KINDS.clear()


def _job_run_rows():
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="job.run", limit=50)
    return rows


def _params(row):
    value = row.get("params")
    return json.loads(value) if isinstance(value, str) else (value or {})


def _report(status, error=None):
    return SyncReport(status=status, pages=1, items=3, stored=3, removed=0, error=error)


def test_failed_report_raises_with_the_stored_error(handler, monkeypatch):
    from app.worker.kinds_wallet_catalog_sync import WalletCatalogSyncFailed, run_wallet_catalog_sync

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)

    monkeypatch.setattr(
        "src.wallet.catalog.sync_catalog", lambda repo, now: _report("failed", "catalog returned no items")
    )

    with pytest.raises(WalletCatalogSyncFailed, match="catalog returned no items"):
        run_wallet_catalog_sync({})


def test_failed_report_is_audited_as_an_error(worker_env, handler, monkeypatch):
    from app.worker.kinds import dispatch_job

    monkeypatch.setattr("src.wallet.catalog.sync_catalog", lambda repo, now: _report("failed", "boom"))

    with pytest.raises(RuntimeError):
        dispatch_job({"id": "job-f", "kind": _KIND, "payload_json": {}})

    rows = _job_run_rows()
    assert len(rows) == 1
    assert _params(rows[0])["outcome"] == "error"
    assert rows[0]["result"] == "error:WalletCatalogSyncFailed"


def test_ok_report_is_still_a_successful_job(worker_env, handler, monkeypatch):
    from app.worker.kinds import dispatch_job

    monkeypatch.setattr("src.wallet.catalog.sync_catalog", lambda repo, now: _report("ok"))

    result = dispatch_job({"id": "job-ok", "kind": _KIND, "payload_json": {}})

    assert result["status"] == "ok"
    assert result["items"] == 3
    rows = _job_run_rows()
    assert len(rows) == 1
    assert _params(rows[0])["outcome"] == "success"


def test_skip_paths_still_return_normally(handler, monkeypatch):
    from app.worker.kinds_wallet_catalog_sync import run_wallet_catalog_sync

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.worker.kinds_wallet_catalog_sync._wallet_enabled", lambda: False)
    assert run_wallet_catalog_sync({}) == {"status": "skipped", "reason": "wallet_disabled"}

    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert run_wallet_catalog_sync({}) == {"status": "skipped", "reason": "requires_postgres_backend"}


def _failure_count():
    from app.observability.metrics import REGISTRY

    return sum(
        sample.value
        for metric in REGISTRY.collect()
        for sample in metric.samples
        if sample.name == "agnes_job_failures_total" and sample.labels.get("kind") == _KIND
    )


def test_worker_runtime_records_the_failed_refresh_end_to_end(worker_env, handler, monkeypatch):
    import asyncio

    from app.worker.runtime import worker_loop
    from src.repositories import jobs_repo
    from tests.test_worker_runtime import _job_reached, _run_and_cancel

    monkeypatch.setattr(
        "src.wallet.catalog.sync_catalog", lambda repo, now: _report("failed", "catalog returned no items")
    )
    repo = jobs_repo()
    job = repo.enqueue(_KIND, {}, idempotency_key=_KIND, max_attempts=3)
    failures_before = _failure_count()

    finalized = _job_reached(repo, job["id"], status="failed")
    asyncio.run(_run_and_cancel(worker_loop(worker_id="test-worker", poll_interval_s=0.05), 0.5, until=finalized))

    row = repo.get(job["id"])
    assert row["status"] == "failed"
    assert "catalog returned no items" in row["error"]
    rows = _job_run_rows()
    assert len(rows) == 1
    assert rows[0]["result"] == "error:WalletCatalogSyncFailed"
    assert _failure_count() == failures_before + 1.0
    assert repo.enqueue(_KIND, {}, idempotency_key=_KIND)["deduped"] is False
