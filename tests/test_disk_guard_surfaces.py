from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from app.api.admin import _read_registry
from cli.commands.diagnose import DISK_LOW_ACTION
from cli.main import app
from src import disk_guard
from src.repositories import sync_state_repo, table_registry_repo, use_pg
from tests._cli import CliRunner

GIB = 2**30
TOTAL = 100 * GIB
FLOOR = 10 * GIB
WAIT_UNTIL = datetime(2026, 11, 12, 13, 30, tzinfo=UTC)
runner = CliRunner()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _disk(monkeypatch, free_bytes):
    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    monkeypatch.setattr(
        disk_guard,
        "snapshot",
        lambda _p: None if free_bytes is None else disk_guard.DiskSnapshot(TOTAL, free_bytes, TOTAL - free_bytes),
    )


def _wait_rows(count):
    for index in range(count):
        sync_state_repo().set_skipped(f"waiting_{index}", "waiting_for_disk: 1.0 GiB free, floor 10.0 GiB")


@pytest.mark.parametrize("waiting", [0, 2])
@pytest.mark.parametrize(
    ("free_bytes", "disk_status"),
    [(50 * GIB, "ok"), (2 * FLOOR, "ok"), (2 * FLOOR - 1, "warning"), (FLOOR, "warning"), (FLOOR - 1, "error")],
)
def test_health_disk_grades_free_space_against_the_floor_and_waiting_tables(
    seeded_app, monkeypatch, free_bytes, disk_status, waiting
):
    _disk(monkeypatch, free_bytes)
    _wait_rows(waiting)
    response = seeded_app["client"].get("/api/health/detailed", headers=_auth(seeded_app["admin_token"]))
    assert response.status_code == 200
    disk = response.json()["services"]["disk"]
    expected = "warning" if disk_status == "ok" and waiting else disk_status
    assert disk["status"] == expected
    assert disk["free_bytes"] == free_bytes
    assert disk["total_bytes"] == TOTAL
    assert disk["floor_bytes"] == FLOOR
    assert disk["waiting_tables"] == waiting
    assert disk["detail"]
    assert disk["audience"] == "operator"
    assert response.json()["status"] == "healthy"


def test_switch_off_leaves_health_and_support_bundle_as_before(seeded_app, monkeypatch):
    from app.services.support_bundle import _collect_disk

    _disk(monkeypatch, 5 * GIB)
    monkeypatch.setattr(disk_guard, "enabled", lambda: False)
    response = seeded_app["client"].get("/api/health/detailed", headers=_auth(seeded_app["admin_token"]))
    assert "disk" not in response.json()["services"]
    monkeypatch.setattr("shutil.disk_usage", lambda _p: shutil._ntuple_diskusage(TOTAL, TOTAL - 4 * GIB, 4 * GIB))
    section = _collect_disk()
    assert section["status"] == "warning"
    assert "floor_bytes" not in section


def test_health_disk_unreadable_reports_unknown_without_failing(seeded_app, monkeypatch):
    _disk(monkeypatch, None)
    response = seeded_app["client"].get("/api/health/detailed", headers=_auth(seeded_app["admin_token"]))
    assert response.status_code == 200
    disk = response.json()["services"]["disk"]
    assert disk["status"] == "unknown"
    assert disk["free_bytes"] is None
    assert disk["detail"]


def test_health_disk_is_redacted_for_an_analyst(seeded_app, monkeypatch):
    _disk(monkeypatch, 5 * GIB)
    disk = (
        seeded_app["client"]
        .get("/api/health/detailed", headers=_auth(seeded_app["analyst_token"]))
        .json()["services"]["disk"]
    )
    assert disk == {"status": "error", "audience": "operator"}


def test_support_bundle_disk_unreadable_reports_unknown_like_health(monkeypatch):
    from app.services.support_bundle import _collect_disk

    _disk(monkeypatch, None)
    assert _collect_disk()["status"] == "unknown"


@pytest.mark.parametrize(
    ("free_bytes", "status"),
    [(50 * GIB, "ok"), (15 * GIB, "warning")],
)
def test_support_bundle_disk_grades_like_the_health_check(monkeypatch, free_bytes, status):
    from app.services.support_bundle import _collect_disk

    _disk(monkeypatch, free_bytes)
    section = _collect_disk()
    assert section["status"] == status
    assert section["floor_bytes"] == FLOOR


