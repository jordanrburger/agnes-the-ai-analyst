from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import duckdb
import pytest

from app.api import sync as sync_api
from connectors.keboola import size_probe
from src import disk_guard
from src.repositories import sync_state_repo, table_registry_repo
from src.scheduler import filter_due_tables

GIB = 2**30
NOW = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("free", "floor", "go"),
    [(10 * GIB, 10 * GIB, True), (10 * GIB - 1, 10 * GIB, False), (11 * GIB, 10 * GIB, True)],
)
def test_decide_goes_at_the_floor_and_waits_one_byte_below(free, floor, go):
    assert disk_guard.decide(free, floor) is go


@pytest.mark.parametrize(
    ("total", "floor_gib", "floor_pct", "expected"),
    [(100 * GIB, 2.0, 10.0, 10 * GIB), (10 * GIB, 2.0, 10.0, 2 * GIB), (100 * GIB, 0.5, 50.0, 50 * GIB)],
)
def test_floor_is_the_larger_of_size_and_share(total, floor_gib, floor_pct, expected):
    assert disk_guard.floor_bytes(total, floor_gib, floor_pct) == expected


@pytest.mark.parametrize(
    ("step", "max_wait", "expected"),
    [(0, 60, 5), (1, 60, 15), (2, 60, 60), (9, 60, 60), (2, 30, 30)],
)
def test_next_wait_follows_the_backoff_and_is_capped(step, max_wait, expected):
    assert disk_guard.next_wait(step, [5, 15, 60], max_wait) == expected


@pytest.mark.parametrize(
    ("row", "pending"),
    [
        (None, False),
        ({"status": "skipped", "wait_until": NOW + timedelta(minutes=5)}, True),
        ({"status": "skipped", "wait_until": (NOW + timedelta(minutes=5)).replace(tzinfo=None)}, True),
        ({"status": "skipped", "wait_until": NOW}, False),
        ({"status": "skipped", "wait_until": NOW - timedelta(minutes=1)}, False),
        ({"status": "ok", "wait_until": NOW + timedelta(minutes=5)}, False),
        ({"status": "skipped", "wait_until": None}, False),
    ],
)
def test_wait_is_pending_only_for_a_skipped_row_with_a_future_deadline(row, pending):
    assert disk_guard.wait_pending(row, NOW) is pending


LOW = disk_guard.LowDisk(free_bytes=GIB, floor_bytes=2 * GIB, backoff_minutes=(5, 15, 60), max_wait_minutes=60)
FIRST_WAIT = "2026-11-12T10:00:00+00:00"


@pytest.mark.parametrize(
    ("row", "step", "since", "minutes"),
    [
        (None, 0, NOW.isoformat(), 5),
        ({"status": "ok"}, 0, NOW.isoformat(), 5),
        (
            {"status": "skipped", "error": "waiting_for_disk: x", "wait_state": {"step": 0, "since": FIRST_WAIT}},
            1,
            FIRST_WAIT,
            15,
        ),
        (
            {
                "status": "skipped",
                "error": "waiting_for_disk: x",
                "wait_state": '{"step": 1, "since": "%s"}' % FIRST_WAIT,
            },
            2,
            FIRST_WAIT,
            60,
        ),
        ({"status": "skipped", "error": "waiting_for_disk: x", "wait_state": "not json"}, 0, NOW.isoformat(), 5),
    ],
)
def test_wait_record_steps_up_on_consecutive_waits_and_keeps_the_first_start(row, step, since, minutes):
    reason, until, wait_state = disk_guard.wait_record(row, LOW, NOW)
    assert reason.startswith("waiting_for_disk")
    assert until == NOW + timedelta(minutes=minutes)
    assert (wait_state["step"], wait_state["since"]) == (step, since)


def test_unreadable_disk_fails_open(monkeypatch, tmp_path):
    def broken(_path):
        raise OSError("no such device")

    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    monkeypatch.setattr(shutil, "disk_usage", broken)
    assert disk_guard.snapshot(tmp_path) is None
    assert disk_guard.begin_budget(tmp_path) is None


