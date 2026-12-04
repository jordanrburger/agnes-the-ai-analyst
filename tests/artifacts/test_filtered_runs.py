# ruff: noqa: F811
from __future__ import annotations

import dataclasses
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
    _core,
    _reader,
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
    TABLE_ROW,
    _metric_governance_on,
    catalog,
    live,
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

    def lease_renew(self, name, holder_id, *, ttl_s):
        return self.leases.get(name) == holder_id

    def incr(self, key, *, amount=1, ttl_s):
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]


class FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[dict] = []

    def enqueue(self, kind, payload, idempotency_key=None, **_kw):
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
    status, body, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    assert (status, body["status"], len(jobs.enqueued)) == (202, "running", 1)
    assert _hour_used(repos, pub["id"]) == 1

    status, waiting, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    assert (status, waiting["status"], len(jobs.enqueued)) == (202, "running", 1)
    assert _hour_used(repos, pub["id"]) == 1

    runs.run_job(jobs.enqueued[0])
    status, ready, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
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
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[0])
    failed = runs.result(
        pub, NAME, runs.plan(pub, NAME, {"country": ["CZ"]}, None, VIEWER).run_key, viewer=VIEWER, reader=VIEWER
    )
    assert failed["status"] == "failed"
    assert _hour_used(repos, pub["id"]) == 1

    with pytest.raises(ArtifactError) as raised:
        runs.admit(pub, NAME, {"country": ["DE"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    assert raised.value.status == 429
    assert len(jobs.enqueued) == 1 and _hour_used(repos, pub["id"]) == 1
    assert runs.live.cache.leases == {}


def test_a_cached_result_is_re_checked_against_the_approval_and_the_live_policy(svc, repos, metrics, runs, jobs):
    pub = _filterable_artifact(svc, repos, metrics)
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[0])
    key = runs.plan(pub, NAME, {"country": ["CZ"]}, None, VIEWER).run_key
    assert runs.result(pub, NAME, key, viewer=VIEWER, reader=VIEWER)["status"] == "ready"

    metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
    denied = runs.result(pub, NAME, key, viewer=VIEWER, reader=VIEWER)
    assert denied["status"] == "failed" and "rows" not in denied
    with pytest.raises(ArtifactError) as filter_off:
        runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    assert filter_off.value.code == "filter_not_allowed"

    metrics["policies"].set_filter_policy(METRIC_ID, ["country"], False, "u1")
    runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    runs.run_job(jobs.enqueued[-1])
    assert runs.result(pub, NAME, key, viewer=VIEWER, reader=VIEWER)["status"] == "ready"
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    assert runs.result(pub, NAME, key, viewer=VIEWER, reader=VIEWER)["status"] == "failed"
    with pytest.raises(ArtifactError) as lapsed:
        runs.admit(pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    assert lapsed.value.code == "metric_lapsed"


def test_a_viewer_mode_filtered_result_runs_as_the_reader_and_verifies(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    status, body, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    assert (status, body["status"]) == (200, "ready")
    assert (body["verification"]["status"], body["verification"]["reason"]) == ("verified", None)
    assert runner.calls[-1]["user"]["id"] == "u2" and runner.calls[-1]["shared_identity"] is False


def test_the_inspection_page_finds_a_viewer_filtered_result_for_its_owner_only(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    _status, body, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    result_id = body["verification"]["result_id"]
    owned = runs.viewer_numbers_item(pub, result_id, VIEWER)
    assert owned["rows"] and owned["verification"]["status"] == "verified"
    assert owned["refreshed_at"] and owned["detail"]["compiled_sql"]
    assert runs.viewer_numbers_item(pub, result_id, {**VIEWER, "id": "u9"}) is None
    assert runs.viewer_numbers_item(pub, result_id, {**VIEWER, "token_type": "pat"}) is None
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    lapsed = runs.viewer_numbers_item(pub, result_id, VIEWER)
    assert lapsed["rows"] == [] and lapsed["verification"]["status"] == "lapsed"


def test_the_manifest_names_which_restriction_refuses_each_filter(svc, repos, metrics, runs):
    pub = _filterable_artifact(svc, repos, metrics, dimensions=())
    query = runs.live.manifest(pub).get(NAME)
    wide = dataclasses.replace(query, reader_filters=("country", "region"), reader_time_range=True)
    reasons = runs.policy_reasons(wide)
    assert reasons["reader_filter_reasons"] == {
        "country": "owner_disallowed",
        "region": "not_a_contract_dimension",
    }
    assert reasons["reader_time_range_reason"] == "owner_disallowed"

    metrics["policies"].set_filter_policy(METRIC_ID, ["country"], True, "u1")
    closed = dataclasses.replace(query, reader_filters=(), reader_time_range=False)
    reasons = runs.policy_reasons(closed)
    assert reasons["reader_filter_reasons"] == {"country": "entry_not_opted_in"}
    assert reasons["reader_time_range_reason"] == "entry_not_opted_in"

    capability = runs.live._reader_capability(closed)
    assert capability["reader_filters"] == [] and capability["reader_filter_reasons"] == {
        "country": "entry_not_opted_in"
    }

    entry = runs.live.manifest_for(pub, viewer=VIEWER)["queries"][0]
    assert entry["reader_filters"] == ["country"] and entry["reader_filter_reasons"] == {}


def test_prefill_keeps_a_result_id_only_for_the_reader_who_owns_it(svc, repos, metrics, runs, monkeypatch):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    _status, body, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    result_id = body["verification"]["result_id"]
    runs.live._viewer_gate = lambda artifact, version: None
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: runs.live)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repos["pub"])
    from src.artifacts import certification_prefill

    def resolve(reader, **hints):
        return certification_prefill.resolve(
            pub, reader, version=None, query_name=hints.get("query"), result_id=hints.get("result")
        )

    mine = resolve(VIEWER, result=result_id)
    assert (mine["result_id"], mine["query_name"]) == (result_id, NAME)
    other = resolve({**VIEWER, "id": "u9"}, result=result_id)
    assert (other["result_id"], other["query_name"]) == (None, None)
    stale = certification_prefill.resolve(pub, VIEWER, version=99, query_name=NAME, result_id=result_id)
    assert (stale["version_number"], stale["query_name"], stale["result_id"], stale["query"]) == (
        None,
        None,
        None,
        None,
    )
    runs.live._viewer_gate = lambda artifact, version: {"message": "held"}
    held = resolve(VIEWER, query=NAME, result=result_id)
    assert (held["result_id"], held["query_name"]) == (None, NAME)
    runs.live._viewer_gate = lambda artifact, version: None
    forged = resolve(VIEWER, query=NAME, result="r-not-mine")
    assert (forged["result_id"], forged["query_name"]) == (None, NAME)


def test_filtered_runs_and_manifest_capability_are_off_with_the_switch(runs, metrics, monkeypatch):
    from app import instance_config

    monkeypatch.setattr(instance_config, "get_metric_governance_enabled", lambda: False)
    with pytest.raises(ArtifactError) as raised:
        runs.admit(
            {"id": "a", "data_mode": "shared"},
            NAME,
            {"country": "CZ"},
            None,
            viewer=VIEWER,
            reader=VIEWER,
            requested_by="u1",
        )
    assert (raised.value.code, raised.value.status) == ("feature_disabled", 404)
    with pytest.raises(ArtifactError) as raised:
        runs.result({"id": "a", "data_mode": "shared"}, NAME, "k", viewer=VIEWER, reader=VIEWER)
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


PARAM_ENTRY = {
    "name": "orders_in_range",
    "sql": "SELECT COUNT(*) AS n FROM subs_tbl WHERE day BETWEEN $from AND $to",
    "parameters": [
        {"name": "from", "type": "date", "min": "2026-01-01", "default": "2026-09-01"},
        {"name": "to", "type": "date", "min": "2026-01-01", "max": "today", "default": "2026-09-30"},
    ],
}
RANGE = {"from": "2026-03-01", "to": "2026-03-31"}


def _param_artifact(svc, repos, *, mode):
    return _artifact(svc, repos, mode=mode, queries=[dict(PARAM_ENTRY)])


def test_a_parameter_entry_publishes_its_defaults_and_re_runs_as_the_reader_for_their_range(svc, repos, runs, runner):
    pub = _param_artifact(svc, repos, mode="viewer")
    query = runs.live.manifest(pub).get("orders_in_range")
    assert "DATE '2026-09-01' AND DATE '2026-09-30'" in runs.live._executable_sql(query)
    assert runs.live._reader_capability(query)["parameters"][0] == {
        "name": "from",
        "type": "date",
        "default": "2026-09-01",
        "min": "2026-01-01",
    }

    status, body, plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
    )
    assert (status, body["status"]) == (200, "ready")
    assert "DATE '2026-03-01' AND DATE '2026-03-31'" in runner.calls[-1]["sql"]
    assert runner.calls[-1]["user"]["id"] == "u2" and runner.calls[-1]["shared_identity"] is False
    assert (body["verification"]["status"], body["verification"]["reason"]) == ("unverified", "sql_entry")
    assert body["filters"] == {"params": RANGE} and plan.param_names == ("from", "to")


def test_a_parameter_run_over_its_row_cap_fails_with_the_row_cap_code(svc, repos, runs, runner, limits):
    pub = _param_artifact(svc, repos, mode="viewer")
    limits["max_rows_per_query"] = 1
    runner.default = FakeResult(truncated=True)

    _status, body, plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
    )

    assert (body["status"], body["error_code"]) == ("failed", "row_cap_exceeded")
    assert "rows" not in body and "more than 1 rows" in body["error"]
    again = runs.result(pub, "orders_in_range", plan.run_key, viewer=VIEWER, reader=VIEWER)
    assert (again["status"], again["error_code"]) == ("failed", "row_cap_exceeded")


def test_a_parameter_run_over_the_byte_limit_keeps_its_error_code(svc, repos, runs, runner, limits):
    pub = _param_artifact(svc, repos, mode="viewer")
    limits["max_result_bytes"] = 200
    runner.default = FakeResult(rows=[[n] for n in range(100)])

    _status, body, _plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
    )

    assert (body["status"], body["error_code"]) == ("failed", "result_too_large")
    assert "rows" not in body


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"from": "2026-03-01'; DROP TABLE subs_tbl; --"}, "invalid_parameter_value"),
        ({"from": ["2026-03-01"]}, "invalid_parameter_value"),
        ({"from": "2025-12-31"}, "parameter_out_of_range"),
        ({"from": "2026-04-01", "to": "2026-03-01"}, "parameter_out_of_range"),
    ],
)
def test_reader_parameters_refuse_malformed_out_of_range_and_injected_values(svc, repos, runs, runner, raw, code):
    pub = _param_artifact(svc, repos, mode="viewer")
    with pytest.raises(ArtifactError) as raised:
        runs.admit(pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=raw)
    assert (raised.value.code, raised.value.status) == (code, 422)
    assert runner.calls == [] and _hour_used(repos, pub["id"]) == 0


