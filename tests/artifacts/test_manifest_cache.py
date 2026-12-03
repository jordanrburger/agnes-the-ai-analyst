from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any

import pytest

from src.artifacts import live_data, manifest_cache
from src.artifacts.errors import ArtifactError
from src.artifacts.live_data import LiveDataService
from src.artifacts.queries import Query
from tests.artifacts.fakes import FakeObjectStore

QUERIES = {
    "schema": 1,
    "queries": [
        {"name": "revenue", "sql": "SELECT 1 AS n FROM orders"},
        {
            "name": "by_day",
            "sql": "SELECT n FROM orders WHERE day >= $since",
            "parameters": [{"name": "since", "type": "date", "default": "2026-01-01", "min": "2020-01-01"}],
        },
    ],
}

ROWS = [
    {"id": "orders", "name": "orders", "query_mode": "local"},
    {
        "id": "web_sessions",
        "name": "web_sessions",
        "source_type": "bigquery",
        "query_mode": "remote",
        "bucket": "analytics",
        "source_table": "sessions",
    },
]


class Versions:
    def __init__(self) -> None:
        self.versions: dict[tuple[str, int], dict] = {}

    def get_version(self, artifact_id: str, number: int) -> dict | None:
        return self.versions.get((artifact_id, number))


class Catalog:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = [dict(row) for row in rows]
        self.reads = 0
        self.fail: Exception | None = None
        self.on_read: Callable[[], None] | None = None

    def list_all(self) -> list[dict]:
        self.reads += 1
        hook, self.on_read = self.on_read, None
        if hook is not None:
            hook()
        if self.fail is not None:
            raise self.fail
        return [dict(row) for row in self.rows]


class Validations:
    def __init__(self) -> None:
        self.count = 0
        self.gate: threading.Event | None = None
        self.second_gate: threading.Event | None = None
        self.started = threading.Event()
        self.second_started = threading.Event()
        self.raise_once: Exception | None = None
        self.planned: dict[int, Any] = {}
        self.running_seen: list[int] = []
        self.real = live_data.validate_manifest

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.count += 1
        number = self.count
        self.running_seen.append(manifest_cache.in_flight())
        (self.started if number == 1 else self.second_started).set()
        hold = self.gate if number == 1 else self.second_gate if number == 2 else None
        if hold is not None:
            assert hold.wait(10)
        if self.raise_once is not None:
            error, self.raise_once = self.raise_once, None
            raise error
        if number in self.planned:
            outcome = self.planned[number]
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return self.real(*args, **kwargs)


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == manifest_cache.SWITCH else real(name)
    )
    return state


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr(manifest_cache, "_clock", lambda: now["t"])
    return now


@pytest.fixture
def validations(monkeypatch):
    counter = Validations()
    monkeypatch.setattr(live_data, "validate_manifest", counter)
    return counter


@pytest.fixture(autouse=True)
def _empty_cache():
    manifest_cache.clear()
    yield
    manifest_cache.clear()


def _service(queries: dict = QUERIES, rows: list[dict] = ROWS) -> LiveDataService:
    store = FakeObjectStore()
    versions = Versions()
    for number in (1, 2):
        key = f"artifacts/a1/v{number}/queries.json"
        store.objects[key] = json.dumps(queries).encode()
        versions.versions[("a1", number)] = {"queries_key": key}
    return LiveDataService(
        repo=versions,
        data_repo=None,
        store=store,
        runner=None,
        cache=None,
        limits={},
        catalog_repo=Catalog(rows),
    )


ARTIFACT = {"id": "a1", "head_version": 1, "remote_allowed": False}


def _open_concurrently(live: LiveDataService, count: int, validations: Validations, monkeypatch) -> tuple[list, list]:
    validations.gate = threading.Event()
    entered = threading.Semaphore(0)
    for name in ("_own", "_await"):
        real = getattr(manifest_cache, name)

        def counted(*args: Any, real: Callable[..., Any] = real, **kwargs: Any) -> Any:
            entered.release()
            return real(*args, **kwargs)

        monkeypatch.setattr(manifest_cache, name, counted)
    outcomes: list[Any] = []

    def open_once() -> None:
        try:
            outcomes.append(live.manifest(ARTIFACT).names)
        except Exception as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=open_once, daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    for _ in threads:
        assert entered.acquire(timeout=10)
    assert validations.started.wait(10)
    validations.gate.set()
    for thread in threads:
        thread.join(10)
    return outcomes, [thread for thread in threads if thread.is_alive()]


