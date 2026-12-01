"""Cached viewer rows are re-validated against what execution would allow NOW.

Round-2 review findings R2 and R3, pinned without Postgres: the live-data
service is driven with in-memory repositories, a fake runner and a fake
cache, and — for R2 — the REAL dependency resolver
(:func:`app.api.query.resolve_table_dependencies`) over a fake registry, so
the test exercises the same path matchers the execution gates use.

R2: a query that reads a remote table through its PHYSICAL path
(``bq."dataset"."table"``) used to resolve to no dependencies at all, so a
revoked grant kept being answered out of the cache. Unresolvable references
must deny, never mean "no dependencies".

R3: an access-policy failure (``policy_error``, an HTTP 500 from the query
layer) used to count as transient — the previous rows were kept and their
cache life renewed on every failed refresh. It is now an authorization
failure, kept rows never outlive their original expiry, and a change of the
policy revision (policy body, the viewer's groups or email) withholds rows
produced under the old one.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException

from app.api.query import UnresolvedTableDependency, resolve_table_dependencies
from app.coordination.memory import MemoryCoordinationBackend
from src.artifacts.live_data import LiveDataService, _is_authorization_failure
from tests.helpers.analytics_catalog import GateCatalog

# -- a registry with physical paths that differ from ids and names ----------

REGISTRY = [
    {"id": "orders", "name": "orders", "source_type": "keboola", "query_mode": "local"},
    {
        "id": "warehouse_report",
        "name": "friendly_report",
        "source_type": "bigquery",
        "query_mode": "remote",
        "bucket": "private_dataset",
        "source_table": "physical_payroll",
    },
    {
        "id": "sf_accounts",
        "name": "accounts_view",
        "source_type": "snowflake",
        "query_mode": "remote",
        "bucket": "CRM",
        "source_table": "ACCOUNTS",
    },
    {
        "id": "kbc_deals",
        "name": "deals_view",
        "source_type": "keboola",
        "query_mode": "local",
        "bucket": "in.c-crm",
        "source_table": "deals",
    },
    {
        "id": "dbx_sales",
        "name": "sales_view",
        "source_type": "databricks",
        "query_mode": "remote",
        "bucket": "finance",
        "source_table": "sales",
    },
]


class FakeRegistry:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = list(rows if rows is not None else REGISTRY)

    def list_all(self) -> list[dict]:
        return self.rows

    def find_by_bq_path(self, bucket: str, source_table: str) -> dict | None:
        for r in self.rows:
            if (
                r.get("source_type") == "bigquery"
                and (r.get("bucket") or "").lower() == bucket.lower()
                and (r.get("source_table") or "").lower() == source_table.lower()
            ):
                return r
        return None


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture(autouse=True)
def _databricks_settings(monkeypatch):
    monkeypatch.setattr(
        "connectors.databricks.semantic_layer.resolve_databricks_settings",
        lambda: {"catalog": "main"},
    )


# -- the resolver (R2) -------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ('SELECT * FROM bq."private_dataset"."physical_payroll"', ["warehouse_report"]),
        ("SELECT * FROM bq.private_dataset.physical_payroll", ["warehouse_report"]),
        ('SELECT * FROM bq/*x*/."private_dataset"."physical_payroll"', ["warehouse_report"]),
        ("SELECT * FROM `example-project.private_dataset.physical_payroll`", ["warehouse_report"]),
        ("SELECT * FROM friendly_report", ["warehouse_report"]),
        ('SELECT * FROM sf."crm"."accounts"', ["sf_accounts"]),
        ('SELECT * FROM kbc."in.c-crm"."deals"', ["kbc_deals"]),
        ("SELECT * FROM orders", ["orders"]),
        ('SELECT * FROM dbx."finance"."sales"', ["dbx_sales"]),
        ("SELECT * FROM sales_view s JOIN main.finance.sales t USING (id)", ["dbx_sales"]),
        ("SELECT 1 AS n", []),
    ],
)
def test_physical_paths_resolve_to_their_registry_ids(registry, sql, expected):
    assert sorted(resolve_table_dependencies(sql, catalog=registry)) == sorted(expected)


class _FakeAnalytics:
    """The analytics catalog as ``_databricks_attach_views_available`` sees it."""

    def __init__(self, views: list[str]) -> None:
        self._views = views

    def execute(self, _sql: str):
        return self

    def close(self) -> None:
        return None

    def fetchall(self) -> list[tuple[str]]:
        return [(v,) for v in self._views]


@pytest.fixture
def uc_attach(monkeypatch, registry):
    """Unity Catalog ATTACH on: DuckDB holds a master view per Databricks
    remote row, so execution runs a mixed join locally (round-3 review #2)."""

    def install(views: list[str]) -> None:
        monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(_FakeAnalytics(views), views=views))
        monkeypatch.setattr("src.repositories.table_registry_repo", lambda: registry)

    return install