LIST_ENTRY = {
    "name": "orders_by_account",
    "sql": "SELECT COUNT(*) AS n FROM subs_tbl WHERE ($accounts IS NULL OR account IN ($accounts)) "
    "AND region IN ($regions) AND segment = $segment",
    "parameters": [
        {"name": "accounts", "type": "string[]", "default": []},
        {"name": "regions", "type": "int[]", "default": [1], "allowed": [1, 2, 3]},
        {"name": "segment", "type": "string", "default": "retail"},
    ],
}


def _admit_list(runs, pub, raw):
    return runs.admit(
        pub, "orders_by_account", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=raw
    )


def test_a_list_parameter_runs_with_the_readers_set_and_echoes_it_sorted(svc, repos, runs, runner):
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(LIST_ENTRY)])
    query = runs.live.manifest(pub).get("orders_by_account")
    assert runs.live._reader_capability(query)["parameters"] == [
        {"name": "accounts", "type": "string[]", "default": [], "all": True},
        {"name": "regions", "type": "int[]", "default": [1], "allowed": [1, 2, 3], "all": False},
        {"name": "segment", "type": "string", "default": "retail"},
    ]
    assert "(NULL IS NULL OR account IN (NULL)) AND region IN (1)" in runs.live._executable_sql(query)

    status, body, plan = _admit_list(runs, pub, {"accounts": ["O'Brien", "\u017dluv", "O'Brien"], "regions": 3})
    assert (status, body["status"]) == (200, "ready")
    assert "account IN (CONCAT('O', CHR(39), 'Brien'), '\u017dluv')) AND region IN (3)" in runner.calls[-1]["sql"]
    assert body["filters"] == {"params": {"accounts": ["O'Brien", "\u017dluv"], "regions": [3], "segment": "retail"}}
    assert plan.param_names == ("accounts", "regions")
    reordered = runs.plan(pub, "orders_by_account", None, None, VIEWER, {"accounts": ["\u017dluv", "O'Brien"]})
    same = runs.plan(pub, "orders_by_account", None, None, VIEWER, {"accounts": ["O'Brien", "\u017dluv"]})
    assert reordered.run_key == same.run_key
    omitted = runs.plan(pub, "orders_by_account", None, None, VIEWER, {"accounts": ["A"]})
    emptied = runs.plan(pub, "orders_by_account", None, None, VIEWER, {"accounts": ["A"], "regions": []})
    assert omitted.run_key != emptied.run_key
    assert "region IN (NULL)" in emptied.sql and "region IN (1)" in omitted.sql


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"accounts": ["x\\", "y"]}, "invalid_parameter_value"),
        ({"accounts": ["a\nb"]}, "invalid_parameter_value"),
        ({"accounts": "a\\nb"}, "invalid_parameter_value"),
        ({"segment": "a\\nb"}, "invalid_parameter_value"),
        ({"segment": "tab\there"}, "invalid_parameter_value"),
        ({"accounts": [str(i) for i in range(101)]}, "invalid_parameter_value"),
        ({"accounts": [f"{i:02d}" + "x" * 48 for i in range(80)]}, "invalid_parameter_value"),
        ({"accounts": [["a"]]}, "invalid_parameter_value"),
        ({"accounts": [None]}, "invalid_parameter_value"),
        ({"regions": [4]}, "parameter_not_allowed"),
        ({"regions": [True]}, "invalid_parameter_value"),
    ],
)
def test_reader_list_values_are_refused_before_any_run(svc, repos, runs, runner, raw, code):
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(LIST_ENTRY)])
    with pytest.raises(ArtifactError) as raised:
        _admit_list(runs, pub, raw)
    assert (raised.value.code, raised.value.status) == (code, 422)
    assert runner.calls == [] and _hour_used(repos, pub["id"]) == 0


def test_a_shared_parameter_run_serves_every_reader_of_the_same_range_from_one_charged_run(svc, repos, runs, jobs):
    pub = _param_artifact(svc, repos, mode="shared")
    status, _body, _plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
    )
    assert status == 202 and jobs.enqueued[0]["params"] == RANGE
    runs.run_job(jobs.enqueued[0])
    other = {**VIEWER, "id": "u3"}
    status, ready, _plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=other, reader=other, requested_by="u3", raw_params=RANGE
    )
    assert (status, ready["status"], len(jobs.enqueued)) == (200, "ready", 1)
    assert _hour_used(repos, pub["id"]) == 1
    wider = runs.plan(pub, "orders_in_range", None, None, VIEWER, {**RANGE, "to": "2026-04-30"})
    assert wider.run_key != runs.plan(pub, "orders_in_range", None, None, VIEWER, RANGE).run_key
    with pytest.raises(ArtifactError) as mixed:
        runs.admit(
            pub,
            "orders_in_range",
            {"country": "CZ"},
            None,
            viewer=VIEWER,
            reader=VIEWER,
            requested_by="u2",
            raw_params=RANGE,
        )
    assert mixed.value.code == "filters_not_allowed"