def test_registry_rows_report_when_a_waiting_table_is_retried(seeded_app):
    registry = table_registry_repo()
    for table_id in ("tbl-waiting", "tbl-skipped", "tbl-ok", "tbl-pending"):
        registry.register(id=table_id, name=table_id, source_type="keboola", query_mode="local")
    state = sync_state_repo()
    state.set_skipped(
        "tbl-waiting",
        "waiting_for_disk: 1.0 GiB free, floor 10.0 GiB",
        wait_until=WAIT_UNTIL,
        wait_state={"step": 0, "since": WAIT_UNTIL.isoformat(), "kind": "transient"},
    )
    state.set_skipped("tbl-skipped", "source_filter")
    state.update_sync(table_id="tbl-ok", rows=1, file_size_bytes=1, hash="h")

    rows = {t["id"]: t for t in _read_registry()["tables"]}
    assert rows["tbl-waiting"]["last_sync_wait_until"] == (WAIT_UNTIL.isoformat() if use_pg() else None)
    for table_id in ("tbl-skipped", "tbl-ok", "tbl-pending"):
        assert rows[table_id]["last_sync_wait_until"] is None

    response = seeded_app["client"].get("/api/admin/registry", headers=_auth(seeded_app["admin_token"]))
    over_http = {t["id"]: t for t in response.json()["tables"]}
    assert all("last_sync_wait_until" in over_http[table_id] for table_id in rows)


def _resp(json_data):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_data
    r.text = json.dumps(json_data)
    r.elapsed.total_seconds.return_value = 0.01
    return r


def test_list_tables_prints_the_wait_deadline_only_for_a_waiting_row():
    payload = {
        "count": 2,
        "tables": [
            {
                "name": "orders",
                "last_sync_status": "skipped",
                "last_sync_error": "waiting_for_disk: 1.0 GiB free, floor 10.0 GiB",
                "last_sync_wait_until": "2026-11-12T13:30:00+00:00",
            },
            {"name": "events", "last_sync_status": "ok", "last_sync_wait_until": None},
        ],
    }
    with patch("cli.commands.admin.api_get", return_value=_resp(payload)):
        result = runner.invoke(app, ["admin", "list-tables"])
    assert result.exit_code == 0, result.output
    assert result.output.count("waiting for disk until") == 1
    assert "waiting for disk until 2026-11-12T13:30:00+00:00" in result.output


@pytest.mark.parametrize(
    ("job_result", "shown"),
    [
        ({"waiting_for_disk": ["orders", "events"]}, True),
        ({"synced_tables": ["orders"]}, False),
        ("withheld", False),
        (None, False),
    ],
)
def test_jobs_show_lists_tables_waiting_for_disk(job_result, shown):
    payload = {} if job_result is None else {"result": job_result}
    job = {"id": "job1", "kind": "data-refresh", "status": "done", "attempts": 1, "max_attempts": 3, "payload": payload}
    with patch("cli.commands.admin_jobs.api_get", return_value=_resp({"job": job})):
        result = runner.invoke(app, ["admin", "jobs", "show", "job1"])
    assert result.exit_code == 0, result.output
    assert ("waiting for disk: orders, events" in result.output) is shown


DISK_WARNING = {
    "status": "ok",
    "services": {"disk": {"status": "warning", "detail": "15.0 GiB free of 100.0 GiB, floor 10.0 GiB"}},
}


@pytest.mark.parametrize("command", [["diagnose"], ["diagnose", "system"]])
@pytest.mark.parametrize("disk_status", ["ok", "warning", "error"])
def test_diagnose_renders_the_disk_line_and_suggests_freeing_space(command, disk_status):
    health = {"status": "ok", "services": {"disk": {**DISK_WARNING["services"]["disk"], "status": disk_status}}}
    with patch("cli.commands.diagnose.api_get", return_value=_resp(health)):
        result = runner.invoke(app, command)
    assert result.exit_code == 0, result.output
    assert "Overall: unhealthy" not in result.output
    assert "Overall: degraded" not in result.output
    assert "disk" in result.output
    assert "15.0 GiB free" in result.output
    assert (DISK_LOW_ACTION in result.output) is (disk_status != "ok")
