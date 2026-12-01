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