@pytest.mark.parametrize("viewed", ["u2", "identity"])
def test_a_view_as_request_leaves_a_shared_usage_result_for_everyone(svc, repos, runs, jobs, monkeypatch, viewed):
    from app.auth import view_as

    pub = _param_artifact(svc, repos, mode="shared")
    monkeypatch.setattr(runs.live, "_query_table_ids", lambda query: ["agnes_sessions"])
    monkeypatch.setattr(runs.live, "_query_tables", lambda sql, *_: ["agnes_sessions"])
    monkeypatch.setattr(runs.live, "_policy_fingerprint", None)
    monkeypatch.setattr("app.auth.access._get_group_id_by_name", lambda name, conn=None: "grp-admin")
    monkeypatch.setattr("app.auth.access._user_group_ids", lambda user_id, conn=None: {"grp-admin"})
    monkeypatch.setattr("app.api.query.can_read_transcripts", lambda user_id, conn=None: False)
    monkeypatch.setattr("app.api.query.reads_transcript_derived", lambda user, conn=None: False)
    ask = {"viewer": VIEWER, "reader": VIEWER, "requested_by": "u2", "raw_params": RANGE}
    runs.admit(pub, "orders_in_range", None, None, **ask)
    runs.run_job(jobs.enqueued[0])
    identity_id = str(runs.live._identity(pub)["id"])
    ticket = view_as.ViewAsTicket(
        "admin-1", "a@example.com", identity_id if viewed == "identity" else viewed, "t@example.com"
    )
    token = view_as.set_active_for_request(ticket)
    try:
        status, body, _plan = runs.admit(pub, "orders_in_range", None, None, **ask)
    finally:
        view_as.reset_for_request(token)
    assert (status, body["status"]) == (200, "ready")
    status, body, _plan = runs.admit(pub, "orders_in_range", None, None, **ask)
    assert (status, body["status"], len(jobs.enqueued)) == (200, "ready", 1)


def test_a_shared_run_queued_behind_a_full_refresh_keeps_its_running_entry_until_the_job_lands(
    svc, repos, runs, jobs, monkeypatch
):
    from app.coordination.memory import MemoryCoordinationBackend
    from app.worker.kinds import _artifacts_refresh_lease_ttl_s

    cache = MemoryCoordinationBackend()
    now = [0.0]
    monkeypatch.setattr(cache, "_now", lambda: now[0])
    runs.live.cache = cache
    timeout = int(runs.live.limits["query_timeout_s"])
    pub = _param_artifact(svc, repos, mode="shared")
    status, body, plan = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
    )
    assert status == 202
    one_refresh_s = _artifacts_refresh_lease_ttl_s()
    assert body["max_wait_s"] == one_refresh_s + timeout + 300

    now[0] += one_refresh_s
    assert runs.result(pub, "orders_in_range", plan.run_key, viewer=VIEWER, reader=VIEWER)["status"] == "running"
    now[0] += timeout + 240

    original = runs._run_to_entry
    during: list[str] = []

    def slow(*args, **kwargs):
        now[0] += timeout + 200
        during.append(runs.result(pub, "orders_in_range", plan.run_key, viewer=VIEWER, reader=VIEWER)["status"])
        return original(*args, **kwargs)

    monkeypatch.setattr(runs, "_run_to_entry", slow)
    runs.run_job(jobs.enqueued[0])
    assert during == ["running"]
    assert runs.result(pub, "orders_in_range", plan.run_key, viewer=VIEWER, reader=VIEWER)["status"] == "ready"
    assert cache.lease_owner(f"artfr-lock:{plan.run_key}") is None

    other = {**RANGE, "to": "2026-04-30"}
    _status, body, never = runs.admit(
        pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=other
    )
    now[0] += body["max_wait_s"]
    with pytest.raises(ArtifactError) as gone:
        runs.result(pub, "orders_in_range", never.run_key, viewer=VIEWER, reader=VIEWER)
    assert gone.value.code == "run_not_found"
    assert cache.lease_owner(f"artfr-lock:{never.run_key}") is None


def _stream(runs, pub, raw, viewer=VIEWER) -> tuple[list, list[dict], dict]:
    import json
    import threading

    lines: list = []
    outcomes: dict[int, str] = {}
    core = _core(runs.live)
    items = core._compute_items(pub, viewer, raw)
    core._compute_run_all(
        _reader(pub, viewer),
        items,
        generation=1,
        emit=lines.append,
        cancelled=threading.Event(),
        room=threading.Semaphore(100),
        outcomes=outcomes,
    )
    return items, [json.loads(text) for line in lines for text in line.wire.splitlines()], outcomes


def _as_reader(runner, monkeypatch) -> None:
    plain_run = runner.run

    def scoped(sql, *, user, **kwargs):
        plain_run(sql, user=user, **kwargs)
        return FakeResult(columns=["who", "sql"], rows=[[user["id"], sql]])

    monkeypatch.setattr(runner, "run", scoped)


