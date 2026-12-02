from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from src.artifacts import live_data, manifest_cache
from src.artifacts.errors import ArtifactError
from src.artifacts.live_data import LiveDataService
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

    def list_all(self) -> list[dict]:
        self.reads += 1
        if self.fail is not None:
            raise self.fail
        return [dict(row) for row in self.rows]


class Validations:
    def __init__(self) -> None:
        self.count = 0
        self.gate: threading.Event | None = None
        self.started = threading.Event()
        self.raise_once: Exception | None = None
        self.real = live_data.validate_manifest

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.count += 1
        self.started.set()
        if self.gate is not None:
            assert self.gate.wait(10)
        if self.raise_once is not None:
            error, self.raise_once = self.raise_once, None
            raise error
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


def test_a_version_is_validated_once_and_served_from_memory(switch, clock, validations):
    live = _service()
    first = live.manifest(ARTIFACT)
    second = live.manifest(ARTIFACT)
    assert validations.count == 1
    assert first == second and first.names == ["revenue", "by_day"]
    assert live._catalog.reads == 1


def test_r7_with_the_switch_off_every_call_validates_as_today(switch, clock, validations):
    switch["on"] = False
    live = _service()
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == 2
    assert live._catalog.reads == 2


def test_r10_a_new_head_version_is_validated_again(switch, clock, validations):
    live = _service()
    live.manifest(ARTIFACT)
    live.manifest({**ARTIFACT, "head_version": 2})
    live.manifest({**ARTIFACT, "head_version": 2})
    assert validations.count == 2


@pytest.mark.parametrize(
    "change",
    [{"name": "renamed_sessions"}, {"source_table": "sessions_v2"}, {"bucket": "other_dataset"}],
    ids=["rename", "repoint_table", "repoint_dataset"],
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


def test_r2_a_local_row_turning_remote_after_the_window_is_refused(switch, clock, validations):
    live = _service()
    live.manifest(ARTIFACT)
    live._catalog.rows[0]["query_mode"] = "remote"
    clock["t"] += manifest_cache.FINGERPRINT_TTL_S + 1
    with pytest.raises(ArtifactError) as refused:
        live.manifest(ARTIFACT)
    assert refused.value.code == "invalid_queries"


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


def test_r4_concurrent_first_opens_validate_once(switch, clock, validations, monkeypatch):
    live = _service()
    validations.gate = threading.Event()
    entered = threading.Semaphore(0)
    real_lookup = manifest_cache.lookup

    def counted(*args: Any, **kwargs: Any) -> Any:
        entered.release()
        return real_lookup(*args, **kwargs)

    monkeypatch.setattr(manifest_cache, "lookup", counted)
    results: list[Any] = []
    errors: list[BaseException] = []

    def open_once() -> None:
        try:
            results.append(live.manifest(ARTIFACT))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=open_once) for _ in range(8)]
    for thread in threads:
        thread.start()
    for _ in threads:
        assert entered.acquire(timeout=10)
    assert validations.started.wait(10)
    validations.gate.set()
    for thread in threads:
        thread.join(10)
    assert errors == []
    assert validations.count == 1
    assert len(results) == 8 and all(result == results[0] for result in results)


def test_r5_a_failed_validation_reaches_the_waiters_and_is_not_kept(switch, clock, validations, monkeypatch):
    live = _service()
    validations.gate = threading.Event()
    validations.raise_once = ArtifactError("invalid_queries", 422, "boom")
    entered = threading.Semaphore(0)
    real_lookup = manifest_cache.lookup

    def counted(*args: Any, **kwargs: Any) -> Any:
        entered.release()
        return real_lookup(*args, **kwargs)

    monkeypatch.setattr(manifest_cache, "lookup", counted)
    outcomes: list[Any] = []

    def open_once() -> None:
        try:
            outcomes.append(live.manifest(ARTIFACT))
        except ArtifactError as exc:
            outcomes.append(exc.message)

    threads = [threading.Thread(target=open_once) for _ in range(4)]
    for thread in threads:
        thread.start()
    for _ in threads:
        assert entered.acquire(timeout=10)
    assert validations.started.wait(10)
    validations.gate.set()
    for thread in threads:
        thread.join(10)
    assert validations.count == 1
    assert "boom" in outcomes
    validations.gate = None
    assert live.manifest(ARTIFACT).names == ["revenue", "by_day"]
    assert validations.count == 2


def test_r6_a_caller_mutating_its_manifest_does_not_reach_the_next_caller(switch, clock, validations):
    live = _service()
    owned = live.manifest(ARTIFACT)
    owned.queries[1].parameters[0]["default"] = "1999-01-01"
    served = live.manifest(ARTIFACT)
    served.queries[1].parameters[0]["name"] = "tampered"
    again = live.manifest(ARTIFACT)
    assert again.queries[1].parameters[0] == QUERIES["queries"][1]["parameters"][0]
    assert validations.count == 1


def test_r8_turning_the_switch_off_and_on_starts_from_an_empty_cache(switch, clock, validations):
    live = _service()
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    switch["on"] = False
    live.manifest(ARTIFACT)
    switch["on"] = True
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == 3


def test_r9_two_backing_stores_in_one_process_do_not_share_entries(switch, clock, validations):
    one = _service()
    other = _service(queries={"schema": 1, "queries": [{"name": "other", "sql": "SELECT 2 AS n FROM orders"}]})
    assert one.manifest(ARTIFACT).names == ["revenue", "by_day"]
    assert other.manifest(ARTIFACT).names == ["other"]
    assert one.manifest(ARTIFACT).names == ["revenue", "by_day"]
    assert validations.count == 2


@pytest.mark.parametrize("on", [True, False], ids=["switch_on", "switch_off"])
def test_r11_a_catalog_read_failure_raises_what_validation_raises_and_keeps_nothing(switch, clock, validations, on):
    switch["on"] = on
    live = _service()
    live._catalog.fail = RuntimeError("registry down")
    with pytest.raises(RuntimeError, match="registry down"):
        live.manifest(ARTIFACT)
    live._catalog.fail = None
    live.manifest(ARTIFACT)
    live.manifest(ARTIFACT)
    assert validations.count == (2 if on else 3)