def test_a_databricks_attach_join_with_a_local_table_resolves_both_ids(registry, uc_attach):
    uc_attach(["sales_view", "orders"])
    sql = "SELECT * FROM sales_view JOIN orders USING (id)"
    assert sorted(resolve_table_dependencies(sql, catalog=registry)) == ["dbx_sales", "orders"]


def test_a_databricks_join_with_a_local_table_without_attach_fails_closed(registry, uc_attach):
    # No master view for the Databricks row: execution refuses the statement
    # (`remote_cross_source_unsupported`), so the resolver must not vouch for it.
    uc_attach(["orders"])
    with pytest.raises(UnresolvedTableDependency):
        resolve_table_dependencies("SELECT * FROM sales_view JOIN orders USING (id)", catalog=registry)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM sales_view JOIN orders USING (id) JOIN main.hr.payroll USING (id)",
        "SELECT * FROM sales_view JOIN orders USING (id) JOIN some_source.secret USING (id)",
    ],
)
def test_an_unknown_reference_in_a_databricks_attach_join_still_fails_closed(registry, uc_attach, sql):
    uc_attach(["sales_view", "orders"])
    with pytest.raises(UnresolvedTableDependency):
        resolve_table_dependencies(sql, catalog=registry)


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM bq."other_dataset"."secret"',
        "SELECT * FROM `example-project.other_dataset.secret`",
        'SELECT * FROM sf."hr"."salaries"',
        'SELECT * FROM kbc."in.c-hr"."salaries"',
        "SELECT * FROM keboola.main.orders",
        "SELECT * FROM some_source.orders",
        'SELECT * FROM dbx."hr"."payroll"',
        "SELECT * FROM sales_view JOIN main.hr.payroll USING (id)",
    ],
)
def test_a_reference_the_registry_cannot_account_for_raises(registry, sql):
    with pytest.raises(UnresolvedTableDependency):
        resolve_table_dependencies(sql, catalog=registry)


# -- the service, in memory --------------------------------------------------


class FakeRepo:
    def get_version(self, artifact_id: str, number: int) -> dict:
        return {"queries_key": "q.json"}


class FakeDataRepo:
    engine = type("E", (), {"begin": staticmethod(contextlib.nullcontext)})()

    def lock_viewer_cache(self, conn, key: str) -> None:
        return None


class LockTrackingDataRepo:
    def __init__(self) -> None:
        self.held = False
        self.engine = self

    @contextlib.contextmanager
    def begin(self):
        try:
            yield None
        finally:
            self.held = False

    def lock_viewer_cache(self, conn, key: str) -> None:
        self.held = True


class FakeStore:
    def __init__(self, queries: list[dict]) -> None:
        self.queries = queries

    def get_bytes(self, key: str) -> bytes | None:
        return json.dumps({"schema": 1, "queries": self.queries}).encode() if key == "q.json" else None


class FakeCache(MemoryCoordinationBackend):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    def kv_set(self, key: str, value: str, ttl_s: int | None = None) -> None:
        self.values[key] = value
        self.ttls[key] = ttl_s

    def kv_get(self, key: str) -> str | None:
        return self.values.get(key)

    def payload(self) -> dict:
        catalog = json.loads(next(v for k, v in self.values.items() if k.startswith("artdata:")))
        for entry in catalog["results"].values():
            record = self.values.get(f"artvr-r:{entry.get('result_id')}")
            entry["rows"] = json.loads(record)["rows"] if record else []
        return catalog