@pytest.mark.parametrize("fixed", [None, ["CZ", "DE"]])
def test_a_direct_filtered_variant_runs_what_the_runs_route_runs_as_the_reader_and_keeps_nothing(
    svc, repos, metrics, runs, runner, monkeypatch, fixed
):
    metrics["approve"]()
    metrics["policies"].set_filter_policy(METRIC_ID, ["country"], False, "u1")
    entry = {**FILTERABLE, **({"filters": {"country": fixed}} if fixed else {})}
    pub = _artifact(svc, repos, mode="viewer", queries=[entry])
    _as_reader(runner, monkeypatch)
    _status, body, plan = runs.admit(
        pub, NAME, {"country": ["FR"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    assert plan.empty_keys == (("country",) if fixed else ())
    via_runs = runner.calls[-1]
    kept = dict(runs.live.cache.values)

    items, lines, outcomes = _stream(runs, pub, [{"name": NAME, "filters": {"country": ["FR"]}}])
    direct = runner.calls[-1]
    assert (direct["sql"], direct["user"], direct["shared_identity"]) == (
        via_runs["sql"],
        via_runs["user"],
        via_runs["shared_identity"],
    )
    assert direct["user"] == VIEWER and direct["shared_identity"] is False
    assert [line["rows"] for line in lines] == [body["rows"]] and lines[0]["rows"] == [["u2", via_runs["sql"]]]
    assert lines[0]["item"] == 0 and lines[0]["filters"] == body["filters"]
    assert not {"evidence", "sql", "result_id", "run_key"} & lines[0].keys()
    assert (lines[0]["verification"]["status"], lines[0]["verification"]["reason"]) == (
        body["verification"]["status"],
        body["verification"]["reason"],
    )
    assert outcomes == {0: "ready"} and items[0].plan.run_key == plan.run_key
    assert runs.live.cache.values == kept
    assert _hour_used(repos, pub["id"]) == 1


_VARIANT_LABELS = {
    "verified": ("verified", None),
    "verified_narrowed": ("verified_narrowed", None),
    "data_too_old": ("lapsed", "data_too_old"),
    "provenance_unknown": ("unverified", "provenance_unknown"),
    "invalid_time_values": ("unverified", "invalid_time_values"),
}


@pytest.mark.parametrize("state", sorted(_VARIANT_LABELS))
def test_a_direct_filtered_variant_draws_the_label_the_runs_route_draws(
    svc, repos, metrics, runs, runner, sync_states, state
):
    metrics["approve"](
        max_age_s=60 if state == "data_too_old" else 3600,
        time_column_cast="DATE" if state == "invalid_time_values" else None,
    )
    metrics["policies"].set_filter_policy(METRIC_ID, ["country"], False, "u1")
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(FILTERABLE)])
    if state == "verified_narrowed":
        runner.default = FakeResult(row_scope={"policied_tables": ["subs_tbl"]})
    if state == "provenance_unknown":
        sync_states.states.clear()
    _status, body, _plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    _items, lines, outcomes = _stream(runs, pub, [{"name": NAME, "filters": {"country": ["CZ"]}}])
    legacy, shown = body["verification"], lines[0]["verification"]
    assert (legacy["status"], legacy["reason"]) == (shown["status"], shown["reason"]) == _VARIANT_LABELS[state]
    assert list(shown) == list(legacy) and shown["result_id"] is None and legacy["result_id"]
    unlike = ("checked_at", "result_id")
    assert {k: v for k, v in shown.items() if k not in unlike} == {k: v for k, v in legacy.items() if k not in unlike}
    assert lines[0]["rows"] == body["rows"] and outcomes == {0: "ready"}


def test_a_direct_parameter_variant_runs_its_bound_sql_beside_the_defaults_and_a_failing_sibling(
    svc, repos, runs, runner, monkeypatch
):
    pub = _param_artifact(svc, repos, mode="viewer")
    february = {"from": "2026-02-01", "to": "2026-02-28"}
    plain_run = runner.run

    def run(sql, **kwargs):
        if "DATE '2026-02-01'" in sql:
            raise RuntimeError("warehouse down")
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    raw = [
        "orders_in_range",
        {"name": "orders_in_range", "params": RANGE},
        {"name": "orders_in_range", "params": february},
    ]
    _items, lines, outcomes = _stream(runs, pub, raw)
    by_item = {line.get("item"): line for line in lines}
    assert set(by_item) == {None, 1, 2}
    assert by_item[None]["rows"] == [[1]] and "filters" not in by_item[None]
    assert by_item[1]["rows"] == [[1]] and by_item[1]["filters"] == {"params": RANGE}
    assert by_item[2]["error"]["code"] == "query_failed" and "rows" not in by_item[2]
    ran = sorted(call["sql"] for call in runner.calls)
    assert any("DATE '2026-09-01' AND DATE '2026-09-30'" in sql for sql in ran)
    assert any("DATE '2026-03-01' AND DATE '2026-03-31'" in sql for sql in ran)
    assert outcomes == {0: "ready", 1: "ready", 2: "failed"}


def _refusal(call) -> tuple[int, str]:
    with pytest.raises(ArtifactError) as raised:
        call()
    return raised.value.status, raised.value.code


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("owner_forbids", (403, "filter_not_allowed")),
        ("lapsed", (409, "metric_lapsed")),
        ("params_on_a_metric", (422, "params_not_allowed")),
        ("out_of_range", (422, "parameter_out_of_range")),
        ("filters_on_parameters", (422, "filters_not_allowed")),
    ],
)
def test_a_direct_variant_is_refused_exactly_as_the_runs_route_refuses_it_on_its_own_line(
    svc, repos, metrics, runs, runner, case, expected
):
    if case in ("out_of_range", "filters_on_parameters"):
        pub = _param_artifact(svc, repos, mode="viewer")
        name = "orders_in_range"
        filters, params = (
            ({"country": ["CZ"]}, RANGE) if case == "filters_on_parameters" else (None, {"from": "2025-12-31"})
        )
    else:
        pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
        name = NAME
        filters, params = {"country": ["CZ"]}, ({"from": "2026-01-01"} if case == "params_on_a_metric" else None)
        if case == "owner_forbids":
            metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
        if case == "lapsed":
            metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    variant = {"name": name, **({"filters": filters} if filters else {}), **({"params": params} if params else {})}
    via_runs = _refusal(
        lambda: runs.admit(pub, name, filters, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=params)
    )
    items, lines, outcomes = _stream(runs, pub, [variant])
    assert (items[0].plan, items[0].refusal.status, items[0].refusal.code) == (None, *expected)
    assert [(line["item"], line["error"]["status"], line["error"]["code"]) for line in lines] == [(0, *via_runs)]
    assert via_runs == expected
    assert runner.calls == [] and outcomes == {}


def test_a_refused_variant_fails_alone_and_its_siblings_still_run(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    raw = [{"name": NAME, "filters": {"country": ["CZ"]}}, {"name": NAME, "filters": {"region": ["EMEA"]}}]
    _items, lines, outcomes = _stream(runs, pub, raw)
    by_item = {line["item"]: line for line in lines}
    assert by_item[0]["rows"] == [[1]]
    assert (by_item[1]["error"]["status"], by_item[1]["error"]["code"], "rows" in by_item[1]) == (
        403,
        "filter_not_allowed",
        False,
    )
    assert len(runner.calls) == 1 and outcomes == {0: "ready"}


def test_variants_written_differently_run_once_and_answer_each_position(svc, repos, metrics, runs, runner):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    raw = [{"name": NAME, "filters": {"country": "CZ"}}, {"name": NAME, "filters": {"country": ["CZ"]}}]
    items, lines, _outcomes = _stream(runs, pub, raw)
    assert [(item.item, item.also) for item in items] == [(0, (1,))]
    assert [(line["item"], line["items"], line["rows"]) for line in lines] == [(0, [0, 1], [[1]])]
    assert len(runner.calls) == 1


@pytest.mark.parametrize("change", ["revoked", "dimension_removed"])
def test_a_metric_variant_whose_authorization_changes_while_it_runs_is_withheld(
    svc, repos, metrics, runs, runner, monkeypatch, change
):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    plain_run = runner.run

    def run(sql, **kwargs):
        if change == "revoked":
            metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
        else:
            metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    _items, lines, outcomes = _stream(runs, pub, [{"name": NAME, "filters": {"country": ["CZ"]}}])
    expected = (409, "metric_lapsed") if change == "revoked" else (403, "filter_not_allowed")
    assert (lines[0]["error"]["status"], lines[0]["error"]["code"]) == expected
    assert "rows" not in lines[0] and outcomes == {0: "failed"} and len(runner.calls) == 1


def test_a_variant_whose_line_is_refused_for_size_is_recorded_as_failed(svc, repos, runs, limits):
    limits["max_result_bytes"] = 60
    pub = _param_artifact(svc, repos, mode="viewer")
    _items, lines, outcomes = _stream(runs, pub, [{"name": "orders_in_range", "params": RANGE}])
    assert lines[0]["error"]["code"] == "result_too_large" and outcomes == {0: "failed"}


def test_a_direct_request_names_its_variants_strictly(svc, repos, runs, runner):
    pub = _param_artifact(svc, repos, mode="viewer")
    items = _core(runs.live)._compute_items(
        pub, VIEWER, [{"name": "orders_in_range", "params": {}}, {"name": "orders_in_range", "params": RANGE}]
    )
    assert [(item.item, item.plan is None) for item in items] == [(0, True), (1, False)]
    same = _core(runs.live)._compute_items(pub, VIEWER, ["orders_in_range", {"name": "orders_in_range"}])
    assert [(item.item, item.also) for item in same] == [(None, (1,))]
    for raw, code in (
        ([{"name": "orders_in_range", "param": RANGE}], "invalid_body"),
        ([{"params": RANGE}], "invalid_body"),
        (["orders_in_range", "orders_in_range"], "invalid_body"),
        (
            [{"name": "orders_in_range", "params": {"from": f"2026-03-{day:02d}"}} for day in range(1, 11)],
            "invalid_body",
        ),
        ([{"name": "nope", "params": RANGE}], "no_such_query"),
    ):
        assert _refusal(lambda raw=raw: _core(runs.live)._compute_items(pub, VIEWER, raw)) == (400, code)
    assert runner.calls == []


def test_direct_variants_draw_their_own_daily_count_and_the_identity_hourly_limit_only(svc, repos, runs, limits):
    from src.artifacts.compute import DIRECT_OPENS_COUNTER, DIRECT_VARIANTS_COUNTER

    limits["max_refreshes_per_day"] = 100
    limits["max_filtered_runs_per_identity_per_hour"] = 3
    pub = _param_artifact(svc, repos, mode="viewer")
    live = runs.live
    now = datetime.now(UTC)
    day, hour = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H")

    def used() -> tuple[int, int, int, int]:
        read = repos["pub"].read_counter
        return (
            read(DIRECT_OPENS_COUNTER, f"{pub['id']}:u2", day),
            read(DIRECT_VARIANTS_COUNTER, f"{pub['id']}:u2", day),
            read("filtered_runs_identity", "u2", hour),
            read("filtered_runs", pub["id"], hour),
        )

    _core(live)._compute_charge(pub, VIEWER, opens=1, variants=2)
    assert used() == (1, 2, 2, 0)
    assert _refusal(lambda: _core(live)._compute_charge(pub, VIEWER, opens=0, variants=2)) == (
        429,
        "filtered_runs_quota_exhausted",
    )
    assert used() == (1, 2, 2, 0)
    _core(live)._compute_charge(pub, VIEWER, opens=1, variants=0)
    assert used() == (2, 2, 2, 0)
    _core(live)._compute_charge(pub, VIEWER, opens=0, variants=1)
    assert _refusal(
        lambda: runs.admit(
            pub, "orders_in_range", None, None, viewer=VIEWER, reader=VIEWER, requested_by="u2", raw_params=RANGE
        )
    ) == (429, "filtered_runs_quota_exhausted")


def test_heavy_filtering_never_stops_a_reader_opening_the_report(svc, repos, runs, limits):
    limits["max_refreshes_per_day"] = 2
    pub = _param_artifact(svc, repos, mode="viewer")
    live = runs.live
    _core(live)._compute_charge(pub, VIEWER, opens=0, variants=2)
    assert _refusal(lambda: _core(live)._compute_charge(pub, VIEWER, opens=0, variants=1)) == (
        429,
        "filtered_runs_quota_exhausted",
    )
    _core(live)._compute_charge(pub, VIEWER, opens=1, variants=0)
    _core(live)._compute_charge(pub, VIEWER, opens=1, variants=0)
    assert _refusal(lambda: _core(live)._compute_charge(pub, VIEWER, opens=1, variants=0)) == (
        429,
        "direct_open_quota_exhausted",
    )


def test_an_access_revocation_during_a_variant_run_is_reported_before_a_filter_change(
    svc, repos, metrics, runs, runner, access, monkeypatch
):
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    plain_run = runner.run

    def run(sql, **kwargs):
        metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
        access.denied.add(("u2", "subs_tbl"))
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    _items, lines, outcomes = _stream(runs, pub, [{"name": NAME, "filters": {"country": ["CZ"]}}])
    assert (lines[0]["error"]["status"], lines[0]["error"]["code"]) == (403, "access_denied")
    assert "rows" not in lines[0] and outcomes == {0: "failed"}


class _FrozenClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 3, 9, 0, tzinfo=UTC)