NAMES = ["revenue", "by_day"]
REVENUE = Query(name="revenue", sql="SELECT 1 AS n FROM orders", description=None, max_rows=None)


@pytest.mark.parametrize("on", [True, False], ids=["switch_on", "switch_off"])
def test_r7_a_version_is_validated_once_only_with_the_switch_on(switch, clock, validations, on):
    switch["on"] = on
    live = _service()
    first = live.manifest(ARTIFACT)
    second = live.manifest(ARTIFACT)
    assert first == second and first.names == NAMES
    assert validations.count == (1 if on else 2)
    assert live._catalog.reads == (1 if on else 2)


def test_r10_a_new_head_version_is_validated_again(switch, clock, validations):
    live = _service()
    live.manifest(ARTIFACT)
    live.manifest({**ARTIFACT, "head_version": 2})
    live.manifest({**ARTIFACT, "head_version": 2})
    assert validations.count == 2


@pytest.mark.parametrize(
    "change", [{"name": "renamed_sessions"}, {"source_table": "sessions_v2"}], ids=["rename", "repoint"]
)
def test_r2_a_renamed_or_repointed_remote_row_changes_the_key(switch, clock, validations, change):
    live = _service()
    live.manifest(ARTIFACT)
    live._catalog.rows[1].update(change)
    live.manifest(ARTIFACT)
    assert validations.count == 1
    clock["t"] += manifest_cache.FINGERPRINT_TTL_S + 1
    live.manifest(ARTIFACT)
    assert validations.count == 2


@pytest.mark.parametrize("setting", ["sql_bytes", "parameter_cap"])
def test_r3_a_live_validation_setting_change_makes_a_new_key(switch, clock, validations, monkeypatch, setting):
    from src import sql_length
    from src.artifacts import reader_params

    live = _service()
    live.manifest(ARTIFACT)
    if setting == "sql_bytes":
        monkeypatch.setattr(sql_length, "max_sql_bytes", lambda: 12345)
    else:
        monkeypatch.setattr(reader_params, "declared_cap", lambda: 3)
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == 2


@pytest.mark.parametrize("busy", [0, 64], ids=["idle", "many_other_validations"])
def test_r4_concurrent_first_opens_validate_once(switch, clock, validations, monkeypatch, busy):
    manifest_cache._flights.update({("other", index): manifest_cache._Flight() for index in range(busy)})
    live = _service()
    outcomes, alive = _open_concurrently(live, 8, validations, monkeypatch)
    assert alive == []
    assert outcomes == [NAMES] * 8
    assert validations.count == 1


def test_r5_a_failed_validation_reaches_the_waiters_and_is_not_kept(switch, clock, validations, monkeypatch):
    live = _service()
    validations.raise_once = ArtifactError("invalid_queries", 422, "boom")
    outcomes, alive = _open_concurrently(live, 4, validations, monkeypatch)
    assert alive == []
    assert validations.count == 1
    assert any(isinstance(outcome, ArtifactError) and outcome.message == "boom" for outcome in outcomes)
    assert live.manifest(ARTIFACT).names == NAMES
    assert validations.count == 2


def test_a_manifest_that_cannot_be_copied_is_served_and_never_strands_a_waiter(
    switch, clock, validations, monkeypatch, request
):
    import sys

    limit = sys.getrecursionlimit()
    request.addfinalizer(lambda: sys.setrecursionlimit(limit))
    sys.setrecursionlimit(1000)
    live = _service()
    deep = '{"d":' * 700 + "1" + "}" * 700
    document = json.dumps(QUERIES).replace('"min": "2020-01-01"', '"min": "2020-01-01", "extra": ' + deep)
    for key in list(live.store.objects):
        live.store.objects[key] = document.encode()
    outcomes, alive = _open_concurrently(live, 3, validations, monkeypatch)
    assert alive == []
    assert outcomes == [NAMES] * 3
    assert manifest_cache.in_flight() == 0
    assert live.manifest(ARTIFACT).names == NAMES
    assert validations.count == 4


