# ruff: noqa: F811
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.artifacts import reader_filters
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Query
from tests.artifacts.test_live_data import (  # noqa: F401
    VIEWER,
    FakeAccess,
    FakeAudience,
    FakeCache,
    FakeResult,
    FakeRunner,
    FakeUsers,
    _artifact,
    access,
    audience,
    cache,
    limits,
    repos,
    runner,
    store,
    svc,
)
from tests.artifacts.test_verified_numbers import (  # noqa: F401
    ENTRY,
    METRIC_ID,
    _metric_governance_on,
    catalog,
    metrics,
    sync_states,
)

NAME = ENTRY["name"]
FILTERABLE = {**ENTRY, "reader_filters": ["country"], "reader_time_range": True}


class RichCache(FakeCache):
    def __init__(self) -> None:
        super().__init__()
        self.leases: dict[str, str] = {}
        self.counters: dict[str, int] = {}

    def kv_delete(self, key):
        return self.values.pop(key, None)

    def lease_acquire(self, name, holder_id, *, ttl_s):
        if name in self.leases:
            return False
        self.leases[name] = holder_id
        return True

    def lease_release(self, name, holder_id):
        if self.leases.get(name) == holder_id:
            del self.leases[name]

    def incr(self, key, *, amount=1, ttl_s):
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]


class FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[dict] = []

    def enqueue(self, kind, payload, idempotency_key=None):
        self.enqueued.append(payload)
        return {"id": f"job{len(self.enqueued)}"}


@pytest.fixture
def jobs():
    return FakeJobs()


@pytest.fixture
def runs(repos, store, runner, limits, audience, access, catalog, jobs):
    from src.artifacts.filtered_runs import FilteredRuns
    from src.artifacts.live_data import LiveDataService

    live = LiveDataService(
        repo=repos["pub"],
        data_repo=repos["data"],
        store=store,
        runner=runner,
        cache=RichCache(),
        limits=limits,
        users_repo=FakeUsers(),
        jobs_repo=jobs,
        catalog_repo=catalog,
        audience_check=audience.covers,
        table_access=access.can_read,
        dependency_resolver=lambda sql: ["subs_tbl"],
    )
    return FilteredRuns(live)


def _filterable_artifact(svc, repos, metrics, *, mode="shared", dimensions=("country",), time_range=False):
    metrics["approve"]()
    metrics["policies"].set_filter_policy(METRIC_ID, list(dimensions), time_range, "u1")
    return _artifact(svc, repos, mode=mode, queries=[dict(FILTERABLE)])


def _hour_used(repos, artifact_id: str) -> int:
    return repos["pub"].read_counter("filtered_runs", artifact_id, datetime.now(UTC).strftime("%Y-%m-%dT%H"))


@pytest.mark.parametrize(
    "raw",
    [
        {"country": None},
        {"country": ["CZ", 1]},
        {"country": ["CZ", "CZ"]},
        {"country": []},
        {"country": [str(i) for i in range(101)]},
        {f"d{i}": "x" for i in range(9)},
        {"country": "x" * 5000},
        {"country": float("inf")},
        {"country": {"date": "2026-13-01"}},
        {"country": {"from": 1}},
        {"": "x"},
        ["country"],
    ],
)
def test_typed_decoding_refuses_what_it_cannot_type_exactly(raw):
    with pytest.raises(ArtifactError) as raised:
        reader_filters.decode_filters(raw)
    assert raised.value.code == "invalid_filters"


def test_typed_decoding_keeps_types_apart_and_never_coerces():
    decoded = reader_filters.decode_filters({"a": "1", "b": 1, "c": 1.0, "d": True, "e": {"date": "2026-01-01"}})
    assert {k: v[0] for k, v in decoded.items()} == {"a": "str", "b": "int", "c": "float", "d": "bool", "e": "date"}
    assert decoded["a"][1] == ["1"] and decoded["b"][1] == [1]