def _freeze_direct_clocks(monkeypatch) -> None:
    import importlib
    import importlib.util
    import time
    from types import SimpleNamespace

    frozen = SimpleNamespace(monotonic=lambda: 1000.0, sleep=time.sleep, time=time.time, perf_counter=time.perf_counter)
    for name in ("src.artifacts.live_data", "src.artifacts.compute"):
        if importlib.util.find_spec(name) is None:
            continue
        module = importlib.import_module(name)
        for attr, value in (("datetime", _FrozenClock), ("time", frozen)):
            if hasattr(module, attr):
                monkeypatch.setattr(module, attr, value)
    monkeypatch.setattr("src.artifacts.reader_filters._today", lambda: _FrozenClock.now().date())


def _direct_admissions() -> int:
    import importlib
    import importlib.util

    for name in ("src.artifacts.compute", "app.artifacts.direct_stream"):
        if importlib.util.find_spec(name) is not None and hasattr(importlib.import_module(name), "admitted"):
            return importlib.import_module(name).admitted()
    raise AssertionError("no direct admission registry")


def _reader_host_answer(live, pub, body: dict, viewer=VIEWER) -> dict:
    import asyncio
    import json

    from starlette.requests import Request

    from app.api import artifacts_reader
    from app.artifacts.reader_auth import DataContext

    version = pub.get("head_version")
    ctx = DataContext(
        artifact=pub,
        user=dict(viewer),
        level="read",
        claims={"ver": version, "bnd": {"sb": "cookie"}},
        current_version=version,
    )
    raw = json.dumps(body).encode("utf-8")

    async def ask() -> dict:
        delivered = asyncio.Event()

        async def receive() -> dict:
            if not delivered.is_set():
                delivered.set()
                return {"type": "http.request", "body": raw, "more_body": False}
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        scope = {
            "type": "http",
            "method": "POST",
            "path": f"/p/{pub.get('share_id')}/data/query",
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())],
            "query_string": b"",
            "state": {},
        }
        try:
            response = await artifacts_reader.data_query(Request(scope, receive), ctx, live)
        except ArtifactError as exc:
            return {"refused": (exc.status, exc.code, exc.message)}
        chunks = [chunk async for chunk in response.body_iterator]
        kept = ("content-type", "cache-control", "x-accel-buffering", "content-encoding")
        return {
            "status": response.status_code,
            "headers": {key: value for key, value in response.headers.items() if key in kept},
            "body": b"".join(chunk if isinstance(chunk, bytes) else chunk.encode() for chunk in chunks),
        }

    return asyncio.run(ask())


_DIRECT_GOLDEN = {
    "defaults": (
        ["orders_in_range"],
        b'{"name":"orders_in_range","generation":7,"columns":["n"],"row_count":1,"truncated":false,'
        b'"refreshed_at":"2026-12-03T09:00:00+00:00","ms":0,"rows":[[1]]}\n'
        b'{"done":true,"generation":7}\n',
        (1, 0, 0),
        [],
        [("done", None)],
    ),
    "params": (
        ["orders_in_range", {"name": "orders_in_range", "params": RANGE}],
        b'{"name":"orders_in_range","generation":7,"columns":["n"],"row_count":1,"truncated":false,'
        b'"refreshed_at":"2026-12-03T09:00:00+00:00","ms":0,"rows":[[1]]}\n'
        b'{"name":"orders_in_range","generation":7,"item":1,"columns":["n"],"row_count":1,"truncated":false,'
        b'"refreshed_at":"2026-12-03T09:00:00+00:00","ms":0,'
        b'"filters":{"params":{"from":"2026-03-01","to":"2026-03-31"}},"rows":[[1]]}\n'
        b'{"done":true,"generation":7}\n',
        (1, 1, 1),
        [("orders_in_range", [], False, ["from", "to"], "ready")],
        [("done", None)],
    ),
    "filters": (
        [{"name": NAME, "filters": {"country": ["CZ"]}}],
        b'{"name":"mrr_by_country","generation":7,"item":0,"columns":["n"],"row_count":1,"truncated":false,'
        b'"refreshed_at":"2026-12-03T09:00:00+00:00","ms":0,'
        b'"filters":{"filters":{"country":["CZ"]},"time_range":{"from":"2026-11-03","to":"2026-12-03"}},'
        b'"verification":{"status":"verified","reason":null,"kind":"metric","metric_id":"revenue/mrr",'
        b'"metric_name":"MRR","approved_by_email":"approver@example.com","certified_query_slug":null,'
        b'"certified_query_title":null,"certified_by_email":null,"check_health":null,"last_check_at":null,'
        b'"missing_columns":null,"data_as_of":"2026-12-03T08:55:00+00:00","expires_at":"2026-12-03T09:55:00+00:00",'
        b'"checked_at":"2026-12-03T09:00:00+00:00","result_id":null,"data_mode":"viewer"},'
        b'"rows":[[1]]}\n'
        b'{"done":true,"generation":7}\n',
        (0, 1, 1),
        [(NAME, ["country"], False, [], "ready")],
        [("done", None)],
    ),
    "refused": (
        [{"name": "orders_in_range", "params": {"from": "2025-12-31"}}],
        b'{"name":"orders_in_range","generation":7,"item":0,"error":{"code":"parameter_out_of_range","status":422,'
        b'"message":"parameter \'from\' is below its minimum","hint":"send params as {name: value}; a list '
        b"parameter takes a JSON array, [] for none; a date is a YYYY-MM-DD string within the parameter's min "
        b'and max"}}\n'
        b'{"done":true,"generation":7}\n',
        (0, 0, 0),
        [],
        [("done", None)],
    ),
    "oversized": (
        ["orders_in_range"],
        b'{"name":"orders_in_range","generation":7,"error":{"code":"result_too_large","status":413,'
        b'"message":"the result is 149 bytes, over the 60 byte limit",'
        b'"hint":"narrow the query (fewer columns, a filter) or lower its max_rows"}}\n'
        b'{"done":true,"generation":7}\n',
        (1, 0, 0),
        [],
        [("done", None)],
    ),
    "remote": (
        ["orders_in_range"],
        b'{"name":"orders_in_range","generation":7,"error":{"code":"invalid_queries","status":422,'
        b'"message":"subs_tbl is a remote table, and remote tables are not allowed in this artifact",'
        b'"hint":"allow remote tables in the artifact\'s data settings"}}\n'
        b'{"done":true,"generation":7}\n',
        (1, 0, 0),
        [],
        [("done", None)],
    ),
    "unknown": (
        ["nope"],
        (400, "no_such_query", "this artifact publishes no query named 'nope'"),
        (0, 0, 0),
        [],
        [("refused", "no_such_query")],
    ),
    "held": (
        ["orders_in_range"],
        (409, "code_review_pending", "after the check"),
        (0, 0, 0),
        [],
        [("refused", "code_review_pending")],
    ),
}