@pytest.mark.parametrize(
    ("source_type", "path", "storage", "last", "output", "scratch", "concurrent"),
    [
        ("keboola", disk_guard.PATH_EXTENSION, 8 * GIB, 2 * GIB, 8 * GIB, 16 * GIB, False),
        ("keboola", disk_guard.PATH_STORAGE_EXPORT, 0, 4 * GIB, 0, 0, False),
        ("keboola", disk_guard.PATH_STORAGE_EXPORT, None, 4 * GIB, 4 * GIB, 1 * GIB, False),
        ("keboola", disk_guard.PATH_LEGACY_DOWNLOAD, 1 * GIB, None, 1 * GIB, 4 * GIB, True),
        ("keboola", disk_guard.PATH_MATERIALIZE, 99 * GIB, 2 * GIB, 2 * GIB, 5 * GIB, False),
        ("bigquery", disk_guard.PATH_MATERIALIZE, None, 4 * GIB, 4 * GIB, 1 * GIB, False),
        ("bigquery", disk_guard.PATH_MATERIALIZE, None, None, 0, 0, False),
        ("keboola", disk_guard.PATH_EXTENSION, None, None, 0, 0, False),
        ("keboola", disk_guard.PATH_EXTENSION, 0, 0, 0, 0, False),
        ("keboola", None, 8 * GIB, 8 * GIB, 0, 0, False),
    ],
)
def test_need_is_keyed_by_the_path_a_table_takes_and_unknown_is_zero(
    source_type, path, storage, last, output, scratch, concurrent
):
    need = disk_guard.estimate_need_bytes(source_type, path, storage_size_bytes=storage, last_size_bytes=last)
    assert (need.output_bytes, need.scratch_bytes) == (output, scratch)
    assert need.concurrent is (concurrent and output > 0)