@pytest.mark.parametrize("stalled_outcome", ["fails", "succeeds"])
def test_a_stalled_owner_finishing_after_a_takeover_changes_nothing_for_the_new_flight(
    switch, clock, validations, monkeypatch, stalled_outcome
):
    from src.artifacts.queries import parse_manifest

    monkeypatch.setattr(manifest_cache, "FLIGHT_WAIT_S", 0.2)
    validations.planned[1] = (
        ArtifactError("invalid_queries", 422, "stale failure")
        if stalled_outcome == "fails"
        else parse_manifest({"schema": 1, "queries": [{"name": "stale", "sql": "SELECT 1"}]})
    )
    validations.gate = threading.Event()
    validations.second_gate = threading.Event()
    live = _service()
    results: dict[str, Any] = {}

    def open_as(name: str) -> None:
        try:
            results[name] = live.manifest(ARTIFACT).names
        except ArtifactError as exc:
            results[name] = exc.message

    stalled = threading.Thread(target=open_as, args=("stalled",), daemon=True)
    stalled.start()
    assert validations.started.wait(10)
    waiter = threading.Thread(target=open_as, args=("waiter",), daemon=True)
    waiter.start()
    assert validations.second_started.wait(10)
    newcomer = threading.Thread(target=open_as, args=("newcomer",), daemon=True)
    newcomer.start()
    newcomer.join(10)
    assert results == {"newcomer": NAMES}
    assert manifest_cache.in_flight() == 2
    validations.gate.set()
    stalled.join(10)
    assert manifest_cache.in_flight() == 1
    assert live.manifest(ARTIFACT).names == NAMES
    validations.second_gate.set()
    waiter.join(10)
    assert results == {
        "stalled": "stale failure" if stalled_outcome == "fails" else ["stale"],
        "waiter": NAMES,
        "newcomer": NAMES,
    }
    assert live.manifest(ARTIFACT).names == NAMES
    assert validations.count == 3
    assert manifest_cache.in_flight() == 0


def test_a_waiter_woken_without_an_outcome_returns_within_its_reentry_budget(switch, clock, validations, monkeypatch):
    live = _service()
    keys: list[Any] = []
    real_lookup = manifest_cache.lookup

    def recording(key: Any, *args: Any, **kwargs: Any) -> Any:
        keys.append(key)
        return real_lookup(key, *args, **kwargs)

    monkeypatch.setattr(manifest_cache, "lookup", recording)
    live.manifest(ARTIFACT)
    manifest_cache.clear()
    rivals: list[Any] = []

    def rival_wins(key: Any) -> None:
        rival = manifest_cache._Flight()
        rival.done.set()
        with manifest_cache._lock:
            manifest_cache._flights[key] = rival
        rivals.append(rival)

    real_await = manifest_cache._await

    def starving(key: Any, flight: Any, timeout: float) -> Any:
        served = real_await(key, flight, timeout)
        if served is None and len(rivals) < 50:
            rival_wins(key)
        return served

    monkeypatch.setattr(manifest_cache, "_await", starving)
    rival_wins(keys[0])
    answered: list[Any] = []
    caller = threading.Thread(target=lambda: answered.append(live.manifest(ARTIFACT).names), daemon=True)
    caller.start()
    caller.join(10)
    assert not caller.is_alive() and answered == [NAMES]
    assert len(rivals) == manifest_cache.MAX_REENTRIES + 2
    assert validations.count == 2
    assert manifest_cache.in_flight() == 0


def test_a_failed_cache_insert_retires_the_flight_and_counts_every_validation(switch, clock, validations, monkeypatch):
    from cachetools import LRUCache

    class Refusing(LRUCache):
        def __setitem__(self, key: Any, value: Any) -> None:
            raise ValueError("full")

    monkeypatch.setattr(manifest_cache, "_entries", Refusing(maxsize=4))
    live = _service()
    outcomes, alive = _open_concurrently(live, 3, validations, monkeypatch)
    assert alive == []
    assert outcomes == [NAMES] * 3
    assert validations.count == 3
    assert all(running >= 1 for running in validations.running_seen)
    assert manifest_cache.in_flight() == 0 and manifest_cache._flights == {}


def test_r6_a_caller_mutating_its_manifest_does_not_reach_the_next_caller(switch, clock, validations):
    live = _service()
    owned = live.manifest(ARTIFACT)
    owned.queries[1].parameters[0]["default"] = "1999-01-01"
    served = live.manifest(ARTIFACT)
    served.queries[1].parameters[0]["name"] = "tampered"
    again = live.manifest(ARTIFACT)
    assert again.queries[1].parameters[0] == QUERIES["queries"][1]["parameters"][0]
    assert validations.count == 1