class _NoLedger:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.touched: list[str] = []

    def _check(self, key) -> None:
        from src.artifacts.ledger_access import LEDGER_PREFIXES

        if str(key).startswith((*LEDGER_PREFIXES, "artfr")):
            self.touched.append(str(key))

    def kv_get(self, key):
        self._check(key)
        return self._inner.kv_get(key)

    def kv_get_many(self, keys):
        for key in keys:
            self._check(key)
        return self._inner.kv_get_many(keys)

    def kv_set(self, key, value, **kwargs):
        self._check(key)
        return self._inner.kv_set(key, value, **kwargs)

    def kv_delete(self, key):
        self._check(key)
        return self._inner.kv_delete(key)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _forbid_ledger(live, monkeypatch) -> _NoLedger:
    from src.artifacts.filtered_runs import FilteredRuns

    def refused(*args, **kwargs):
        raise AssertionError("a migrated agent read touched the per-reader ledger or the filtered-run store")

    for method in ("snapshot", "refresh_viewer", "_viewer_cached"):
        monkeypatch.setattr(live, method, refused)
    for method in ("_load", "_save", "admit", "result"):
        monkeypatch.setattr(FilteredRuns, method, refused)
    guard = _NoLedger(live.cache)
    live.cache = guard
    return guard


@pytest.fixture
def direct_switch(monkeypatch):
    from app import switches
    from src.artifacts import manifest_cache

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == manifest_cache.SWITCH or real(name))
    manifest_cache.clear()
    yield
    manifest_cache.clear()


@pytest.mark.parametrize("case", sorted(_DIRECT_GOLDEN))
def test_the_reader_host_query_route_answers_exactly_as_before_the_compute_core(
    svc, repos, metrics, runs, catalog, sync_states, limits, monkeypatch, direct_switch, case
):
    from src.artifacts import code_review
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS
    from tests._wait import wait_until

    body, expected, charges, audits, timings = _DIRECT_GOLDEN[case]
    _viewer_query_limits_one_at_a_time(monkeypatch)
    limits["max_refreshes_per_day"] = 100
    if case == "oversized":
        limits["max_result_bytes"] = 60
    if case == "filters":
        pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
        _sync_at(sync_states, datetime(2026, 12, 3, 8, 55, tzinfo=UTC))
    else:
        pub = _param_artifact(svc, repos, mode="viewer")
    live = runs.live
    live.manifest(pub)
    if case == "remote":
        catalog.rows = [{**TABLE_ROW, "query_mode": "remote"}]
    hold = {"state": "pending", "error": "code_review_pending", "message": "after the check"}
    monkeypatch.setattr(code_review, "request_current_review", lambda artifact, version: None)
    monkeypatch.setattr(
        code_review, "viewer_hold", lambda artifact, number, repo=None: hold if case == "held" else None
    )
    recorded: list[tuple] = []
    finished: list[tuple] = []

    def log_safe(**kwargs) -> None:
        if kwargs.get("action") == "artifact.data.filtered_run":
            params = kwargs["params"]
            recorded.append(
                (params["query"], params["filter_keys"], params["time_range"], params["param_names"], params["status"])
            )
            assert (params["surface"], params["mode"], kwargs["user_id"]) == ("reader_host", "direct", "u2")

    monkeypatch.setattr("src.audit_helpers.log_safe", log_safe)
    monkeypatch.setattr(
        "src.artifacts.refresh_timing.finish",
        lambda timing, *, status, error_type=None: finished.append((status, error_type)),
    )
    _freeze_direct_clocks(monkeypatch)
    answer = _reader_host_answer(live, pub, {"queries": body, "generation": 7})
    wait_until(lambda: _direct_admissions() == 0 and len(finished) == len(timings), timeout=30)
    if isinstance(expected, tuple):
        assert answer == {"refused": expected}
    else:
        assert answer == {
            "status": 200,
            "headers": {
                "content-type": "application/x-ndjson",
                "cache-control": "private, no-store",
                "x-accel-buffering": "no",
            },
            "body": expected,
        }
    read = repos["pub"].read_counter
    key = f"{pub['id']}:u2"
    assert (
        read("direct_opens", key, "2026-12-03"),
        read("direct_variants", key, "2026-12-03"),
        read("filtered_runs_identity", "u2", "2026-12-03T09"),
    ) == charges
    assert recorded == audits
    assert finished == timings
    assert _VIEWER_QUERY_SLOTS.total_held() == 0


def _sync_at(sync_states, as_of: datetime) -> None:
    import os
    from pathlib import Path

    sync_states.states["subs_tbl"]["last_sync"] = as_of
    parquet = Path(os.environ["DATA_DIR"]) / "extracts" / "local" / "data" / "subs.parquet"
    older = (as_of - timedelta(hours=1)).timestamp()
    os.utime(parquet, (older, older))


def _viewer_query_limits_one_at_a_time(monkeypatch) -> None:
    import yaml

    from app import instance_config
    from app.secrets import _state_dir

    overlay_path = _state_dir() / "instance.yaml"
    overlay = (yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else None) or {}
    overlay.setdefault("artifacts", {}).setdefault("limits", {})["viewer_query_concurrency_per_reader"] = 1
    overlay_path.write_text(yaml.safe_dump(overlay))
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)


def test_a_metrics_definition_names_it_by_id_and_a_size_refusal_is_never_labelled_verified(
    svc, repos, metrics, runs, limits, monkeypatch, direct_switch
):
    from app.artifacts.reader_auth import DataContext
    from src.artifacts import code_review, compute

    monkeypatch.setattr(code_review, "request_current_review", lambda artifact, version: None)
    monkeypatch.setattr(code_review, "viewer_hold", lambda artifact, number, repo=None: None)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    verified = DataContext(
        artifact=pub, user=dict(VIEWER), level="read", claims={"ver": pub["head_version"]}, current_version=1
    )
    context = compute.ComputeContext.for_reader(verified, object())
    core = compute.ArtifactCompute(runs.live)
    served = core.compute_one(context, NAME, purpose="check")
    assert "rows" in served.answer
    assert served.meta.verification == {"status": "verified", "reason": None}
    assert (served.answer["verification"]["status"], served.answer["verification"]["result_id"]) == ("verified", None)
    certified = served.meta.definition["certified"]
    assert (certified["kind"], certified["id"]) == ("metric", METRIC_ID)
    limits["max_result_bytes"] = 60
    refused = core.compute_one(context, NAME, purpose="check")
    assert refused.answer["error"]["code"] == "result_too_large"
    assert "verification" not in refused.answer and "rows" not in refused.answer
    assert refused.meta.verification == {"status": "unverified", "reason": "refused"}


def _agent_request():
    from types import SimpleNamespace

    return SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=None))