def _query(filters=None):
    metric = {
        "id": METRIC_ID,
        "dimensions": [],
        "filters": filters or {},
        "time_range": {"last_days": 30},
        "grain": None,
    }
    return Query(name=NAME, sql="", description=None, max_rows=10, metric=metric, reader_filters=("country",))


def test_reader_filters_intersect_the_entry_filters_and_an_empty_intersection_matches_nothing():
    query = _query({"country": ["CZ", "DE"]})
    effective = reader_filters.apply(
        query,
        reader_filters.decode_filters({"country": ["DE", "FR"]}),
        None,
        allowed_keys=frozenset({"country"}),
        allow_range=False,
    )
    assert effective.query.metric["filters"]["country"] == ["DE"]
    assert effective.empty_keys == ()

    disjoint = reader_filters.apply(
        query,
        reader_filters.decode_filters({"country": ["FR"]}),
        None,
        allowed_keys=frozenset({"country"}),
        allow_range=False,
    )
    assert disjoint.empty_keys == ("country",)
    assert "country" not in disjoint.query.metric["filters"]


def test_reader_filters_refuse_what_the_policy_or_the_entry_does_not_allow():
    query = _query()
    decoded = reader_filters.decode_filters({"region": ["EMEA"]})
    with pytest.raises(ArtifactError) as unknown:
        reader_filters.apply(query, decoded, None, allowed_keys=frozenset({"country"}), allow_range=False)
    assert unknown.value.code == "filter_not_allowed"

    today = datetime.now(UTC).date()
    with pytest.raises(ArtifactError) as range_off:
        reader_filters.apply(
            query,
            {},
            (today - timedelta(days=5), today),
            allowed_keys=frozenset(),
            allow_range=False,
        )
    assert range_off.value.code == "time_range_not_allowed"
    with pytest.raises(ArtifactError) as outside:
        reader_filters.apply(
            query,
            {},
            (today - timedelta(days=90), today),
            allowed_keys=frozenset(),
            allow_range=True,
        )
    assert outside.value.code == "time_range_outside_entry"


def test_a_run_is_charged_once_and_a_cache_hit_or_a_waiter_costs_nothing(svc, repos, metrics, runs, jobs):
    pub = _filterable_artifact(svc, repos, metrics)
    status, body, _plan = runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert (status, body["status"], len(jobs.enqueued)) == (202, "running", 1)
    assert _hour_used(repos, pub["id"]) == 1

    status, waiting, _plan = runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert (status, waiting["status"], len(jobs.enqueued)) == (202, "running", 1)
    assert _hour_used(repos, pub["id"]) == 1

    runs.run_job(jobs.enqueued[0])
    status, ready, _plan = runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert (status, ready["status"]) == (200, "ready")
    assert ready["verification"]["status"] == "verified"
    assert ready["filters"]["filters"] == {"country": ["CZ"]}
    assert ready["verification"]["result_id"] == ready["result_id"]
    assert len(jobs.enqueued) == 1 and _hour_used(repos, pub["id"]) == 1
    assert runs.live.cache.leases == {}


def test_the_hourly_budget_is_reserved_before_enqueueing_and_a_failed_run_is_charged(
    svc, repos, metrics, runs, jobs, runner, limits
):
    limits["max_filtered_runs_per_hour"] = 1
    pub = _filterable_artifact(svc, repos, metrics)
    runner.default = RuntimeError("warehouse down")
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[0])
    failed = runs.result(pub, NAME, runs.plan(pub, NAME, {"country": ["CZ"]}, None, VIEWER).run_key, viewer=VIEWER)
    assert failed["status"] == "failed"
    assert _hour_used(repos, pub["id"]) == 1

    with pytest.raises(ArtifactError) as raised:
        runs.admit(pub, NAME, {"country": ["DE"]}, None, viewer=VIEWER, requested_by="u2")
    assert raised.value.status == 429
    assert len(jobs.enqueued) == 1 and _hour_used(repos, pub["id"]) == 1
    assert runs.live.cache.leases == {}


