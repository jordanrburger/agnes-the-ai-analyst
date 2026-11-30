from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from tests.db_pg._parity_sweep_util import build_seeded_client


def _knowledge_row(client, token, tmp_path) -> dict:
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    status = {
        "seen_at": datetime.now(UTC).isoformat(),
        "rows": [{"name": "knowledge-packaging", "schedule": "every 15m"}],
    }
    (state / "scheduler_status.json").write_text(json.dumps(status))
    resp = client.get("/api/admin/scheduler/jobs", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    return next(r for r in resp.json()["rows"] if r["name"] == "knowledge-packaging")


def test_a_job_no_worker_claims_for_over_an_hour_is_the_rows_failure(tmp_path, monkeypatch, pg_engine):
    from src.repositories import jobs_repo

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    job = jobs_repo().enqueue("knowledge-packaging", {})
    assert _knowledge_row(client, token, tmp_path)["last_result"] is None

    due = datetime.now(UTC) - timedelta(hours=2)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET created_at = :due WHERE id = :id"), {"due": due, "id": job["id"]})
    row = _knowledge_row(client, token, tmp_path)

    assert row["last_result"]["state"] == "failed"
    assert row["last_result"]["source"] == "job"
    assert datetime.fromisoformat(row["last_result"]["at"]) == due
    assert row["last_failure"] == row["last_result"]