def _no_hold(monkeypatch) -> None:
    from src.artifacts import code_review

    monkeypatch.setattr(code_review, "request_current_review", lambda artifact, version: None)
    monkeypatch.setattr(code_review, "viewer_hold", lambda artifact, number, repo=None, schedule=True: None)


def _agent_variant(runs, pub, filters=None, *, name=NAME, params=None, cancel=None, user=VIEWER):
    from src.artifacts import agent_access
    from src.artifacts.compute import HttpOrigin

    return agent_access.run_variant(
        pub,
        name,
        filters=filters,
        time_range=None,
        params=params,
        level="read",
        viewer=user,
        origin=HttpOrigin(_agent_request()),
        live=runs.live,
        cancel=cancel,
    )


def _agent_open(live, pub, name=NAME):
    from src.artifacts import agent_access
    from src.artifacts.compute import HttpOrigin

    request = _agent_request()
    return agent_access.read_query(
        pub,
        name,
        level="read",
        viewer=dict(VIEWER),
        policy=agent_access.FRESH_WHEN_ENABLED,
        origin=HttpOrigin(request),
        http_request=request,
        live=live,
    )


def _variant_counts(repos, pub) -> tuple[int, int, int]:
    from src.artifacts.compute import DIRECT_VARIANTS_COUNTER

    now = datetime.now(UTC)
    day, hour = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%dT%H")
    read = repos["pub"].read_counter
    return (
        read(DIRECT_VARIANTS_COUNTER, f"{pub['id']}:u2", day),
        read("filtered_runs_identity", "u2", hour),
        read("filtered_runs", pub["id"], hour),
    )


@pytest.mark.parametrize("state", ["verified", "verified_narrowed", "data_too_old", "provenance_unknown", "lapsed"])
def test_r7_an_agent_read_carries_the_label_the_reader_hosts_direct_line_carries(
    svc, repos, metrics, runs, runner, sync_states, monkeypatch, direct_switch, state
):
    from app.api.artifacts_models import ArtifactQueryResult
    from app.artifacts.reader_auth import DataContext
    from src.artifacts import compute

    _no_hold(monkeypatch)
    metrics["approve"](max_age_s=60 if state == "data_too_old" else 3600)
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])
    if state == "verified_narrowed":
        runner.default = FakeResult(row_scope={"policied_tables": ["subs_tbl"]})
    if state == "provenance_unknown":
        sync_states.states.clear()
    if state == "lapsed":
        metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    verified = DataContext(
        artifact=pub, user=dict(VIEWER), level="read", claims={"ver": pub["head_version"]}, current_version=1
    )
    line = compute.ArtifactCompute(runs.live).compute_one(
        compute.ComputeContext.for_reader(verified, _agent_request()), NAME, purpose="open"
    )
    agent = _agent_open(runs.live, pub)
    ArtifactQueryResult.model_validate(agent)
    shown = agent["verification"]
    assert (shown["status"], shown["reason"]) == (line.meta.verification["status"], line.meta.verification["reason"])
    if state == "lapsed":
        assert shown["status"] == "lapsed" and agent["rows"] == [] and agent["error"]
        return
    wire = line.answer["verification"]
    unlike = ("checked_at",)
    assert {k: v for k, v in shown.items() if k not in unlike} == {k: v for k, v in wire.items() if k not in unlike}
    assert agent["rows"] == line.answer["rows"]
    assert agent["as_of"] == (wire.get("data_as_of") or agent["refreshed_at"])