@dataclass
class FakeResult:
    columns: list = field(default_factory=lambda: ["salary"])
    rows: list = field(default_factory=lambda: [[100000]])
    truncated: bool = False


class FakeRunner:
    def __init__(self) -> None:
        self.outcome: Any = FakeResult()
        self.calls = 0

    def run(
        self, sql: str, *, user: dict, max_rows: int, timeout_s: int, shared_identity: bool = False, http_request=None
    ):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class Access:
    def __init__(self) -> None:
        self.denied: set[str] = set()

    def can_read(self, user: dict, table_id: str) -> bool:
        return table_id not in self.denied


class Policies:
    def __init__(self) -> None:
        self.revision: dict[str, str | None] = {}

    def fingerprint(self, table_id: str, user: dict) -> str | None:
        return self.revision.get(table_id)


VIEWER = {"id": "u2", "email": "b@example.com"}
PAYROLL_SQL = 'SELECT * FROM bq."private_dataset"."physical_payroll"'
ARTIFACT = {
    "id": "a1",
    "data_mode": "viewer",
    "head_version": 1,
    "share_generation": 0,
    "refresh_min_interval_s": 3600,
    "remote_allowed": True,
}


@pytest.fixture
def world(registry):
    cache, runner, access, policies = FakeCache(), FakeRunner(), Access(), Policies()

    def build(
        *, sql: str = PAYROLL_SQL, resolver=None, data_repo=None, retention_s: int | None = None
    ) -> LiveDataService:
        limits = {"min_refresh_interval_s": 60, "max_refreshes_per_day": 0, "max_result_bytes": 0}
        if retention_s is not None:
            limits["viewer_result_retention_s"] = retention_s
        return LiveDataService(
            repo=FakeRepo(),
            data_repo=data_repo or FakeDataRepo(),
            store=FakeStore([{"name": "payroll", "sql": sql}]),
            runner=runner,
            cache=cache,
            limits=limits,
            catalog_repo=registry,
            table_access=access.can_read,
            dependency_resolver=resolver,
            policy_fingerprint=policies.fingerprint,
        )

    return {"build": build, "cache": cache, "runner": runner, "access": access, "policies": policies}


def _rows(live: LiveDataService) -> list:
    return (live.snapshot(ARTIFACT, "payroll", viewer=VIEWER) or {}).get("rows")


def _age(cache: FakeCache, seconds: int) -> None:
    """Move every stamp of the cached entry into the past (expiry included)."""
    for key, raw in list(cache.values.items()):
        payload = json.loads(raw)

        def back(stamp):
            return (datetime.fromisoformat(stamp) - timedelta(seconds=seconds)).isoformat() if stamp else stamp

        payload["refreshed_at"] = back(payload.get("refreshed_at"))
        for result in (payload.get("results") or {}).values():
            for name in ("refreshed_at", "last_attempt_at", "expires_at"):
                if name in result:
                    result[name] = back(result[name])
        cache.values[key] = json.dumps(payload)


def _elapse(cache: FakeCache, seconds: int) -> None:
    _age(cache, seconds)
    for key, ttl in list(cache.ttls.items()):
        if ttl is not None and ttl <= seconds:
            cache.values.pop(key, None)
            cache.ttls.pop(key, None)
        elif ttl is not None:
            cache.ttls[key] = ttl - seconds


def _catalog_ttl(cache: FakeCache) -> int | None:
    return next(ttl for key, ttl in cache.ttls.items() if key.startswith("artdata:"))


def _expires_in(cache: FakeCache) -> float:
    expires = datetime.fromisoformat(cache.payload()["results"]["payroll"]["expires_at"])
    return (expires - datetime.now(UTC)).total_seconds()


def _policy_error() -> HTTPException:
    return HTTPException(status_code=500, detail={"reason": "policy_error", "table": "warehouse_report"})