@pytest.mark.parametrize("seen", [True, False], ids=["off_seen", "off_unseen"])
def test_r8_turning_the_switch_off_and_on_starts_from_an_empty_cache(switch, clock, validations, seen):
    from app.instance_config import reset_cache

    live = _service()
    live.manifest(ARTIFACT)
    if seen:
        switch["on"] = False
        live.manifest(ARTIFACT)
        switch["on"] = True
    else:
        reset_cache()
        reset_cache()
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == (3 if seen else 2)


def test_r8_a_validation_admitted_before_a_transition_is_not_kept(switch, clock, validations):
    live = _service()

    def toggle() -> None:
        switch["on"] = False
        manifest_cache.admit()
        switch["on"] = True
        manifest_cache.admit()

    live._catalog.on_read = toggle
    for _ in range(3):
        assert live.manifest(ARTIFACT).names == NAMES
    assert validations.count == 2


def test_r9_two_backing_stores_in_one_process_do_not_share_entries(switch, clock, validations):
    one = _service()
    other = _service(queries={"schema": 1, "queries": [{"name": "other", "sql": "SELECT 2 AS n FROM orders"}]})
    assert one.manifest(ARTIFACT).names == NAMES
    assert other.manifest(ARTIFACT).names == ["other"]
    assert one.manifest(ARTIFACT).names == NAMES
    assert validations.count == 2


@pytest.mark.parametrize("on", [True, False], ids=["switch_on", "switch_off"])
def test_r11_a_catalog_read_failure_raises_what_validation_raises_and_keeps_nothing(switch, clock, validations, on):
    switch["on"] = on
    live = _service()
    live._catalog.fail = RuntimeError("registry down")
    with pytest.raises(RuntimeError, match="registry down"):
        live.manifest(ARTIFACT)
    assert validations.running_seen == [1 if on else 0]
    live._catalog.fail = None
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == (2 if on else 3)


def test_failed_validations_and_misses_are_recorded(switch, clock, validations, monkeypatch):
    phases: list[str] = []
    monkeypatch.setattr(manifest_cache, "_record", lambda phase, started: phases.append(phase))
    live = _service()
    validations.raise_once = ArtifactError("invalid_queries", 422, "boom")
    with pytest.raises(ArtifactError):
        live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert phases == [
        "manifest_validate_failed",
        "manifest_validate",
        "manifest_cache_miss",
        "manifest_validate",
        "manifest_cache_miss",
        "manifest_cache_hit",
    ]


def test_r1_a_refresh_batch_checks_its_queries_against_one_catalog_read(switch, clock, validations):
    live = _service()
    with live.remote_gate_batch():
        for _ in range(5):
            live.assert_remote_at_run(ARTIFACT, REVENUE, REVENUE.sql, [])
    assert live._catalog.reads == 1
    live._catalog.rows[0]["query_mode"] = "remote"
    with live.remote_gate_batch(), pytest.raises(ArtifactError) as refused:
        live.assert_remote_at_run(ARTIFACT, REVENUE, REVENUE.sql, [])
    assert refused.value.code == "invalid_queries"
    assert live._catalog.reads == 2


def test_r1_a_certified_entry_is_checked_against_a_fresh_catalog_read_inside_a_batch(switch, clock, validations):
    live = _service()
    certified = Query(
        name="pinned", sql="", description=None, max_rows=None, certified={"slug": "orders_total", "params": {}}
    )
    with live.remote_gate_batch():
        live.assert_remote_at_run(ARTIFACT, REVENUE, REVENUE.sql, [])
        live._catalog.rows[0]["query_mode"] = "remote"
        live.assert_remote_at_run(ARTIFACT, REVENUE, REVENUE.sql, [])
        with pytest.raises(ArtifactError) as refused:
            live.assert_remote_at_run(ARTIFACT, certified, "SELECT SUM(n) FROM orders", ["orders"])
    assert refused.value.code == "invalid_queries"


def test_r1_the_publish_row_check_refuses_a_table_that_turned_remote(switch, clock, validations):
    live = _service()
    live._catalog.rows[0]["query_mode"] = "remote"
    with pytest.raises(ArtifactError) as refused:
        live.check_row_cap(REVENUE, {"id": "svc"}, timeout_s=5, artifact=ARTIFACT)
    assert refused.value.code == "invalid_queries"