def test_r10_a_filtered_agent_run_answers_at_once_and_its_key_never_reads_back_older_rows(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from app.api.artifacts_models import ArtifactFilteredRun
    from src.artifacts import agent_access

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    _status, legacy, plan = runs.admit(
        pub, NAME, {"country": ["CZ"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2"
    )
    runner.default = FakeResult(rows=[[42]])
    fresh = _agent_variant(runs, pub, {"country": ["CZ"]})
    ArtifactFilteredRun.model_validate(fresh)
    assert (fresh["status"], fresh["rows"], fresh["run_key"]) == (
        "ready",
        [[42]],
        agent_access.FRESH_RUN_PREFIX + plan.run_key,
    )
    assert fresh["filters"] == legacy["filters"] and fresh["computed_at"]
    assert fresh["verification"]["status"] == legacy["verification"]["status"]
    assert not {"result_url", "expires_at", "result_id", "max_wait_s"} & fresh.keys()
    kept = runs.result(pub, NAME, plan.run_key, viewer=VIEWER, reader=VIEWER)
    assert kept["status"] == "ready" and kept["rows"] == legacy["rows"] != fresh["rows"]
    with pytest.raises(ArtifactError) as unknown:
        runs.result(pub, NAME, fresh["run_key"], viewer=VIEWER, reader=VIEWER)
    assert unknown.value.code == "run_not_found"
    runner.results[runner.calls[-1]["sql"]] = RuntimeError("warehouse down")
    failed = _agent_variant(runs, pub, {"country": ["CZ"]})
    ArtifactFilteredRun.model_validate(failed)
    assert (failed["status"], failed["error_code"]) == ("failed", "query_failed")
    assert failed["error"] and "rows" not in failed and failed["result_duration_ms"] is None
    assert failed["filters"] == fresh["filters"] and failed["computed_at"]


@pytest.mark.parametrize("case", ["filter_not_allowed", "no_filters", "busy", "slots", "quota"])
def test_r8_a_filtered_agent_run_refused_before_it_runs_is_an_http_error_and_costs_nothing(
    svc, repos, metrics, runs, runner, limits, monkeypatch, direct_switch, case
):
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute
    from src.artifacts.live_data import _ViewerQueryBusy

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    filters = (
        {"region": ["EMEA"]} if case == "filter_not_allowed" else None if case == "no_filters" else {"country": ["CZ"]}
    )
    held: list[str] = []
    if case == "busy":
        held = [compute.admit("u2") for _ in range(MAX_ACTIVE_PER_READER)]
    if case == "slots":

        def busy(*args, **kwargs):
            raise _ViewerQueryBusy(4, 60)

        monkeypatch.setattr(compute._VIEWER_QUERY_SLOTS, "hold", busy)
    if case == "quota":
        limits["max_filtered_runs_per_identity_per_hour"] = 1
        _agent_variant(runs, pub, {"country": ["DE"]})
        runner.calls.clear()
    before = _variant_counts(repos, pub)
    try:
        with pytest.raises(ArtifactError) as refused:
            _agent_variant(runs, pub, filters)
    finally:
        for admission in held:
            compute.release(admission)
    assert (refused.value.status, refused.value.code) == {
        "filter_not_allowed": (403, "filter_not_allowed"),
        "no_filters": (422, "no_filters"),
        "busy": (429, "direct_open_busy"),
        "slots": (503, "query_slots_busy"),
        "quota": (429, "filtered_runs_quota_exhausted"),
    }[case]
    if case != "slots":
        assert _variant_counts(repos, pub) == before and runner.calls == []
    assert compute.admitted() == 0


def test_r9_agent_variants_keep_the_artifact_wide_hourly_limit(
    svc, repos, metrics, runs, runner, limits, monkeypatch, direct_switch
):
    _no_hold(monkeypatch)
    limits["max_filtered_runs_per_hour"] = 2
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    assert _agent_variant(runs, pub, {"country": ["CZ"]})["status"] == "ready"
    runs.admit(pub, NAME, {"country": ["DE"]}, None, viewer=VIEWER, reader=VIEWER, requested_by="u2")
    with pytest.raises(ArtifactError) as capped:
        _agent_variant(runs, pub, {"country": ["FR"]})
    assert (capped.value.status, capped.value.code) == (429, "filtered_runs_quota_exhausted")
    assert _variant_counts(repos, pub)[2] == 2 and len(runner.calls) == 2


def test_r13_a_filtered_agent_run_touches_no_ledger_and_no_filtered_run_store(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    guard = _forbid_ledger(runs.live, monkeypatch)
    assert _agent_variant(runs, pub, {"country": ["CZ"]})["status"] == "ready"
    assert guard.touched == []


def test_r14_an_abandoned_filtered_run_frees_its_slot_and_a_retry_costs_again(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _VIEWER_QUERY_SLOTS

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    from tests.artifacts.test_compute import _leave_after_admission

    cancel = _leave_after_admission(monkeypatch)
    with pytest.raises(ArtifactError) as abandoned:
        _agent_variant(runs, pub, {"country": ["CZ"]}, cancel=cancel)
    assert abandoned.value.code == "compute_cancelled" and runner.calls == []
    assert compute.admitted() == 0 and _VIEWER_QUERY_SLOTS.total_held() == 0
    assert _variant_counts(repos, pub)[2] == 0
    assert _agent_variant(runs, pub, {"country": ["CZ"]})["status"] == "ready"
    assert _variant_counts(repos, pub) == (2, 2, 1)


@pytest.mark.parametrize("change", ["table_access", "owner_policy"])
def test_r15_access_removed_while_a_filtered_agent_run_runs_sends_no_rows(
    svc, repos, metrics, runs, runner, access, monkeypatch, direct_switch, change
):
    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    plain_run = runner.run

    def run(sql, **kwargs):
        if change == "table_access":
            access.denied.add(("u2", "subs_tbl"))
        else:
            metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    answered = _agent_variant(runs, pub, {"country": ["CZ"]})
    assert answered["status"] == "failed" and "rows" not in answered
    assert answered["error_code"] == ("access_denied" if change == "table_access" else "filter_not_allowed")


def test_r1_with_the_switch_off_a_filtered_agent_run_takes_the_kept_path(
    svc, repos, metrics, runs, runner, monkeypatch
):
    from src.artifacts.filtered_runs import FilteredRuns

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")

    def planned(*args, **kwargs):
        raise AssertionError("the switch is off; the agent run must not plan a fresh run")

    monkeypatch.setattr(FilteredRuns, "plan", planned)
    assert _agent_variant(runs, pub, {"country": ["CZ"]}) is None
    assert runner.calls == [] and _variant_counts(repos, pub) == (0, 0, 0)


def test_the_core_alone_audits_a_filtered_agent_run_and_the_request_counts_its_row(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    import contextvars

    from app.artifacts.reader_auth import DataContext
    from src import audit_context
    from src.artifacts import compute

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    rows: list[dict] = []

    def log_safe(**kwargs):
        rows.append(kwargs)
        audit_context.mark_audit_written()

    monkeypatch.setattr("src.audit_helpers.log_safe", log_safe)

    def agent() -> int:
        audit_context.begin_request_write_tracking()
        _agent_variant(runs, pub, {"country": ["CZ"]})
        return audit_context.audit_written_count()

    def reader_host() -> int:
        audit_context.begin_request_write_tracking()
        verified = DataContext(
            artifact=pub, user=dict(VIEWER), level="read", claims={"ver": pub["head_version"]}, current_version=1
        )
        compute.ArtifactCompute(runs.live).compute_one(
            compute.ComputeContext.for_reader(verified, _agent_request()),
            {"name": NAME, "filters": {"country": ["DE"]}},
            purpose="filter",
        )
        return audit_context.audit_written_count()

    assert contextvars.copy_context().run(agent) == 1
    assert contextvars.copy_context().run(reader_host) == 0
    assert [(row["action"], row["params"]["surface"]) for row in rows] == [
        ("artifact.data.filtered_run", "agent_api"),
        ("artifact.data.filtered_run", "reader_host"),
    ]
    assert rows[0]["params"]["status"] == "ready"


def test_an_agent_run_refused_after_the_hour_turned_gives_back_the_hour_it_was_charged_in(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE_PER_READER
    from src.artifacts import compute, filtered_runs

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    moments = iter([datetime(2026, 12, 3, 10, 59, 59, tzinfo=UTC)])
    monkeypatch.setattr(filtered_runs, "_now", lambda: next(moments, datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)))
    held = [compute.admit("u2") for _ in range(MAX_ACTIVE_PER_READER)]
    try:
        with pytest.raises(ArtifactError) as busy:
            _agent_variant(runs, pub, {"country": ["CZ"]})
    finally:
        for admission in held:
            compute.release(admission)
    assert busy.value.code == "direct_open_busy"
    read = repos["pub"].read_counter
    assert (read("filtered_runs", pub["id"], "2026-12-03T10"), read("filtered_runs", pub["id"], "2026-12-03T11")) == (
        0,
        0,
    )


def test_an_agent_run_that_never_executed_gives_back_its_artifact_hour(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from src.artifacts import compute
    from src.artifacts.live_data import _ViewerQueryBusy

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")

    def busy(*args, **kwargs):
        raise _ViewerQueryBusy(4, 60)

    monkeypatch.setattr(compute._VIEWER_QUERY_SLOTS, "hold", busy)
    with pytest.raises(ArtifactError) as refused:
        _agent_variant(runs, pub, {"country": ["CZ"]})
    assert (refused.value.status, refused.value.code) == (503, "query_slots_busy")
    assert _variant_counts(repos, pub)[2] == 0 and runner.calls == []


def test_a_filter_revoked_between_the_two_plans_is_refused_as_the_first_plan_would_and_costs_no_hour(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from src.artifacts.filtered_runs import FilteredRuns

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")
    planned = FilteredRuns.plan

    def plan_then_revoke(self, *args, **kwargs):
        made = planned(self, *args, **kwargs)
        metrics["policies"].set_filter_policy(METRIC_ID, [], False, "u1")
        return made

    monkeypatch.setattr(FilteredRuns, "plan", plan_then_revoke)
    with pytest.raises(ArtifactError) as refused:
        _agent_variant(runs, pub, {"country": ["CZ"]})
    assert (refused.value.status, refused.value.code) == (403, "filter_not_allowed")
    assert _variant_counts(repos, pub)[2] == 0 and runner.calls == []


def test_a_base_metric_read_resolves_and_reports_one_run_date(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from src.artifacts import compute, live_data, verified_metrics

    _no_hold(monkeypatch)
    metrics["approve"]()
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])
    started = datetime.now(UTC)
    later = started + timedelta(days=1)

    class Started(datetime):
        @classmethod
        def now(cls, tz=None):
            return started

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    clocks: list = []
    resolve = verified_metrics.resolve_for_run

    def seen(query, clock, *args, **kwargs):
        clocks.append(clock)
        return resolve(query, clock, *args, **kwargs)

    monkeypatch.setattr(verified_metrics, "resolve_for_run", seen)
    monkeypatch.setattr(compute, "datetime", Started)
    monkeypatch.setattr(live_data, "datetime", Later)
    served = _agent_open(runs.live, pub)
    assert clocks and {clock.date() for clock in clocks} == {started.date()}
    assert served.get("run_date") in (None, started.date().isoformat())


def test_a_run_refused_after_its_sql_resolved_but_before_it_executed_gives_back_its_artifact_hour(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")

    def unresolvable(sql, viewer):
        raise RuntimeError("the catalog is unreachable")

    monkeypatch.setattr(runs.live, "_dependencies", unresolvable)
    answered = _agent_variant(runs, pub, {"country": ["CZ"]})
    assert (answered["status"], answered["error_code"]) == ("failed", "tables_unverified")
    assert runner.calls == [] and _variant_counts(repos, pub)[2] == 0


def test_a_run_whose_answer_is_lost_after_the_query_ran_keeps_its_artifact_hour(
    svc, repos, metrics, runs, runner, monkeypatch, direct_switch
):
    from src.artifacts import compute

    _no_hold(monkeypatch)
    pub = _filterable_artifact(svc, repos, metrics, mode="viewer")

    def lost(self, *args, **kwargs):
        raise RuntimeError("the answer could not be encoded")

    monkeypatch.setattr(compute.ArtifactCompute, "_compute_line", lost)
    with pytest.raises(ArtifactError) as dropped:
        _agent_variant(runs, pub, {"country": ["CZ"]})
    assert dropped.value.code == "compute_cancelled" and len(runner.calls) == 1
    assert _variant_counts(repos, pub)[2] == 1