def test_a_cached_result_is_re_checked_against_the_approval_and_the_live_policy(svc, repos, metrics, runs, jobs):
    pub = _filterable_artifact(svc, repos, metrics)
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[0])
    key = runs.plan(pub, NAME, {"country": ["CZ"]}, None, VIEWER).run_key
    assert runs.result(pub, NAME, key, viewer=VIEWER)["status"] == "ready"

    metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
    denied = runs.result(pub, NAME, key, viewer=VIEWER)
    assert denied["status"] == "failed" and "rows" not in denied
    with pytest.raises(ArtifactError) as filter_off:
        runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert filter_off.value.code == "filter_not_allowed"

    metrics["policies"].set_filter_policy(METRIC_ID, ["country"], False, "u1")
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[-1])
    assert runs.result(pub, NAME, key, viewer=VIEWER)["status"] == "ready"
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    assert runs.result(pub, NAME, key, viewer=VIEWER)["status"] == "failed"
    with pytest.raises(ArtifactError) as lapsed:
        runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert lapsed.value.code == "metric_lapsed"


def test_a_viewer_mode_filtered_result_runs_as_the_reader_and_verifies(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    status, body, _plan = runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    assert (status, body["status"]) == (200, "ready")
    assert (body["verification"]["status"], body["verification"]["reason"]) == ("verified", None)
    assert runner.calls[-1]["user"]["id"] == "u2" and runner.calls[-1]["shared_identity"] is False


def test_the_inspection_page_finds_a_viewer_filtered_result_for_its_owner_only(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    _status, body, _plan = runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, requested_by="u2")
    result_id = body["verification"]["result_id"]
    owned = runs.viewer_numbers_item(pub, result_id, VIEWER)
    assert owned["rows"] and owned["verification"]["status"] == "verified"
    assert owned["refreshed_at"] and owned["detail"]["compiled_sql"]
    assert runs.viewer_numbers_item(pub, result_id, {**VIEWER, "id": "u9"}) is None
    assert runs.viewer_numbers_item(pub, result_id, {**VIEWER, "token_type": "pat"}) is None
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    lapsed = runs.viewer_numbers_item(pub, result_id, VIEWER)
    assert lapsed["rows"] == [] and lapsed["verification"]["status"] == "lapsed"


def test_filtered_runs_and_manifest_capability_are_off_with_the_switch(runs, metrics, monkeypatch):
    from app import instance_config

    monkeypatch.setattr(instance_config, "get_metric_governance_enabled", lambda: False)
    with pytest.raises(ArtifactError) as raised:
        runs.admit({"id": "a", "data_mode": "shared"}, NAME, {"country": "CZ"}, None, viewer=VIEWER, requested_by="u1")
    assert (raised.value.code, raised.value.status) == ("feature_disabled", 404)
    with pytest.raises(ArtifactError) as raised:
        runs.result({"id": "a", "data_mode": "shared"}, NAME, "k", viewer=VIEWER)
    assert raised.value.code == "feature_disabled"
    assert (
        runs.live._reader_capability(Query(name=NAME, sql="", description=None, max_rows=1, metric={"id": METRIC_ID}))
        == {}
    )


def test_evicting_an_expired_ledger_record_keeps_a_newer_entry_under_the_same_key(runs):
    import json

    cache = runs.cache
    past = (datetime.now(UTC) - timedelta(seconds=10)).timestamp()
    cache.kv_set("artfr-ledger:a1", json.dumps({"k1": [10, past, "old-result"], "k2": [10, past, "gone"]}), ttl_s=60)
    cache.kv_set("artfr:k1", json.dumps({"status": "running"}), ttl_s=60)
    cache.kv_set("artfr:k2", json.dumps({"status": "ready", "result_id": "gone"}), ttl_s=60)
    cache.kv_set("artfr-r:old-result", "k1", ttl_s=60)

    runs._reserve_bytes("a1", "k3", 10, 60, "new-result")

    assert cache.kv_get("artfr:k1") is not None
    assert cache.kv_get("artfr:k2") is None
    assert cache.kv_get("artfr-r:old-result") is None
