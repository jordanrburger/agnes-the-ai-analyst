from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


class _Jobs:
    def __init__(self, queued_since: datetime) -> None:
        self.queued_since = queued_since

    def latest_finished_by_kind(self, kinds):
        last = {"id": "old", "status": "done", "error": None, "finished_at": NOW - timedelta(days=40), "result": {}}
        return {kind: {"last": last, "failed": None} for kind in kinds}

    def oldest_due_queued_by_kind(self, kinds):
        return {"knowledge-packaging": self.queued_since}


def _row(monkeypatch, tmp_path, queued_since: datetime) -> dict:
    from app.services import scheduler_jobs as sj

    status = {"seen_at": NOW.isoformat(), "rows": [{"name": "knowledge-packaging", "schedule": "every 15m"}]}
    (tmp_path / sj.STATUS_FILE).write_text(json.dumps(status))
    monkeypatch.setattr(sj, "_state_dir", lambda: tmp_path)
    monkeypatch.setattr(sj, "_open_problems", lambda user_id, kinds: {})
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: _Jobs(queued_since))
    return next(r for r in sj.scheduler_jobs(None, now=NOW)["rows"] if r["name"] == "knowledge-packaging")


def test_a_job_no_worker_claims_for_over_an_hour_reads_as_failed(monkeypatch, tmp_path):
    row = _row(monkeypatch, tmp_path, NOW - timedelta(hours=2))

    assert row["last_result"]["state"] == "failed"
    assert "no worker has picked it up" in row["last_result"]["error"]
    assert row["last_failure"] == row["last_result"]


def test_a_job_queued_minutes_ago_keeps_the_last_finished_result(monkeypatch, tmp_path):
    row = _row(monkeypatch, tmp_path, NOW - timedelta(minutes=10))

    assert row["last_result"]["state"] == "ok"
    assert row["last_failure"] is None