# -- R2: remote physical paths are re-checked ---------------------------------


def test_a_physical_path_result_records_its_registry_id_at_refresh(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    entry = world["cache"].payload()["results"]["payroll"]
    assert entry["tables"] == ["warehouse_report"]
    assert entry["policies"] == {"warehouse_report": None}


def test_revoking_the_grant_behind_a_physical_path_withholds_the_cached_rows(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _rows(live) == [[100000]]

    world["access"].denied.add("warehouse_report")
    snapshot = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["last_error"]
    manifest = live.manifest_for(ARTIFACT, viewer=VIEWER)["queries"][0]
    assert manifest["row_count"] == 0 and manifest["last_error"]
    # Withheld rows do not hold the refresh back behind the cadence.
    assert live.next_allowed_at(ARTIFACT, VIEWER) is None


def test_cached_rows_whose_tables_can_no_longer_be_resolved_are_withheld(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    # The registry row is gone: the stored id is still checked, and the
    # statement itself no longer resolves -- both deny.
    registry_less = LiveDataService(
        repo=FakeRepo(),
        data_repo=FakeDataRepo(),
        store=FakeStore([{"name": "payroll", "sql": PAYROLL_SQL}]),
        runner=world["runner"],
        cache=world["cache"],
        limits={"min_refresh_interval_s": 60, "max_refreshes_per_day": 0},
        catalog_repo=FakeRegistry([]),
        table_access=world["access"].can_read,
        policy_fingerprint=world["policies"].fingerprint,
    )
    snapshot = registry_less.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert snapshot["rows"] == [] and "could not be verified" in snapshot["last_error"]


def test_a_statement_whose_tables_cannot_be_resolved_caches_no_rows(world):
    def unresolvable(sql: str) -> list[str]:
        raise UnresolvedTableDependency("x.y.z")

    live = world["build"](resolver=unresolvable)
    out = live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert out["results"]["payroll"]["rows"] == []
    assert world["runner"].calls == 0
    assert world["cache"].payload()["results"]["payroll"]["rows"] == []


def test_an_entry_without_stored_dependencies_is_not_served(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    key, raw = next((k, v) for k, v in world["cache"].values.items() if k.startswith("artdata:"))
    payload = json.loads(raw)
    del payload["results"]["payroll"]["tables"]
    world["cache"].values[key] = json.dumps(payload)
    assert _rows(live) == []


def test_no_lookup_needing_a_database_connection_runs_while_the_viewer_cache_lock_is_held(world, registry, monkeypatch):
    data_repo = LockTrackingDataRepo()
    under_lock: list[str] = []

    def tracked(name, fn):
        def call(*args, **kwargs):
            if data_repo.held:
                under_lock.append(name)
            return fn(*args, **kwargs)

        return call

    world["access"].can_read = tracked("table_access", world["access"].can_read)
    world["policies"].fingerprint = tracked("policy_fingerprint", world["policies"].fingerprint)
    registry.list_all = tracked("catalog", registry.list_all)
    monkeypatch.setattr(FakeRepo, "get_version", tracked("artifact_version", FakeRepo.get_version))
    live = world["build"](data_repo=data_repo)

    assert live.refresh_viewer(ARTIFACT, viewer=VIEWER)["refreshed"] is True
    _age(world["cache"], 3700)
    run = world["runner"].run

    def a_newer_run_commits_meanwhile(*args, **kwargs):
        _age(world["cache"], -3700 - 86400)
        return run(*args, **kwargs)

    world["runner"].run = a_newer_run_commits_meanwhile
    out = live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert out["refreshed"] is False and out["results"]["payroll"]["rows"] == [[100000]]
    assert under_lock == []


# -- R3: policy failures, expiry and the policy revision ---------------------


def test_a_policy_error_is_an_authorization_failure():
    assert _is_authorization_failure(_policy_error())
    assert _is_authorization_failure(HTTPException(status_code=500, detail={"reason": "policy_mapping_empty"}))
    assert not _is_authorization_failure(HTTPException(status_code=500, detail="warehouse down"))


def test_a_policy_error_on_refresh_evicts_the_cached_rows(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    _age(world["cache"], 3700)  # past the cadence, before the expiry

    world["runner"].outcome = _policy_error()
    out = live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    payroll = out["results"]["payroll"]
    assert payroll["rows"] == [] and payroll["refreshed_at"] is None
    assert "access policy" in payroll["error"] and "policy_error" in payroll["error"]
    assert world["cache"].payload()["results"]["payroll"]["rows"] == []
    assert _rows(live) == []


def test_a_transient_failure_keeps_rows_only_until_their_original_expiry(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    original = world["cache"].payload()["results"]["payroll"]["expires_at"]

    world["runner"].outcome = RuntimeError("warehouse is down")
    for failures in (1, 2):
        _age(world["cache"], 3700)
        live.refresh_viewer(ARTIFACT, viewer=VIEWER)
        carried = world["cache"].payload()["results"]["payroll"]
        assert carried["rows"] == [[100000]] and carried["error"]
        expected = datetime.fromisoformat(original) - timedelta(seconds=3700 * failures)
        assert carried["expires_at"] == expected.isoformat()
        assert _catalog_ttl(world["cache"]) <= int((expected - datetime.now(UTC)).total_seconds()) + 1
        assert _rows(live) == [[100000]]

    _age(world["cache"], 259200)
    assert _rows(live) is None
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert world["cache"].payload()["results"]["payroll"]["rows"] == []


def test_a_plain_result_is_kept_past_two_cadences_and_is_still_due(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _catalog_ttl(world["cache"]) == 259200 and _expires_in(world["cache"]) > 259000

    _elapse(world["cache"], 3 * 3600)
    assert _rows(live) == [[100000]]
    query = live.manifest_for(ARTIFACT, viewer=VIEWER)["queries"][0]
    assert query["refreshed_at"] and query["run_date"] == datetime.now(UTC).date().isoformat()
    assert live.next_allowed_at(ARTIFACT, VIEWER) is None


def test_with_retention_off_a_plain_result_lives_two_cadences_as_before(world):
    live = world["build"](retention_s=0)
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _catalog_ttl(world["cache"]) == 7200 and _expires_in(world["cache"]) <= 7200

    _elapse(world["cache"], 3700)
    world["runner"].outcome = RuntimeError("warehouse is down")
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    carried = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert carried["rows"] == [[100000]] and carried["last_error"]

    _elapse(world["cache"], 3600)
    assert live.snapshot(ARTIFACT, "payroll", viewer=VIEWER) is None


def test_lowering_retention_applies_to_kept_results_at_once(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    live.limits["viewer_result_retention_s"] = 0

    _elapse(world["cache"], 3700)
    assert _rows(live) == [[100000]]
    _elapse(world["cache"], 3600)
    assert live.snapshot(ARTIFACT, "payroll", viewer=VIEWER) is None
    assert live.next_allowed_at(ARTIFACT, VIEWER) is None


def test_a_result_over_a_table_with_a_row_policy_keeps_two_cadences(world):
    world["policies"].revision["warehouse_report"] = "rev-1"
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _catalog_ttl(world["cache"]) == 7200 and _expires_in(world["cache"]) <= 7200

    _elapse(world["cache"], 7300)
    assert live.snapshot(ARTIFACT, "payroll", viewer=VIEWER) is None


def test_a_revoked_grant_withholds_a_kept_result_within_retention(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    _elapse(world["cache"], 3 * 3600)
    assert _rows(live) == [[100000]]

    world["access"].denied.add("warehouse_report")
    snapshot = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["last_error"]


def _run_on_an_earlier_day(cache: FakeCache, day: str) -> None:
    for key, raw in list(cache.values.items()):
        if key.startswith("artdata:"):
            payload = json.loads(raw)
            payload["results"]["payroll"]["run_date"] = day
            cache.values[key] = json.dumps(payload)


@pytest.mark.parametrize("retention_s", [None, 0])
def test_a_result_from_an_earlier_day_is_labelled_with_its_day_and_due(world, retention_s):
    live = world["build"](retention_s=retention_s)
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    _run_on_an_earlier_day(world["cache"], yesterday)

    snapshot = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    query = live.manifest_for(ARTIFACT, viewer=VIEWER)["queries"][0]
    assert live.next_allowed_at(ARTIFACT, VIEWER) is None
    if retention_s is None:
        assert snapshot["rows"] == [[100000]] and snapshot["run_date"] == yesterday
        assert query["run_date"] == yesterday and query["refreshed_at"]
    else:
        assert snapshot is None and query["refreshed_at"] is None


def test_a_changed_policy_revision_withholds_rows_produced_under_the_old_one(world):
    world["policies"].revision["warehouse_report"] = "rev-1"
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _rows(live) == [[100000]]

    # The policy body changed, or the viewer left a group the policy keys on.
    world["policies"].revision["warehouse_report"] = "rev-2"
    snapshot = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert snapshot["rows"] == [] and "policy" in snapshot["last_error"]
    assert live.next_allowed_at(ARTIFACT, VIEWER) is None

    # A refresh under the new revision serves again.
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _rows(live) == [[100000]]


def test_a_policy_attached_after_the_refresh_withholds_the_rows(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    world["policies"].revision["warehouse_report"] = "rev-new"
    assert _rows(live) == []


def test_a_policy_revision_that_cannot_be_computed_withholds_the_rows(world):
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)

    def broken(table_id: str, user: dict) -> str | None:
        raise RuntimeError("registry unavailable")

    live._policy_fingerprint = broken
    assert _rows(live) == []


def test_rows_computed_before_a_time_bound_of_the_rule_are_withheld_after_it(world, registry):
    bound = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    rule = f"SELECT * FROM friendly_report WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '{bound}'"
    registry.rows = [{**r, "access_policy_sql": rule} if r["id"] == "warehouse_report" else r for r in registry.rows]
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    assert _rows(live) == [[100000]]

    _age(world["cache"], 3600)
    snapshot = live.snapshot(ARTIFACT, "payroll", viewer=VIEWER)
    assert snapshot["rows"] == [] and "time limit" in snapshot["last_error"]


def test_a_personal_result_past_a_time_bound_reads_as_withheld_not_failed(world, registry):
    from src.artifacts.reader_data_status import query_states, summarise

    bound = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    rule = f"SELECT * FROM friendly_report WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '{bound}'"
    registry.rows = [{**r, "access_policy_sql": rule} if r["id"] == "warehouse_report" else r for r in registry.rows]
    live = world["build"]()
    live.refresh_viewer(ARTIFACT, viewer=VIEWER)
    _age(world["cache"], 3600)

    manifest = live.manifest_for(ARTIFACT, viewer=VIEWER)
    entry = {q["name"]: q for q in manifest["queries"]}["payroll"]
    assert entry["withheld"] is True and entry["row_count"] == 0
    assert (entry["result_duration_ms"], entry["last_attempt_duration_ms"], entry["last_attempt_status"]) == (
        None,
        None,
        None,
    )
    status = {q["name"]: q for q in query_states(manifest)}["payroll"]
    assert (status["state"], status["row_count"]) == ("withheld", None)
    lists = summarise(manifest)
    assert "payroll" in lists["withheld"] and "payroll" not in lists["failed_updates"]


def test_a_prepared_action_input_is_denied_once_a_time_bound_of_the_rule_passed(world, registry):
    bound = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    rule = f"SELECT * FROM friendly_report WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '{bound}'"
    registry.rows = [{**r, "access_policy_sql": rule} if r["id"] == "warehouse_report" else r for r in registry.rows]
    live = world["build"]()
    binding = {
        "tables": ["warehouse_report"],
        "policies": {"warehouse_report": None},
        "computed_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    assert "time limit" in (live.entitlement_denial(VIEWER, binding) or "")
    assert live.entitlement_denial(VIEWER, {**binding, "computed_at": datetime.now(UTC).isoformat()}) is None