@pytest.mark.parametrize(
    ("last", "peak", "scratch"),
    [(2 * GIB, 9 * GIB, 9 * GIB), (2 * GIB, GIB // 4, GIB // 2), (None, 9 * GIB, 0)],
)
def test_a_measured_scratch_peak_only_raises_the_estimate(last, peak, scratch):
    need = disk_guard.estimate_need_bytes(
        "keboola", disk_guard.PATH_STORAGE_EXPORT, last_size_bytes=last, last_scratch_peak_bytes=peak
    )
    assert need.scratch_bytes == scratch


def _budget(free_gib, floor_gib=10):
    return disk_guard.DiskBudget(int(free_gib * GIB), floor_gib * GIB, (5,), 60)


def test_a_table_goes_at_the_headroom_and_waits_one_byte_above_it():
    fits = disk_guard.DiskNeed(output_bytes=10 * GIB)
    assert _budget(20).admit(fits) is None
    low = _budget(20).admit(disk_guard.DiskNeed(output_bytes=10 * GIB + 1))
    assert low.reason.startswith("waiting_for_disk") and "10.0 GiB" in low.reason
    assert _budget(20).admit(disk_guard.NO_NEED) is None
    assert _budget(9).admit(fits).reason.startswith("waiting_for_disk")


def test_tables_that_fit_alone_but_not_together_are_admitted_one_by_one():
    budget = _budget(26)
    assert budget.admit(disk_guard.DiskNeed(output_bytes=9 * GIB, scratch_bytes=2 * GIB)) is None
    assert budget.admit(disk_guard.DiskNeed(output_bytes=4 * GIB, scratch_bytes=1 * GIB)) is None
    low = budget.admit(disk_guard.DiskNeed(output_bytes=3 * GIB, scratch_bytes=1 * GIB))
    assert low.reason == "waiting_for_disk: needs 4.0 GiB, 1.0 GiB free above the floor"
    concurrent = disk_guard.DiskNeed(output_bytes=1 * GIB, scratch_bytes=1 * GIB, concurrent=True)
    assert budget.admit(concurrent) is not None


def _free_space(monkeypatch, free_gib):
    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    monkeypatch.setattr(disk_guard, "snapshot", lambda _p: disk_guard.DiskSnapshot(100 * GIB, int(free_gib * GIB)))


@pytest.fixture
def keboola_extract(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "token")
    table_registry_repo().register(
        id="orders",
        name="orders",
        source_type="keboola",
        bucket="in.c-crm",
        source_table="orders",
        query_mode="local",
        description="",
    )
    calls: list[list[str]] = []

    def extract(configs, env, errors, synced, merge=False, cancel_event=None, scratch_peaks=None):
        calls.append([c["name"] for c in configs])
        data = tmp_path / "extracts" / "keboola" / "data"
        data.mkdir(parents=True, exist_ok=True)
        (data / "orders.parquet").write_bytes(b"PAR1" + str(len(calls)).encode() * 8 + b"PAR1")
        db = tmp_path / "extracts" / "keboola" / "extract.duckdb"
        db.unlink(missing_ok=True)
        conn = duckdb.connect(str(db))
        conn.execute(
            "CREATE TABLE _meta (table_name VARCHAR, description VARCHAR, rows BIGINT, "
            "size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR)"
        )
        conn.execute("CREATE TABLE orders AS SELECT 1 AS x")
        conn.execute("INSERT INTO _meta VALUES ('orders', '', 1, 10, current_timestamp, 'local')")
        conn.close()
        synced.update(c["name"] for c in configs)

    monkeypatch.setattr(sync_api, "_invoke_keboola_extractor_subprocess", extract)
    monkeypatch.setattr(sync_api, "_resolve_keboola_credentials", lambda _conn_id: ("https://example.invalid", "token"))
    monkeypatch.setattr(size_probe, "table_sizes", lambda _url, _token: {"in.c-crm.orders": 6 * GIB})
    return calls


def test_low_disk_holds_the_table_until_space_returns(monkeypatch, keboola_extract):
    _free_space(monkeypatch, 50)
    sink: dict = {}
    assert sync_api._run_sync(result_sink=sink) is True
    assert keboola_extract == [["orders"]]
    first = sync_state_repo().get_table_state("orders")
    assert first["status"] == "ok"
    assert "waiting_for_disk" not in sink

    _free_space(monkeypatch, 1)
    sink = {}
    assert sync_api._run_sync(result_sink=sink) is True
    assert keboola_extract == [["orders"]]
    held = sync_state_repo().get_table_state("orders")
    assert held["status"] == "skipped"
    assert held["error"].startswith("waiting_for_disk: 1.0 GiB free, floor 10.0 GiB")
    assert held["hash"] == first["hash"]
    assert sink["waiting_for_disk"] == ["orders"]

    _free_space(monkeypatch, 50)
    sink = {}
    assert sync_api._run_sync(result_sink=sink) is True
    assert keboola_extract == [["orders"], ["orders"]]
    released = sync_state_repo().get_table_state("orders")
    assert released["status"] == "ok"
    assert released["hash"] != first["hash"]
    assert "waiting_for_disk" not in sink


def test_a_table_larger_than_the_space_above_the_floor_waits_and_a_failed_probe_falls_back_to_the_floor(
    monkeypatch, keboola_extract
):
    _free_space(monkeypatch, 25)
    sink: dict = {}
    assert sync_api._run_sync(result_sink=sink) is True
    assert keboola_extract == []
    held = sync_state_repo().get_table_state("orders")
    assert held["status"] == "skipped"
    assert held["error"].startswith("waiting_for_disk") and "18.0 GiB" in held["error"]
    assert sink["waiting_for_disk"] == ["orders"]

    monkeypatch.setattr(size_probe, "table_sizes", lambda _url, _token: {})
    sink = {}
    assert sync_api._run_sync(result_sink=sink) is True
    assert keboola_extract == [["orders"]]
    assert sync_state_repo().get_table_state("orders")["status"] == "ok"


def test_size_probe_fails_soft_and_reads_data_size_bytes(monkeypatch):
    class Broken:
        def __init__(self, **_kw):
            pass

        def list_tables(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(size_probe, "KeboolaStorageClient", Broken)
    assert size_probe.table_sizes("https://example.invalid", "token") == {}

    class Listing(Broken):
        def list_tables(self):
            return [
                {"id": "in.c-crm.orders", "dataSizeBytes": 12},
                {"id": "in.c-crm.empty", "dataSizeBytes": 0},
                {"id": "in.c-crm.unknown"},
            ]

    monkeypatch.setattr(size_probe, "KeboolaStorageClient", Listing)
    assert size_probe.table_sizes("https://example.invalid", "token") == {"in.c-crm.orders": 12, "in.c-crm.empty": 0}
    assert size_probe.full_table_id({"id": "in.c-crm.orders", "name": "orders"}) == "in.c-crm.orders"
    assert size_probe.full_table_id({"bucket": "in.c-crm", "source_table": "orders", "name": "o"}) == "in.c-crm.orders"
    assert size_probe.full_table_id({"bucket": "in.c-crm", "source_table": "in.c-crm.orders"}) == "in.c-crm.orders"


def test_materialized_pass_waits_on_a_low_disk_and_an_explicit_trigger_still_checks_the_floor(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    table_registry_repo().register(
        id="web_sessions",
        name="web_sessions",
        source_type="bigquery",
        query_mode="materialized",
        source_query="SELECT 1",
        description="",
    )
    monkeypatch.setattr(
        sync_api,
        "_materialize_table",
        lambda **_kw: {"rows": 1, "size_bytes": 10, "hash": "abc", "query_mode": "materialized"},
    )

    _free_space(monkeypatch, 1)
    low = sync_api._run_materialized_pass(MagicMock(), MagicMock())
    assert low["materialized"] == []
    assert low["waiting_for_disk"] == ["web_sessions"]
    assert sync_state_repo().get_table_state("web_sessions")["status"] == "skipped"

    explicit = sync_api._run_materialized_pass(MagicMock(), MagicMock(), tables=["web_sessions"])
    assert explicit["waiting_for_disk"] == ["web_sessions"]

    _free_space(monkeypatch, 50)
    roomy = sync_api._run_materialized_pass(MagicMock(), MagicMock())
    assert roomy["materialized"] == ["web_sessions"]
    assert sync_state_repo().get_table_state("web_sessions")["status"] == "ok"


@pytest.mark.parametrize(
    ("export", "row", "path"),
    [
        (True, {}, disk_guard.PATH_STORAGE_EXPORT),
        (False, {}, disk_guard.PATH_EXTENSION),
        (False, {"where_filters": [{"column": "a"}]}, disk_guard.PATH_LEGACY_DOWNLOAD),
        (True, {"sync_strategy": "incremental"}, None),
        (False, {"sync_strategy": "partitioned"}, None),
    ],
)
def test_the_path_a_keboola_table_takes_follows_the_export_switch_filters_and_strategy(monkeypatch, export, row, path):
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name, *a, **kw: export if name == "keboola_export_full_refresh" else False
    )
    assert sync_api._keboola_local_path(row) == path


def test_concurrent_scratch_adds_up_and_the_tighter_disk_decides(monkeypatch):
    need = disk_guard.DiskNeed(output_bytes=GIB, scratch_bytes=5 * GIB, concurrent=True)
    budget = _budget(20)
    assert budget.admit(need) is None
    assert budget.admit(need) is not None

    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    monkeypatch.setattr(disk_guard, "_watched_paths", lambda _data, _temp: ["data", "scratch"])
    free = {"data": 50, "scratch": 12}
    monkeypatch.setattr(disk_guard, "snapshot", lambda path: disk_guard.DiskSnapshot(100 * GIB, free[path] * GIB))
    assert disk_guard.begin_budget("data", "scratch").headroom_bytes == 2 * GIB


def test_materialized_pass_estimates_from_the_size_of_the_last_run(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    table_registry_repo().register(
        id="web_sessions",
        name="web_sessions",
        source_type="bigquery",
        query_mode="materialized",
        source_query="SELECT 1",
        description="",
    )
    sync_state_repo().update_sync(
        table_id="web_sessions", rows=1, file_size_bytes=8 * GIB, hash="h", bump_last_sync=False
    )
    monkeypatch.setattr(
        sync_api,
        "_materialize_table",
        lambda **_kw: {"rows": 1, "size_bytes": 10, "hash": "abc", "query_mode": "materialized"},
    )

    _free_space(monkeypatch, 15)
    tight = sync_api._run_materialized_pass(MagicMock(), MagicMock())
    assert tight["waiting_for_disk"] == ["web_sessions"]
    assert tight["materialized"] == []

    _free_space(monkeypatch, 30)
    roomy = sync_api._run_materialized_pass(MagicMock(), MagicMock(), tables=["web_sessions"])
    assert roomy["materialized"] == ["web_sessions"]


def test_wait_timer_holds_a_table_back_only_while_the_switch_is_on(monkeypatch):
    until = NOW + timedelta(minutes=10)
    table = {"id": "orders", "name": "orders"}
    rows = {"orders": {"table_id": "orders", "status": "skipped", "wait_until": until}}

    class State:
        def get_table_state(self, table_id):
            return rows.get(table_id)

    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    assert filter_due_tables([table], State(), now=NOW) == []
    assert filter_due_tables([table], State(), now=until + timedelta(seconds=1)) == [table]
    rows["orders"]["status"] = "ok"
    assert filter_due_tables([table], State(), now=NOW) == [table]

    rows["orders"]["status"] = "skipped"
    monkeypatch.setattr(disk_guard, "enabled", lambda: False)
    assert filter_due_tables([table], State(), now=NOW) == [table]


def test_a_waiting_table_past_its_deadline_is_due_whatever_its_schedule_says(monkeypatch):
    table = {"id": "orders", "name": "orders", "sync_schedule": "daily 03:00"}
    rows = {
        "orders": {
            "table_id": "orders",
            "status": "skipped",
            "error": "waiting_for_disk: 1.0 GiB free, floor 2.0 GiB",
            "last_sync": NOW - timedelta(hours=1),
            "wait_until": NOW - timedelta(minutes=1),
        }
    }

    class State:
        def get_table_state(self, table_id):
            return rows.get(table_id)

    monkeypatch.setattr(disk_guard, "enabled", lambda: True)
    assert filter_due_tables([table], State(), now=NOW) == [table]

    rows["orders"]["status"] = "ok"
    assert filter_due_tables([table], State(), now=NOW) == []


def _waiting(table_id, alerted_hours_ago=None):
    wait_state = {"step": 0, "since": FIRST_WAIT}
    if alerted_hours_ago is not None:
        wait_state["alerted_at"] = (NOW - timedelta(hours=alerted_hours_ago)).isoformat()
    return {
        "table_id": table_id,
        "status": "skipped",
        "error": "waiting_for_disk: 1.4 GiB free, floor 2.0 GiB",
        "wait_state": wait_state,
    }


@pytest.mark.parametrize(
    ("rows", "process_last", "due"),
    [
        ([], None, False),
        ([_waiting("a")], None, True),
        ([_waiting("a", 1)], None, False),
        ([_waiting("a", 25)], None, True),
        ([_waiting("a", 1), _waiting("b")], None, False),
        ([_waiting("a"), _waiting("b")], NOW - timedelta(hours=1), False),
        ([_waiting("a"), _waiting("b")], NOW - timedelta(hours=24), True),
    ],
)
def test_alert_is_sent_for_the_first_wait_and_then_once_per_reminder_interval(rows, process_last, due):
    assert disk_guard.alert_due(rows, NOW, 24, process_last) is due


def test_alert_text_counts_the_waiting_tables_and_gives_the_reason():
    title, body = disk_guard.alert_text([_waiting(name) for name in "cab"], reminder=False)
    assert "3" in title and "1.4 GiB" in title
    assert body.index("a") < body.index("b") < body.index("c")
    assert (
        disk_guard.alert_text([_waiting("a")], reminder=True)[0]
        != disk_guard.alert_text([_waiting("a")], reminder=False)[0]
    )


def test_one_alert_per_instance_a_reminder_after_the_interval_and_audit_on_wait_and_release(
    monkeypatch, keboola_extract
):
    from app.services import disk_guard_alert, sync_notifier
    from src.repositories import audit_repo

    webhooks: list[str] = []
    inbox: list[tuple[str, dict]] = []
    reopens: list[bool] = []
    resolved: list[str] = []
    monkeypatch.setattr(disk_guard_alert, "_last_alert_at", None)
    monkeypatch.setattr("app.notifications.resolve_notifications", lambda key, note: resolved.append(key))
    monkeypatch.setattr(sync_notifier, "_alert_webhook_url", lambda: "https://hooks.example.com/x")
    monkeypatch.setattr(
        "services.telegram_bot.sender.post_webhook", lambda url, payload: webhooks.append(payload["text"])
    )
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": "admin-1"}, {"id": "admin-2"}])
    monkeypatch.setattr(
        sync_notifier,
        "publish_notification",
        lambda user, payload, **kw: (inbox.append((user, payload)), reopens.append(kw.get("reopen")))[0],
    )

    _free_space(monkeypatch, 50)
    assert sync_api._run_sync() is True
    assert webhooks == []

    _free_space(monkeypatch, 1)
    for _ in range(3):
        assert sync_api._run_sync() is True
    assert len(webhooks) == 1
    assert "orders" in webhooks[0]
    assert [user for user, _ in inbox] == ["admin-1", "admin-2"]
    assert {payload["event_key"] for _, payload in inbox} == {"disk_guard:waiting"}
    assert set(reopens) == {True}
    assert resolved == []

    monkeypatch.setattr(disk_guard_alert, "_last_alert_at", datetime.now(UTC) - timedelta(hours=25))
    assert sync_api._run_sync() is True
    assert len(webhooks) == 2 and webhooks[1] != webhooks[0]

    _free_space(monkeypatch, 50)
    assert sync_api._run_sync() is True
    audit = audit_repo()
    waiting = audit.query(action="job.waiting_for_disk")[0]
    cleared = audit.query(action="job.disk_wait_cleared")[0]
    assert [row["resource"] for row in waiting] == ["table:orders"]
    assert [row["resource"] for row in cleared] == ["table:orders"]
    assert len(webhooks) == 2
    assert resolved == ["disk_guard:waiting"]

    _free_space(monkeypatch, 1)
    assert sync_api._run_sync() is True
    assert len(webhooks) == 3 and webhooks[2] != webhooks[1]


def test_nothing_is_sent_or_audited_while_the_switch_is_off(monkeypatch):
    from app.services import disk_guard_alert, sync_notifier

    sent: list[str] = []
    monkeypatch.setattr(disk_guard, "enabled", lambda: False)
    monkeypatch.setattr(sync_notifier, "notify_disk_waiting", lambda title, body: sent.append(title))
    assert disk_guard_alert.waiting_before_pass() is None
    disk_guard_alert.after_pass(None)
    assert sent == []
