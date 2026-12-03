"""``LiveDataService`` — whose authority runs the SQL, and what is kept.

Postgres-backed (every ``artifacts*`` table is PG-only under the A3
ratchet) with three doubles: a :class:`tests.artifacts.fakes.FakeObjectStore`
for the snapshot objects, a fake query runner and an in-memory cache. A real
runner wants an analytics DuckDB, a registry and a bucket, none of which say
anything about the four rules this class exists to get right: the identity a
query runs under, the author's cadence, the fencing on a superseded refresh,
and a failure keeping the last good data.
"""

from __future__ import annotations

import importlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa

from app.coordination.base import CoordinationUnavailable
from app.coordination.memory import MemoryCoordinationBackend
from src.artifacts.errors import ArtifactError
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper

HOST = "hub.agnes.example.com"

CATALOG = [
    {"id": "orders", "query_mode": "local"},
    {"id": "web_sessions", "query_mode": "remote"},
]

QUERIES = [
    {"name": "revenue", "sql": "SELECT 1 AS n FROM orders", "description": "money"},
    {"name": "regions", "sql": "SELECT 2 AS n FROM orders", "description": None},
]


# -- doubles -------------------------------------------------------------


@dataclass
class FakeResult:
    columns: list = field(default_factory=lambda: ["n"])
    rows: list = field(default_factory=lambda: [[1]])
    truncated: bool = False
    bytes_scanned: int | None = None
    row_scope: dict | None = None
    truncated_reason: str | None = None
    truncated_limit: int | None = None


class FakeRunner:
    """Records every call, so a test can assert WHICH user dict ran it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        #: name -> result or exception, keyed by the query's SQL.
        self.results: dict[str, Any] = {}
        self.default = FakeResult()

    def run(
        self,
        sql: str,
        *,
        user: dict,
        max_rows: int,
        timeout_s: int,
        shared_identity: bool = False,
        http_request: Any = None,
        inputs: Any = None,
    ):
        self.calls.append(
            {
                "sql": sql,
                "user": user,
                "max_rows": max_rows,
                "timeout_s": timeout_s,
                "shared_identity": shared_identity,
                "http_request": http_request,
                "inputs": inputs,
            }
        )
        outcome = self.results.get(sql, self.default)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeCache(MemoryCoordinationBackend):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def kv_set(self, key: str, value: str, ttl_s: int | None = None) -> None:
        self.values[key] = value
        self.ttls[key] = ttl_s

    def kv_get(self, key: str) -> str | None:
        return self.values.get(key)

    def kv_delete(self, key: str) -> str | None:
        return self.values.pop(key, None)


class FakeCatalog:
    def list_all(self):
        return CATALOG

    def list_by_source(self, source_type):
        return [r for r in self.list_all() if r.get("source_type") == source_type]

    def find_by_bq_path(self, dataset, table):
        return next((r for r in self.list_all() if r["id"] == table), None)


def _patch_catalog_factory(monkeypatch, factory) -> None:
    importlib.import_module("app.api.query")
    monkeypatch.setattr("src.repositories.table_registry_repo", factory, raising=False)


class FakeUsers:
    def __init__(self) -> None:
        self.rows = {
            "svc": {"id": "svc", "email": "svc@example.com", "active": True, "groups": ["Sales"]},
            "u2": {"id": "u2", "email": "b@example.com", "active": True, "groups": ["Reps"]},
            "gone": {"id": "gone", "email": "x@example.com", "active": False},
        }

    def get_by_id(self, user_id: str):
        return self.rows.get(user_id)


# -- fixtures ------------------------------------------------------------


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


def _seed(pg_engine) -> None:
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "a@example.com"), ("u2", "b@example.com"), ("svc", "svc@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def cache() -> FakeCache:
    return FakeCache()


@pytest.fixture
def limits() -> dict:
    from app.instance_config import artifacts_limits

    return artifacts_limits()


@pytest.fixture
def repos(pg_engine, monkeypatch):
    _upgrade(pg_engine)
    _seed(pg_engine)
    from src.repositories.artifact_data_pg import ArtifactDataPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    # The service resolves the catalog through the factory at call time.
    _patch_catalog_factory(monkeypatch, lambda: FakeCatalog())
    return {
        "pub": ArtifactsPgRepository(pg_engine),
        "data": ArtifactDataPgRepository(pg_engine),
    }


@pytest.fixture
def svc(repos, store, limits, live):
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    engine = repos["data"].engine
    return ArtifactsService(
        repo=repos["pub"],
        comments_repo=ArtifactCommentsPgRepository(engine),
        store=store,
        limits=limits,
        config={
            "enabled": True,
            "host": HOST,
            "external_access": "allow",
            "default_visibility": "instance",
            "reader_menu_default": True,
            "upload_grace_seconds": 900,
        },
        design_systems_repo=DesignSystemsPgRepository(engine),
        live_data=live,
    )


class FakeAudience:
    """The audience rule, switchable per test (default: covered)."""

    def __init__(self) -> None:
        self.ok = True

    def covers(self, artifact: dict) -> bool:
        return self.ok


class FakeAccess:
    """Table access per (user id, table id); everything readable by default."""

    def __init__(self) -> None:
        self.denied: set[tuple[str, str]] = set()

    def can_read(self, user: dict, table_id: str) -> bool:
        return (str(user.get("id")), table_id) not in self.denied


@pytest.fixture
def audience() -> FakeAudience:
    return FakeAudience()


@pytest.fixture
def access() -> FakeAccess:
    return FakeAccess()


@pytest.fixture
def live(repos, store, runner, cache, limits, audience, access, monkeypatch):
    from src.artifacts.live_data import LiveDataService

    service = LiveDataService(
        repo=repos["pub"],
        data_repo=repos["data"],
        store=store,
        runner=runner,
        cache=cache,
        limits=limits,
        users_repo=FakeUsers(),
        catalog_repo=FakeCatalog(),
        audience_check=audience.covers,
        table_access=access.can_read,
    )
    _patch_catalog_factory(monkeypatch, lambda: service.catalog)
    return service


def _artifact(svc, repos, *, mode: str, queries=QUERIES, **settings) -> dict:
    pub = svc.create(
        actor={"id": "u1"},
        title="t",
        content={"html": "<p>a</p>"},
        visibility="instance",
        instance_audience="everyone",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
        queries=queries,
    )
    fields = {"data_mode": mode, "refresh_min_interval_s": 3600}
    if mode == "shared":
        fields["data_identity_user_id"] = "svc"
    fields.update(settings)
    repos["pub"].set_data_settings(pub["id"], **fields)
    return repos["pub"].get(pub["id"])


VIEWER = {"id": "u2", "email": "b@example.com", "groups": ["Reps"]}


# -- the bundle carries the queries --------------------------------------


def test_the_version_bundle_stores_queries_json_with_its_hash(svc, repos, store):
    pub = _artifact(svc, repos, mode="none")
    version = repos["pub"].get_version(pub["id"], 1)
    assert version["queries_key"].endswith("/v1/queries.json")
    stored = json.loads(store.objects[version["queries_key"]])
    assert [q["name"] for q in stored["queries"]] == ["revenue", "regions"]
    assert len(version["queries_hash"]) == 64


def test_an_artifact_without_queries_keeps_a_null_key(svc, repos):
    pub = _artifact(svc, repos, mode="none", queries=None)
    version = repos["pub"].get_version(pub["id"], 1)
    assert version["queries_key"] is None and version["queries_hash"] is None


# -- shared refresh ------------------------------------------------------


def test_a_shared_refresh_runs_as_the_service_account_and_stores_objects(svc, repos, live, store, runner):
    pub = _artifact(svc, repos, mode="shared")
    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["refreshed"] is True
    assert out["generation"] == 1
    assert sorted(out["results"]) == ["regions", "revenue"]
    # Ran as the backing account, never as the person who pressed Refresh.
    assert {c["user"]["id"] for c in runner.calls} == {"svc"}
    assert {c["shared_identity"] for c in runner.calls} == {True}
    for name in ("revenue", "regions"):
        row = repos["data"].get(pub["id"], name)
        key = row["object_key"]
        # Immutable and run-qualified, so an overlapping run can never
        # overwrite the object a winner published.
        assert re.fullmatch(rf"artifacts/{pub['id']}/data/g1\.[0-9a-f]+\.[0-9a-f]+/{name}\.json", key)
        payload = json.loads(store.objects[key])
        assert payload["rows"] == [[1]]
        assert row["row_count"] == 1
        assert row["generation"] == 1
        assert row["refreshed_by"] == "svc"
        assert row["last_error"] is None


def test_a_second_refresh_claims_the_next_generation(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=60)
    assert live.refresh_shared(pub, actor_user_id="u1")["generation"] == 1
    _age_snapshots(repos, pub["id"], seconds=3600)
    assert live.refresh_shared(pub, actor_user_id="u1")["generation"] == 2
    assert repos["data"].latest_generation(pub["id"]) == 2


def test_a_refused_identity_is_never_downgraded_to_the_caller(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared", data_identity_user_id="gone")
    with pytest.raises(ArtifactError) as exc:
        live.refresh_shared(pub, actor_user_id="u1")
    assert exc.value.code == "data_identity_unavailable"
    assert runner.calls == []


def test_refreshing_the_wrong_mode_is_refused(svc, repos, live):
    pub = _artifact(svc, repos, mode="viewer")
    with pytest.raises(ArtifactError) as exc:
        live.refresh_shared(pub, actor_user_id="u1")
    assert exc.value.code == "data_mode_mismatch"


# -- cadence -------------------------------------------------------------


def _age_snapshots(repos, artifact_id: str, *, seconds: int) -> None:
    """Move every snapshot's ``refreshed_at`` into the past."""
    with repos["data"].engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_data_snapshots SET refreshed_at = refreshed_at - CAST(:s AS INTERVAL), "
                "last_attempt_at = last_attempt_at - CAST(:s AS INTERVAL) "
                "WHERE artifact_id = :pid"
            ),
            {"s": f"{seconds} seconds", "pid": artifact_id},
        )


def test_inside_the_cadence_a_refresh_returns_the_last_result_and_the_next_time(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    ran = len(runner.calls)

    again = live.refresh_shared(pub, actor_user_id="u1")
    assert again["refreshed"] is False
    assert again["generation"] == 1
    assert sorted(again["results"]) == ["regions", "revenue"]
    assert again["next_allowed_at"] is not None
    # A cadence refusal is an ANSWER, not an error, and it runs no SQL.
    assert len(runner.calls) == ran
    assert live.can_refresh(pub) is False


def test_the_cadence_expires_and_can_refresh_says_so(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=120)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.can_refresh(pub) is False
    _age_snapshots(repos, pub["id"], seconds=121)
    assert live.can_refresh(pub) is True
    assert live.next_allowed_at(pub) is None


def test_the_cadence_floor_wins_over_a_too_eager_author(svc, repos, live, limits):
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=1)
    live.refresh_shared(pub, actor_user_id="u1")
    pending = live.next_allowed_at(pub)
    assert pending is not None
    assert pending > datetime.now(UTC) + timedelta(seconds=limits["min_refresh_interval_s"] - 10)


# -- fencing -------------------------------------------------------------


def test_a_superseded_refresh_writes_nothing(svc, repos, live, monkeypatch):
    """A slow run whose head moved under it must not resurrect old data."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)

    stale = dict(pub)
    stale["head_version"] = (pub["head_version"] or 1) + 5  # the head moved on
    out = live.refresh_shared(stale, actor_user_id="u1")
    assert out["refreshed"] is False and out.get("superseded") is True
    assert out["head_moved_to"] == pub["head_version"]
    assert repos["data"].latest_generation(pub["id"]) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"data_mode": "viewer", "data_identity_user_id": None},
        {"data_identity_user_id": "u2"},
        {"remote_allowed": True},
    ],
)
def test_a_data_settings_change_mid_run_fences_the_refresh(svc, repos, live, runner, change):
    """Results computed under the OLD identity/mode must not become current
    once a manager changed the data settings while the run was in flight."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    before = repos["data"].get(pub["id"], "revenue")

    original_run = runner.run
    changed = []

    def run_then_change(sql, **kw):
        if not changed:
            repos["pub"].set_data_settings(pub["id"], **change)
            changed.append(True)
        return original_run(sql, **kw)

    runner.run = run_then_change  # type: ignore[method-assign]
    out = live.refresh_shared(pub, actor_user_id="u1")
    assert out["refreshed"] is False and out.get("superseded") is True
    assert repos["data"].latest_generation(pub["id"]) == 1
    assert repos["data"].get(pub["id"], "revenue")["object_key"] == before["object_key"]


@pytest.mark.parametrize("revoke", ["deactivate", "delete"])
def test_a_backing_account_revoked_mid_run_fences_the_refresh(svc, repos, live, runner, revoke):
    """The backing account is re-read inside the fenced commit: an account
    deactivated (or removed) while the queries ran must not publish their
    results, although neither the head nor the data settings moved."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    before = repos["data"].get(pub["id"], "revenue")

    original_run = runner.run
    users = live.users

    def run_then_revoke(sql, **kw):
        if revoke == "deactivate":
            users.rows["svc"]["active"] = False
        else:
            users.rows.pop("svc", None)
        return original_run(sql, **kw)

    runner.run = run_then_revoke  # type: ignore[method-assign]
    out = live.refresh_shared(pub, actor_user_id="u1")
    assert out["refreshed"] is False and out.get("superseded") is True
    assert repos["data"].latest_generation(pub["id"]) == 1
    assert repos["data"].get(pub["id"], "revenue")["object_key"] == before["object_key"]


def test_a_run_whose_generation_was_already_claimed_writes_nothing(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)

    original = repos["data"].latest_generation

    def racing(artifact_id, *, conn=None):
        # Another worker landed generation 2 while ours was running.
        return original(artifact_id, conn=conn) + (1 if conn is not None else 0)

    repos["data"].latest_generation = racing  # type: ignore[assignment]
    try:
        out = live.refresh_shared(pub, actor_user_id="u1")
    finally:
        del repos["data"].latest_generation
    assert out["refreshed"] is False and out.get("superseded") is True
    assert repos["data"].get(pub["id"], "revenue")["generation"] == 1


# -- failures and empties ------------------------------------------------


def test_a_failing_query_keeps_the_last_snapshot_and_records_the_error(svc, repos, live, runner, store):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    good_key = repos["data"].get(pub["id"], "revenue")["object_key"]
    good = json.loads(store.objects[good_key])
    _age_snapshots(repos, pub["id"], seconds=7200)

    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"]["error"] == "warehouse is down"
    assert out["results"]["regions"]["error"] is None
    row = repos["data"].get(pub["id"], "revenue")
    assert row["last_error"] == "warehouse is down"
    assert row["row_count"] == 1  # the last good count, not zeroed
    # The object is untouched: the document keeps showing its last good data.
    assert row["object_key"] == good_key
    assert json.loads(store.objects[good_key]) == good
    assert live.snapshot(pub, "revenue")["rows"] == [[1]]


def _ticks(monkeypatch, *values: float) -> None:
    from src.artifacts import query_timing

    clock = iter(values)
    monkeypatch.setattr(query_timing, "_clock", lambda: next(clock))


def _timing(source: dict) -> tuple:
    return (source["result_duration_ms"], source["last_attempt_duration_ms"], source["last_attempt_status"])


def test_r8_a_failed_longer_shared_attempt_keeps_the_duration_of_the_result_shown(
    svc, repos, live, runner, monkeypatch
):
    _ticks(monkeypatch, 0.0, 2.0, 10.0, 10.5, 100.0, 160.0, 200.0, 200.25)
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    first = repos["data"].get(pub["id"], "revenue")
    assert _timing(first) == (2000, 2000, "succeeded")
    assert _timing(repos["data"].get(pub["id"], "regions")) == (500, 500, "succeeded")
    _age_snapshots(repos, pub["id"], seconds=7200)

    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    live.refresh_shared(pub, actor_user_id="u1")

    row = repos["data"].get(pub["id"], "revenue")
    assert row["object_key"] == first["object_key"]
    assert _timing(row) == (2000, 60000, "failed")
    assert _timing(repos["data"].get(pub["id"], "regions")) == (250, 250, "succeeded")
    entry = {q["name"]: q for q in live.manifest_for(pub)["queries"]}["revenue"]
    assert _timing(entry) == (2000, 60000, "failed")
    assert _timing(live.snapshot(pub, "revenue", include_rows=False)) == (2000, 60000, "failed")


def test_r8_a_failure_with_no_result_to_keep_has_no_result_duration(svc, repos, live, runner):
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    row = repos["data"].get(pub["id"], "revenue")
    assert row["result_duration_ms"] is None
    assert row["last_attempt_status"] == "failed" and isinstance(row["last_attempt_duration_ms"], int)


def test_an_empty_result_is_a_success_not_an_error(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    runner.default = FakeResult(columns=["n"], rows=[])
    out = live.refresh_shared(pub, actor_user_id="u1")
    assert out["refreshed"] is True
    assert out["results"]["revenue"] == {"row_count": 0, "truncated": False, "error": None}
    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and snapshot["columns"] == ["n"] and snapshot["last_error"] is None


def test_an_unreadable_snapshot_object_is_an_error_not_an_empty_result(svc, repos, live, store):
    """The row says 1 row, no error; the object behind it is gone. Serving
    ``rows=[]`` with ``row_count=1`` would pass corrupted data off as valid."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    key = repos["data"].get(pub["id"], "revenue")["object_key"]
    del store.objects[key]

    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["last_error"] == "snapshot_unavailable"
    assert "rows" not in snapshot
    assert snapshot["row_count"] is None

    store.objects[key] = b"{not json"
    assert live.snapshot(pub, "revenue")["last_error"] == "snapshot_unavailable"


def test_an_artifact_with_no_queries_cannot_be_refreshed(svc, repos, live, limits):
    """An empty manifest stores nothing, so the cadence never engages; every
    request would otherwise enqueue (and be charged for) another no-op run."""
    from src.artifacts.live_data import shared_refresh_pending

    shared = _artifact(svc, repos, mode="shared", queries=[])
    with pytest.raises(ArtifactError) as exc:
        shared_refresh_pending(live, shared)
    assert exc.value.code == "data_disabled" and exc.value.status == 409

    viewer = _artifact(svc, repos, mode="viewer", queries=[])
    with pytest.raises(ArtifactError) as exc:
        live.refresh_viewer(viewer, viewer=VIEWER)
    assert exc.value.code == "data_disabled"

    # A job queued before the queries were removed is a free no-op: with a
    # cap of one, two runs would exhaust it if either were charged.
    limits["max_refreshes_per_day"] = 1
    live.refresh_shared(shared, actor_user_id="u1")
    live.refresh_shared(shared, actor_user_id="u1")


def test_a_result_over_the_byte_cap_is_refused_per_query(svc, repos, live, runner, limits):
    limits["max_result_bytes"] = 200
    pub = _artifact(svc, repos, mode="shared")
    runner.default = FakeResult(columns=["n"], rows=[[i] for i in range(500)])
    out = live.refresh_shared(pub, actor_user_id="u1")
    assert "limit" in out["results"]["revenue"]["error"]
    row = repos["data"].get(pub["id"], "revenue")
    assert row["last_error"] and row["object_key"] == ""
    assert row["source_tables"]


# -- viewer mode ---------------------------------------------------------


def test_a_viewer_refresh_runs_as_the_viewer_and_is_never_stored(svc, repos, live, runner, store, cache, limits):
    pub = _artifact(svc, repos, mode="viewer")
    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is True
    assert out["results"]["revenue"]["rows"] == [[1]]
    # The policy-bound identity is the VIEWER's own dict, passed through whole.
    assert [c["user"] for c in runner.calls] == [VIEWER, VIEWER]
    assert {c["shared_identity"] for c in runner.calls} == {False}
    # Nothing shared: no object, no snapshot row.
    assert not [k for k in store.objects if "/data/" in k]
    assert repos["data"].list(pub["id"]) == []
    key = next(k for k in cache.values if k.startswith("artdata:"))
    assert key.startswith(f"artdata:{pub['id']}:u2:")
    assert cache.ttls[key] == limits["viewer_result_retention_s"]


def test_a_viewer_refresh_hands_the_request_to_every_run(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="viewer")
    request = object()
    live.refresh_viewer(pub, viewer=VIEWER, http_request=request)
    assert [c["http_request"] for c in runner.calls] == [request, request]


def test_a_slower_older_viewer_refresh_does_not_overwrite_a_newer_one(svc, repos, live, runner, cache, monkeypatch):
    """Two tabs of one reader refresh at once: the run that STARTED later wins
    even if the earlier one finishes last."""
    pub = _artifact(svc, repos, mode="viewer")
    # Shaped as a real run writes it: rows plus the validity bindings every
    # cached result carries (its tables, their policy revision, its expiry).
    # An entry without them is withheld on serve, by design.
    newer = {
        "refreshed_at": "2999-01-01T00:00:00+00:00",
        "results": {
            "revenue": {
                "rows": [[42]],
                "refreshed_at": "2999-01-01T00:00:00+00:00",
                "expires_at": "2999-01-02T00:00:00+00:00",
                "tables": ["orders"],
                "policies": {"orders": None},
            }
        },
    }
    key = live._viewer_cache_key(pub, VIEWER)
    original_run = runner.run

    def run_while_a_newer_run_commits(sql, **kw):
        cache.kv_set(key, json.dumps(newer), ttl_s=3600)
        return original_run(sql, **kw)

    monkeypatch.setattr(runner, "run", run_while_a_newer_run_commits)
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert out["refreshed"] is False
    assert out["results"]["revenue"]["rows"] == [[42]]
    assert json.loads(cache.values[key]) == newer, "the older run must not write over the newer one"


def test_a_single_query_read_does_not_fetch_the_other_queries_rows(svc, repos, live, runner, cache, monkeypatch):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[["revenue-row"]])
    runner.results["SELECT 2 AS n FROM orders"] = FakeResult(rows=[["regions-row"]])
    live.refresh_viewer(pub, viewer=VIEWER)
    fetched: list[str] = []
    original = cache.kv_get

    def recording(key: str) -> str | None:
        value = original(key)
        fetched.append(value or "")
        return value

    monkeypatch.setattr(cache, "kv_get", recording)
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [["revenue-row"]]
    assert fetched and not any("regions-row" in value for value in fetched)


def test_one_viewers_cache_is_not_another_viewers(svc, repos, live, cache):
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    other = {"id": "u1", "email": "a@example.com"}
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]
    assert live.snapshot(pub, "revenue", viewer=other) is None
    assert live.can_refresh(pub, other) is True
    assert live.can_refresh(pub, VIEWER) is False
    assert len([k for k in cache.values if k.startswith("artdata:")]) == 1


def test_a_data_settings_change_retires_every_viewers_cached_result(svc, repos, live, runner, cache):
    """Switching data off and back to viewer mode, with the manifest
    unchanged, must not hand a reader their pre-change rows: the settings
    write bumps ``share_generation``, which invalidates the data tokens, and
    the viewer cache has to follow it or the new token reads old results."""
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]

    repos["pub"].set_data_settings(pub["id"], data_mode="none")
    repos["pub"].set_data_settings(pub["id"], data_mode="viewer")
    current = repos["pub"].get(pub["id"])
    assert current["share_generation"] > pub["share_generation"]

    assert live.snapshot(current, "revenue", viewer=VIEWER) is None
    assert live.can_refresh(current, VIEWER) is True
    ran = len(runner.calls)
    out = live.refresh_viewer(current, viewer=VIEWER)
    assert out["refreshed"] is True and len(runner.calls) > ran


def test_a_viewer_inside_the_cadence_gets_the_cached_result_back(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    ran = len(runner.calls)
    again = live.refresh_viewer(pub, viewer=VIEWER)
    assert again["refreshed"] is False
    assert again["results"]["revenue"]["rows"] == [[1]]
    assert again["next_allowed_at"] is not None
    assert len(runner.calls) == ran


def test_a_failing_viewer_query_reports_per_query_and_keeps_the_rest(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("policy blew up")
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert out["results"]["revenue"]["error"] == "policy blew up"
    assert out["results"]["revenue"]["rows"] == []
    assert out["results"]["regions"]["rows"] == [[1]]


def test_a_viewer_refresh_runs_its_queries_four_at_a_time_as_the_viewer(svc, repos, live, runner, monkeypatch):
    import contextvars
    import threading

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(16)]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    marker: contextvars.ContextVar[str | None] = contextvars.ContextVar("marker", default=None)
    marker.set("request")
    barrier = threading.Barrier(4, timeout=30)
    guard = threading.Lock()
    state = {"running": 0, "peak": 0, "markers": set()}
    plain_run = runner.run

    def run(sql, **kwargs):
        with guard:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
            state["markers"].add(marker.get())
        barrier.wait()
        try:
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with guard:
                state["running"] -= 1

    monkeypatch.setattr(runner, "run", run)
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert state["peak"] == 4
    assert state["markers"] == {"request"}
    assert {c["user"]["id"] for c in runner.calls} == {"u2"}
    assert [name for name in out["results"]] == [f"q{i}" for i in range(16)]
    assert all(out["results"][f"q{i}"]["rows"] == [[i]] for i in range(16))


def test_two_viewer_refreshes_of_one_reader_share_its_four_query_slots(svc, repos, live, runner, monkeypatch):
    import threading

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(8)]
    first, second = (_artifact(svc, repos, mode="viewer", queries=queries) for _ in range(2))
    guard = threading.Lock()
    state = {"running": 0, "peak": 0}
    full, over, proceed = threading.Event(), threading.Event(), threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        with guard:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
            if state["running"] == 4:
                full.set()
            if state["running"] > 4:
                over.set()
        try:
            assert proceed.wait(30)
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with guard:
                state["running"] -= 1

    monkeypatch.setattr(runner, "run", run)
    outs: dict[str, dict] = {}

    def refresh(pub):
        outs[pub["id"]] = live.refresh_viewer(pub, viewer=VIEWER)

    threads = [threading.Thread(target=refresh, args=(first,), daemon=True)]
    threads[0].start()
    assert full.wait(30)
    threads.append(threading.Thread(target=refresh, args=(second,), daemon=True))
    threads[1].start()
    assert not over.wait(2)
    proceed.set()
    for thread in threads:
        thread.join(60)
    assert state["peak"] == 4
    assert set(outs) == {first["id"], second["id"]}
    for out in outs.values():
        assert all(out["results"][f"q{i}"]["rows"] == [[i]] for i in range(8))


def test_a_second_refresh_by_the_same_reader_joins_the_running_one(svc, repos, live, runner, monkeypatch):
    import threading

    from src.artifacts import fetch_live

    pub = _artifact(svc, repos, mode="viewer")
    other = {"id": "u1", "email": "a@example.com", "groups": []}
    started, proceed, joined = threading.Event(), threading.Event(), threading.Event()
    plain_run, plain_wait = runner.run, fetch_live._wait_for

    def run(sql, **kwargs):
        if kwargs["user"]["id"] == VIEWER["id"]:
            started.set()
            assert proceed.wait(30)
        return plain_run(sql, **kwargs)

    def wait_for(*args, **kwargs):
        joined.set()
        return plain_wait(*args, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setattr(fetch_live, "_wait_for", wait_for)
    outs: dict[str, dict] = {}

    def refresh(label: str) -> None:
        outs[label] = live.refresh_viewer(pub, viewer=VIEWER)

    first = threading.Thread(target=refresh, args=("first",), daemon=True)
    second = threading.Thread(target=refresh, args=("second",), daemon=True)
    try:
        first.start()
        assert started.wait(30)
        second.start()
        assert joined.wait(30)
        outs["other"] = live.refresh_viewer(pub, viewer=other)
    finally:
        proceed.set()
        first.join(60)
        if second.ident is not None:
            second.join(60)
    assert not first.is_alive() and not second.is_alive()
    readers = [call["user"]["id"] for call in runner.calls]
    assert readers.count(VIEWER["id"]) == len(QUERIES)
    assert readers.count(other["id"]) == len(QUERIES)
    assert outs["first"]["refreshed"] is True
    assert outs["second"]["refreshed"] is False
    assert outs["second"]["results"]["revenue"]["rows"] == [[1]]
    assert outs["other"]["refreshed"] is True


def test_a_refresh_that_does_not_join_runs_its_own_queries_while_another_runs(svc, repos, live, runner, monkeypatch):
    import threading

    pub = _artifact(svc, repos, mode="viewer")
    started, proceed = threading.Event(), threading.Event()
    plain_commit = live._commit_viewer_refresh
    commits = {"n": 0}

    def commit(*args, **kwargs):
        commits["n"] += 1
        if commits["n"] == 1:
            started.set()
            assert proceed.wait(30)
        return plain_commit(*args, **kwargs)

    monkeypatch.setattr(live, "_commit_viewer_refresh", commit)
    outs: dict[str, dict] = {}

    def browser() -> None:
        outs["browser"] = live.refresh_viewer(pub, viewer=VIEWER)

    first = threading.Thread(target=browser, daemon=True)
    try:
        first.start()
        assert started.wait(30)
        outs["monitoring"] = live.refresh_viewer(pub, viewer=VIEWER, join_running=False)
    finally:
        proceed.set()
        first.join(60)
    assert not first.is_alive()
    assert outs["browser"]["results"]["revenue"]["rows"] == [[1]]
    assert outs["monitoring"]["refreshed"] is True
    assert outs["monitoring"]["results"]["revenue"]["rows"] == [[1]]
    assert [call["user"]["id"] for call in runner.calls] == [VIEWER["id"]] * (2 * len(QUERIES))


def test_a_refresh_waiting_on_one_that_fails_runs_the_queries_itself(svc, repos, live, runner, monkeypatch):
    import threading

    from src.artifacts import fetch_live

    pub = _artifact(svc, repos, mode="viewer")
    started, proceed, joined = threading.Event(), threading.Event(), threading.Event()
    plain_commit, plain_wait = live._commit_viewer_refresh, fetch_live._wait_for
    commits = {"n": 0}

    def commit(*args, **kwargs):
        commits["n"] += 1
        if commits["n"] == 1:
            started.set()
            assert proceed.wait(30)
            raise RuntimeError("the first run died before it committed")
        return plain_commit(*args, **kwargs)

    def wait_for(*args, **kwargs):
        joined.set()
        return plain_wait(*args, **kwargs)

    monkeypatch.setattr(live, "_commit_viewer_refresh", commit)
    monkeypatch.setattr(fetch_live, "_wait_for", wait_for)
    outs: dict[str, object] = {}

    def refresh(label: str) -> None:
        try:
            outs[label] = live.refresh_viewer(pub, viewer=VIEWER)
        except RuntimeError as exc:
            outs[label] = exc

    first = threading.Thread(target=refresh, args=("first",), daemon=True)
    second = threading.Thread(target=refresh, args=("second",), daemon=True)
    try:
        first.start()
        assert started.wait(30)
        second.start()
        assert joined.wait(30)
    finally:
        proceed.set()
        first.join(60)
        if second.ident is not None:
            second.join(60)
    assert not first.is_alive() and not second.is_alive()
    assert isinstance(outs["first"], RuntimeError)
    assert isinstance(outs["second"], dict) and outs["second"]["refreshed"] is True
    assert [call["user"]["id"] for call in runner.calls] == [VIEWER["id"]] * (2 * len(QUERIES))


def test_a_guard_left_by_a_dead_refresh_expires_and_the_next_refresh_runs(svc, repos, live, runner, cache, monkeypatch):
    import time

    pub = _artifact(svc, repos, mode="viewer")
    ttl_s = live._viewer_run_lease_ttl_s()
    assert cache.lease_acquire(live._viewer_run_lease(pub, VIEWER), "a-run-whose-process-died", ttl_s=ttl_s)
    expired = time.monotonic() + ttl_s + 1
    monkeypatch.setattr(cache, "_now", lambda: expired)
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert out["refreshed"] is True
    assert [call["user"]["id"] for call in runner.calls] == [VIEWER["id"]] * len(QUERIES)


def _viewer_query_limits(monkeypatch, **limits) -> dict:
    from app import instance_config

    settings = {"artifacts": {"limits": dict(limits)}}
    monkeypatch.setattr(instance_config, "_instance_config", settings)
    return settings["artifacts"]["limits"]


def _waiting_for_a_query_slot() -> int:
    import sys

    from src.artifacts import live_data

    def waiting(frame) -> bool:
        while frame is not None:
            if frame.f_code is live_data._ViewerQuerySlots.hold.__wrapped__.__code__:
                return True
            frame = frame.f_back
        return False

    return sum(1 for frame in sys._current_frames().values() if waiting(frame))


def _peak_while_blocked(live, runner, monkeypatch, refreshes, expected_running) -> tuple[int, list[dict]]:
    import threading

    from tests._wait import wait_until

    changed = threading.Condition()
    state = {"running": 0, "peak": 0}
    proceed = threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        with changed:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
            changed.notify_all()
        try:
            assert proceed.wait(30)
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with changed:
                state["running"] -= 1

    monkeypatch.setattr(runner, "run", run)
    outs: list[dict] = []
    threads = [
        threading.Thread(target=lambda p=pub, v=viewer: outs.append(live.refresh_viewer(p, viewer=v)), daemon=True)
        for pub, viewer in refreshes
    ]
    for thread in threads:
        thread.start()
    total = sum(len(live.manifest(pub).queries) for pub, _ in refreshes)
    with changed:
        assert changed.wait_for(lambda: state["running"] >= expected_running, timeout=30)
    wait_until(lambda: state["running"] + _waiting_for_a_query_slot() >= total, timeout=30)
    proceed.set()
    for thread in threads:
        thread.join(60)
    monkeypatch.setattr(runner, "run", plain_run)
    return state["peak"], outs


READERS = [
    VIEWER,
    {"id": "u1", "email": "a@example.com", "groups": []},
    {"id": "svc", "email": "svc@example.com", "groups": ["Sales"]},
]


def test_the_server_wide_query_cap_holds_across_readers_refreshing_at_once(svc, repos, live, runner, monkeypatch):
    _viewer_query_limits(monkeypatch, viewer_query_concurrency_per_reader=4, viewer_query_concurrency_total=3)
    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(4)]
    refreshes = [(_artifact(svc, repos, mode="viewer", queries=queries), reader) for reader in READERS]
    peak, outs = _peak_while_blocked(live, runner, monkeypatch, refreshes, 3)
    assert peak == 3
    assert len(outs) == 3
    for out in outs:
        assert [out["results"][f"q{i}"]["rows"] for i in range(4)] == [[[i]] for i in range(4)]


def test_a_changed_server_wide_query_cap_applies_to_the_next_refresh(svc, repos, live, runner, monkeypatch):
    limits = _viewer_query_limits(monkeypatch, viewer_query_concurrency_per_reader=4, viewer_query_concurrency_total=2)
    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(4)]
    before = [(_artifact(svc, repos, mode="viewer", queries=queries), reader) for reader in READERS[:2]]
    assert _peak_while_blocked(live, runner, monkeypatch, before, 2)[0] == 2
    limits["viewer_query_concurrency_total"] = 5
    after = [(_artifact(svc, repos, mode="viewer", queries=queries), reader) for reader in READERS[:2]]
    assert _peak_while_blocked(live, runner, monkeypatch, after, 5)[0] == 5


def test_a_raised_server_wide_cap_lets_a_waiting_query_run(svc, repos, live, runner, monkeypatch):
    import threading

    from tests._wait import wait_until

    limits = _viewer_query_limits(monkeypatch, viewer_query_concurrency_per_reader=4, viewer_query_concurrency_total=1)
    holding = _artifact(svc, repos, mode="viewer", queries=[{"name": "q0", "sql": "SELECT 0 AS n FROM orders"}])
    waiting = _artifact(svc, repos, mode="viewer", queries=[{"name": "q1", "sql": "SELECT 1 AS n FROM orders"}])
    started = {sql: threading.Event() for sql in ("SELECT 0", "SELECT 1")}
    proceed = threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        started[sql[:8]].set()
        if sql.startswith("SELECT 0"):
            assert proceed.wait(30)
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    outs: list[dict] = []
    threads = [
        threading.Thread(target=lambda: outs.append(live.refresh_viewer(holding, viewer=READERS[1])), daemon=True),
        threading.Thread(target=lambda: outs.append(live.refresh_viewer(waiting, viewer=VIEWER)), daemon=True),
    ]
    threads[0].start()
    assert started["SELECT 0"].wait(30)
    threads[1].start()
    wait_until(lambda: _waiting_for_a_query_slot() == 1, timeout=30)
    limits["viewer_query_concurrency_total"] = 2
    ran_while_held = started["SELECT 1"].wait(30)
    proceed.set()
    for thread in threads:
        thread.join(60)
    assert ran_while_held
    assert sorted(out["results"][name]["rows"] for out in outs for name in out["results"]) == [[[1]], [[1]]]


def test_a_viewer_query_that_gets_no_slot_in_time_fails_alone(svc, repos, live, runner, limits, monkeypatch):
    import threading

    _viewer_query_limits(monkeypatch, viewer_query_concurrency_per_reader=4, viewer_query_concurrency_total=1)
    holding = _artifact(svc, repos, mode="viewer", queries=[{"name": "q0", "sql": "SELECT 0 AS n FROM orders"}])
    waiting = _artifact(svc, repos, mode="viewer")
    started, proceed = threading.Event(), threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        if sql.startswith("SELECT 0"):
            started.set()
            assert proceed.wait(30)
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    holder = threading.Thread(target=lambda: live.refresh_viewer(holding, viewer=READERS[1]), daemon=True)
    holder.start()
    assert started.wait(30)
    monkeypatch.setitem(limits, "query_timeout_s", 0)
    out = live.refresh_viewer(waiting, viewer=VIEWER)
    proceed.set()
    holder.join(60)
    assert out["refreshed"] is True
    assert {name: entry["rows"] for name, entry in out["results"].items()} == {"revenue": [], "regions": []}
    assert all(entry["error"] for entry in out["results"].values())
    assert [c["sql"] for c in runner.calls] == ["SELECT 0 AS n FROM orders"]


POLICIED = {"policied_tables": ["orders"], "note": "filtered by an access policy"}


@pytest.fixture
def released(live):
    live._viewer_gate = lambda artifact, version: None
    return live


def _viewer_result_id(live, pub, viewer=VIEWER, name="revenue") -> str:
    return live.refresh_viewer(pub, viewer=viewer)["results"][name]["result_id"]


def test_a_viewer_result_is_inspectable_by_its_reader_and_the_data_response_hides_the_record(
    svc, repos, released, runner
):
    pub = _artifact(svc, repos, mode="viewer")
    out = released.refresh_viewer(pub, viewer=VIEWER)
    entry = out["results"]["revenue"]
    assert not {"evidence", "binding", "execution_scope"} & set(entry)

    found = released.get_viewer_result(pub, entry["result_id"], VIEWER)
    assert found["state"] == "ready"
    assert found["rows"] == entry["rows"] == [[1]]
    assert found["execution_scope"] == {"scoped": False, "tables": []}
    assert released.snapshot(pub, "revenue", viewer=VIEWER)["result_id"] == entry["result_id"]


def test_the_execution_scope_is_recorded_when_a_policy_applied(svc, repos, released, runner):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(row_scope=POLICIED)
    out = released.refresh_viewer(pub, viewer=VIEWER)
    scoped = released.get_viewer_result(pub, out["results"]["revenue"]["result_id"], VIEWER)
    plain = released.get_viewer_result(pub, out["results"]["regions"]["result_id"], VIEWER)
    assert scoped["execution_scope"] == {"scoped": True, "tables": ["orders"]}
    assert plain["execution_scope"]["scoped"] is False


def test_another_readers_result_id_is_refused_exactly_like_an_unknown_one(svc, repos, released):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    other = {"id": "u1", "email": "a@example.com"}

    with pytest.raises(ArtifactError) as foreign:
        released.get_viewer_result(pub, result_id, other)
    with pytest.raises(ArtifactError) as unknown:
        released.get_viewer_result(pub, "0" * 32, other)
    assert (foreign.value.code, foreign.value.status, foreign.value.message) == (
        unknown.value.code,
        unknown.value.status,
        unknown.value.message,
    )

    narrower = {**VIEWER, "pat_scope": "read-only"}
    with pytest.raises(ArtifactError) as credential:
        released.get_viewer_result(pub, result_id, narrower)
    assert credential.value.code == unknown.value.code


def test_a_policy_change_withholds_the_result(svc, repos, released):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    released._policy_fingerprint = lambda table_id, user: "narrower"
    found = released.get_viewer_result(pub, result_id, VIEWER)
    assert found["state"] == "withheld" and "rows" not in found


def test_a_held_viewer_release_withholds_the_result(svc, repos, released):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    released._viewer_gate = lambda artifact, version: {"state": "pending", "message": "under review"}
    assert released.get_viewer_result(pub, result_id, VIEWER)["state"] == "withheld"


def test_a_result_is_withheld_for_a_page_rendered_from_a_held_version(svc, repos, released):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    released._viewer_gate = lambda artifact, version: {"message": "held"} if version == 0 else None
    assert released.get_viewer_result(pub, result_id, VIEWER)["state"] == "ready"
    assert released.get_viewer_result(pub, result_id, VIEWER, rendered_version=0)["state"] == "withheld"


def test_repeated_refreshes_keep_the_stored_records_bounded(svc, repos, released, cache):
    pub = _artifact(svc, repos, mode="viewer")
    ids = []
    for _ in range(8):
        ids.append(_viewer_result_id(released, pub))
        _age_viewer_cache(cache, seconds=7200)
    records = [k for k in cache.values if k.startswith("artvr-r:")]
    assert len(records) <= 5 * 2
    assert released.get_viewer_result(pub, ids[-1], VIEWER)["state"] == "ready"
    with pytest.raises(ArtifactError):
        released.get_viewer_result(pub, ids[0], VIEWER)


def test_a_result_is_withheld_once_its_source_answers_per_person(svc, repos, released, monkeypatch):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    monkeypatch.setattr(released, "_enforcement_mode", lambda artifact: "passthrough")
    assert released.get_viewer_result(pub, result_id, VIEWER)["state"] == "withheld"


def test_a_failing_access_gate_withholds_instead_of_raising(svc, repos, released, monkeypatch):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)

    def broken(results):
        raise RuntimeError("enforcement store unreadable")

    monkeypatch.setattr(released, "_stale_viewer_results", broken)
    assert released.get_viewer_result(pub, result_id, VIEWER)["state"] == "withheld"


def test_two_writers_on_one_ledger_do_not_lose_each_others_records(svc, repos, released, cache):
    pub = _artifact(svc, repos, mode="viewer")
    first = _viewer_result_id(released, pub)
    _age_viewer_cache(cache, seconds=7200)
    repos["pub"].set_data_settings(pub["id"], data_mode="none")
    repos["pub"].set_data_settings(pub["id"], data_mode="viewer")
    current = repos["pub"].get(pub["id"])
    second = _viewer_result_id(released, current)
    ledger = json.loads(next(v for k, v in cache.values.items() if k.startswith("artvr-ledger:")))
    assert {first, second} <= {item["id"] for item in ledger["items"]}


def test_an_expired_result_is_reported_expired_and_never_recomputed(svc, repos, released, runner, cache):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    key = f"artvr-r:{result_id}"
    record = json.loads(cache.values[key])
    record["expires_at"] = "2000-01-01T00:00:00+00:00"
    cache.values[key] = json.dumps(record)
    ran = len(runner.calls)

    found = released.get_viewer_result(pub, result_id, VIEWER)
    assert found["state"] == "expired" and "rows" not in found
    assert len(runner.calls) == ran


def test_an_older_result_id_stays_ready_after_a_newer_refresh(svc, repos, released, cache):
    pub = _artifact(svc, repos, mode="viewer")
    first = _viewer_result_id(released, pub)
    _age_viewer_cache(cache, seconds=7200)
    second = _viewer_result_id(released, pub)
    assert second != first
    assert released.get_viewer_result(pub, first, VIEWER)["state"] == "ready"
    assert released.get_viewer_result(pub, second, VIEWER)["state"] == "ready"


def test_an_older_result_id_is_withheld_after_a_manifest_or_settings_change(svc, repos, released, monkeypatch):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    real = released.manifest(pub)
    monkeypatch.setattr(released, "manifest", lambda artifact: SimpleNamespace(hash="changed", get=real.get))
    assert released.get_viewer_result(pub, result_id, VIEWER)["state"] == "withheld"
    monkeypatch.undo()

    repos["pub"].set_data_settings(pub["id"], data_mode="none")
    repos["pub"].set_data_settings(pub["id"], data_mode="viewer")
    current = repos["pub"].get(pub["id"])
    assert released.get_viewer_result(current, result_id, VIEWER)["state"] == "withheld"


def _cached_rows(cache, name: str) -> list:
    catalog = json.loads(next(v for k, v in cache.values.items() if k.startswith("artdata:")))
    record = cache.values.get(f"artvr-r:{catalog['results'][name].get('result_id')}")
    return json.loads(record)["rows"] if record else []


def _age_viewer_cache(cache, *, seconds: int) -> None:
    """Move every cached viewer stamp into the past (the cadence reads them)."""
    for key, raw in list(cache.values.items()):
        payload = json.loads(raw)

        def _back(stamp):
            return (datetime.fromisoformat(stamp) - timedelta(seconds=seconds)).isoformat() if stamp else stamp

        payload["refreshed_at"] = _back(payload.get("refreshed_at"))
        for result in (payload.get("results") or {}).values():
            for field_name in ("refreshed_at", "last_attempt_at"):
                if field_name in result:
                    result[field_name] = _back(result[field_name])
        cache.values[key] = json.dumps(payload)


def test_a_failed_viewer_refresh_keeps_the_last_good_rows(svc, repos, live, runner, cache):
    """PR #2744 review: a transient failure used to replace the viewer's
    cached rows with an empty error result. It now carries them forward,
    labelled with the error and with their own (older) success time."""
    pub = _artifact(svc, repos, mode="viewer", refresh_min_interval_s=3600)
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(columns=["amount"], rows=[[20], [30]])
    live.refresh_viewer(pub, viewer=VIEWER)
    _age_viewer_cache(cache, seconds=7000)
    first_success = live.snapshot(pub, "revenue", viewer=VIEWER)["refreshed_at"]

    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is True
    revenue = out["results"]["revenue"]
    assert revenue["rows"] == [[20], [30]] and revenue["columns"] == ["amount"]
    assert revenue["row_count"] == 2 and revenue["truncated"] is False
    assert revenue["error"] == "warehouse is down"
    assert revenue["refreshed_at"] == first_success  # stale data is not relabelled fresh
    assert revenue["last_attempt_at"] > first_success

    snapshot = live.snapshot(pub, "revenue", viewer=VIEWER)
    assert snapshot["rows"] == [[20], [30]]
    assert snapshot["last_error"] == "warehouse is down"
    assert snapshot["stale_seconds"] >= 7000
    # The sibling that succeeded is fresh.
    assert live.snapshot(pub, "regions", viewer=VIEWER)["stale_seconds"] < 60

    manifest = {q["name"]: q for q in live.manifest_for(pub, viewer=VIEWER)["queries"]}
    assert manifest["revenue"]["last_error"] == "warehouse is down"
    assert manifest["revenue"]["refreshed_at"] == first_success
    assert manifest["revenue"]["last_attempt_at"] == revenue["last_attempt_at"]
    # A failed query may be retried now, as before.
    assert live.can_refresh(pub, VIEWER) is True

    # A second failure in a row still keeps the same last-good rows and time.
    again = live.refresh_viewer(pub, viewer=VIEWER)
    assert again["results"]["revenue"]["rows"] == [[20], [30]]
    assert again["results"]["revenue"]["refreshed_at"] == first_success


def test_r8_a_failed_longer_viewer_attempt_keeps_the_duration_of_the_result_shown(
    svc, repos, live, runner, cache, monkeypatch
):
    _ticks(monkeypatch, 0.0, 2.0, 100.0, 160.0)
    pub = _artifact(svc, repos, mode="viewer", queries=[QUERIES[0]], refresh_min_interval_s=3600)
    first = live.refresh_viewer(pub, viewer=VIEWER)["results"]["revenue"]
    assert _timing(first) == (2000, 2000, "succeeded")
    _age_viewer_cache(cache, seconds=7000)

    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    failed = live.refresh_viewer(pub, viewer=VIEWER)["results"]["revenue"]

    assert failed["rows"] == [[1]]
    assert _timing(failed) == (2000, 60000, "failed")
    assert _timing(live.snapshot(pub, "revenue", viewer=VIEWER)) == (2000, 60000, "failed")
    entry = {q["name"]: q for q in live.manifest_for(pub, viewer=VIEWER)["queries"]}["revenue"]
    assert _timing(entry) == (2000, 60000, "failed")


def test_a_viewer_query_that_never_succeeded_stays_empty_on_failure(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("policy blew up")
    live.refresh_viewer(pub, viewer=VIEWER)
    out = live.refresh_viewer(pub, viewer=VIEWER)
    revenue = out["results"]["revenue"]
    assert revenue["rows"] == [] and revenue["refreshed_at"] is None
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["refreshed_at"] is None


# -- the manifest a document reads --------------------------------------


def test_the_manifest_reports_mode_freshness_and_whether_a_refresh_may_run(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared")
    before = live.manifest_for(pub)
    assert before["mode"] == "shared"
    assert [q["name"] for q in before["queries"]] == ["revenue", "regions"]
    assert before["can_refresh"] is True and before["next_allowed_at"] is None
    assert before["generation"] == 0
    assert all(q["refreshed_at"] is None for q in before["queries"])

    live.refresh_shared(pub, actor_user_id="u1")
    after = live.manifest_for(pub)
    assert after["generation"] == 1 and after["can_refresh"] is False
    assert after["next_allowed_at"] is not None
    entry = next(q for q in after["queries"] if q["name"] == "revenue")
    assert entry["row_count"] == 1 and entry["stale_seconds"] >= 0 and entry["last_error"] is None
    assert entry["description"] == "money"


def test_a_mode_of_none_exposes_no_queries_at_all(svc, repos, live):
    pub = _artifact(svc, repos, mode="none")
    manifest = live.manifest_for(pub)
    assert manifest["mode"] == "none" and manifest["queries"] == []
    assert manifest["can_refresh"] is False


def test_the_manifest_is_revalidated_against_the_current_catalog(svc, repos, live, monkeypatch):
    """The bundle is immutable; ``remote_allowed`` and the catalog are not."""
    pub = _artifact(svc, repos, mode="shared", remote_allowed=True)
    live.store.objects[repos["pub"].get_version(pub["id"], 1)["queries_key"]] = json.dumps(
        {"schema": 1, "queries": [{"name": "remote_one", "sql": "SELECT * FROM web_sessions", "max_rows": 10}]}
    ).encode()
    assert live.manifest(pub).names == ["remote_one"]

    repos["pub"].set_data_settings(pub["id"], remote_allowed=False)
    tightened = repos["pub"].get(pub["id"])
    with pytest.raises(ArtifactError) as exc:
        live.manifest(tightened)
    assert exc.value.code == "invalid_queries"


@pytest.mark.parametrize("mode", ["shared", "viewer"])
def test_r1_a_table_turning_remote_under_a_kept_manifest_is_refused_at_run(svc, repos, live, runner, monkeypatch, mode):
    from app import switches
    from src.artifacts import manifest_cache

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == manifest_cache.SWITCH or real(name))
    manifest_cache.clear()
    pub = _artifact(svc, repos, mode=mode)
    assert live.manifest(pub).names == ["revenue", "regions"]

    monkeypatch.setattr(sys.modules[__name__], "CATALOG", [{"id": "orders", "query_mode": "remote"}, *CATALOG[1:]])
    assert live.manifest(pub).names == ["revenue", "regions"]
    if mode == "shared":
        out = live.refresh_shared(pub, actor_user_id="u1")
    else:
        out = live.refresh_viewer(pub, viewer=VIEWER)
    manifest_cache.clear()

    assert runner.calls == []
    for name in ("revenue", "regions"):
        assert "remote tables are not allowed in this artifact" in out["results"][name]["error"]


def test_manifest_prefetch_parallelizes_only_object_reads_and_preserves_failures(svc, repos, live, store):
    import threading

    from src.artifacts.live_data import MANIFEST_PREFETCH_WORKERS
    from src.request_memo import active, request_memo

    pubs = [_artifact(svc, repos, mode="shared") for _ in range(MANIFEST_PREFETCH_WORKERS)]
    keys = [repos["pub"].get_version(pub["id"], pub["head_version"])["queries_key"] for pub in pubs]
    store.objects[keys[1]] = b"{invalid"
    started = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    reads = []
    database_threads = []
    caller_thread = threading.get_ident()

    class GatedStore:
        def get_bytes(self, key):
            with lock:
                reads.append((threading.get_ident(), active()))
                if len(reads) == len(pubs):
                    started.set()
            if not release.wait(timeout=10):
                raise TimeoutError("object read was not released")
            if key == keys[2]:
                return None
            if key == keys[3]:
                raise OSError("object read failed")
            return store.get_bytes(key)

    def capture(conn, cursor, statement, parameters, context, executemany):
        database_threads.append(threading.get_ident())

    live.store = GatedStore()
    engine = repos["data"].engine
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        with request_memo():
            with live.prefetch_manifests(pubs):
                assert started.wait(timeout=5)
                release.set()
                assert live.manifest(pubs[0]).names == [q["name"] for q in QUERIES]
                with pytest.raises(ArtifactError) as invalid:
                    live.manifest(pubs[1])
                assert invalid.value.code == "invalid_queries"
                assert live.manifest(pubs[2]).names == []
                with pytest.raises(OSError, match="object read failed"):
                    live.manifest(pubs[3])
            with pytest.raises(ValueError):
                with live.prefetch_manifests([*pubs, pubs[0]]):
                    pytest.fail("oversized manifest batch was admitted")
    finally:
        release.set()
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert len(reads) == len(pubs)
    assert all(thread != caller_thread and not memo_active for thread, memo_active in reads)
    assert database_threads and set(database_threads) == {caller_thread}


def test_the_runner_is_capped_by_the_instance_limits(svc, repos, live, runner, limits):
    limits["max_rows_per_query"] = 25
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    assert {c["max_rows"] for c in runner.calls} == {25}
    assert {c["timeout_s"] for c in runner.calls} == {limits["query_timeout_s"]}

    limits["max_rows_per_query"] = 50_000
    runner.calls.clear()
    raised = _artifact(svc, repos, mode="shared", queries=[QUERIES[0], {**QUERIES[1], "max_rows": 100}])
    live.refresh_shared(raised, actor_user_id="u1")
    assert {c["sql"]: c["max_rows"] for c in runner.calls} == {QUERIES[0]["sql"]: 50_000, QUERIES[1]["sql"]: 100}


def test_the_daily_refresh_counter_is_charged_and_capped(svc, repos, live, limits):
    limits["max_refreshes_per_day"] = 1
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=60)
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=3600)
    with pytest.raises(ArtifactError) as exc:
        live.refresh_shared(pub, actor_user_id="u1")
    assert exc.value.code == "refresh_quota_exhausted"


def test_the_daily_refresh_cap_is_per_artifact_not_per_actor(svc, repos, live, limits):
    """The shared backing account pays for every run, whoever pressed Refresh,
    so a second actor must not get a fresh budget of their own."""
    limits["max_refreshes_per_day"] = 1
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=60)
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=3600)
    with pytest.raises(ArtifactError) as exc:
        live.refresh_shared(pub, actor_user_id="u2")
    assert exc.value.code == "refresh_quota_exhausted"


# -- review fixes --------------------------------------------------------


def _replace_head_queries(svc, repos, pub, queries) -> dict:
    """Publish a new head version with a different query set."""
    svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=pub["head_version"],
        title=None,
        design_system_ref=None,
        queries=queries,
    )
    return repos["pub"].get(pub["id"])


def test_a_shared_artifact_refuses_a_version_whose_tables_its_account_cannot_read(svc, repos, access):
    pub = _artifact(svc, repos, mode="shared")
    access.denied.add(("svc", "orders"))
    with pytest.raises(ArtifactError) as exc:
        _replace_head_queries(svc, repos, pub, [QUERIES[1]])
    assert exc.value.code == "identity_cannot_read" and exc.value.status == 409
    assert exc.value.extra["tables"] == ["orders"]
    assert repos["pub"].get(pub["id"])["head_version"] == pub["head_version"]

    access.denied.clear()
    pub = _replace_head_queries(svc, repos, pub, [])
    access.denied.add(("svc", "orders"))
    for older_head in (
        lambda: svc.set_head(actor={"id": "u1"}, artifact_id=pub["id"], mode="pinned", number=1),
        lambda: svc.submit_version(
            actor={"id": "u1"},
            artifact_id=pub["id"],
            content={"html": "<p>c</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
            require_head=False,
        ),
    ):
        with pytest.raises(ArtifactError) as exc:
            older_head()
        assert exc.value.code == "identity_cannot_read"
    assert repos["pub"].get(pub["id"])["head_version"] == pub["head_version"]


def test_a_shared_artifact_refuses_a_version_naming_a_table_outside_the_catalog(svc, repos, runner):
    pub = _artifact(svc, repos, mode="shared")
    with pytest.raises(ArtifactError) as exc:
        _replace_head_queries(svc, repos, pub, [{"name": "ghost", "sql": "SELECT n FROM synced_but_unregistered"}])
    assert exc.value.code == "identity_cannot_read" and exc.value.status == 409
    assert exc.value.extra["tables"] == ["synced_but_unregistered (not in the table catalog)"]
    assert repos["pub"].get(pub["id"])["head_version"] == pub["head_version"]
    assert runner.calls == []


def test_a_shared_artifact_accepts_ctes_table_functions_and_values_over_registered_tables(svc, repos):
    pub = _artifact(svc, repos, mode="shared")
    sql = (
        "WITH recent AS (SELECT n FROM orders), "
        "seq AS (SELECT range AS n FROM range(3)), "
        "lit AS (SELECT * FROM (VALUES (1), (2)) AS v(n)) "
        "SELECT r.n FROM recent r JOIN seq USING (n) JOIN lit USING (n) "
        "CROSS JOIN unnest([1, 2]) AS u(x)"
    )
    pub = _replace_head_queries(svc, repos, pub, [{"name": "mixed", "sql": sql}])
    assert pub["head_version"] == 2


@pytest.mark.parametrize(
    ("query", "refused"),
    [
        ({"sql": "SELECT * FROM `project.dataset.orders` JOIN ghost USING (id)"}, ["ghost (not in the table catalog)"]),
        ({"sql": "WITH g AS (SELECT 1 AS id) SELECT * FROM `project.dataset.orders` JOIN g USING (id)"}, []),
        (
            {
                "sql": "SELECT id FROM `project.dataset.orders` WHERE EXISTS (WITH ghost AS (SELECT 1) "
                "SELECT * FROM ghost) UNION ALL SELECT id FROM ghost"
            },
            ["ghost (not in the table catalog)"],
        ),
        (
            {
                "sql": "SELECT * FROM `project.dataset.orders` MATCH_RECOGNIZE (PARTITION BY id ORDER BY ts "
                "MEASURES 1 AS m PATTERN (a) DEFINE a AS true)"
            },
            [],
        ),
        (
            {
                "sql": "WITH RECURSIVE a AS (SELECT * FROM b), b AS (SELECT 1 AS id) "
                "SELECT * FROM a CROSS JOIN `project.dataset.orders`"
            },
            [],
        ),
        ({"sql": "SELECT * FROM (SELECT 1 AS id), (SELECT 2 AS id), `project.sales.orders`"}, []),
        ({"sql": "SELECT count(*) AS n FROM agnes_sessions"}, ["agnes_sessions (not in the table catalog)"]),
        (
            {"sql": "", "metric": {"id": "m1"}, "pin": {"table": "dropped_table"}},
            ["dropped_table (not in the table catalog)"],
        ),
        ({"sql": "", "metric": {"id": "m1"}, "pin": {"table": "orders"}}, []),
    ],
)
def test_the_backing_account_check_names_every_table_outside_the_catalog(live, query, refused):
    from src.artifacts.queries import Manifest, Query

    manifest = Manifest(queries=(Query(name="q", description=None, max_rows=None, **query),))
    assert live.tables_unreadable_by("svc", manifest) == refused


def test_an_internal_table_without_a_catalog_row_counts_only_for_workflow_resolution():
    from app.api.query import UnresolvedTableDependency, resolve_table_dependencies

    sql = "SELECT count(*) AS n FROM agnes_sessions"
    assert resolve_table_dependencies(sql, catalog=FakeCatalog(), require_resolved=True) == ["agnes_sessions"]
    with pytest.raises(UnresolvedTableDependency):
        resolve_table_dependencies(sql, catalog=FakeCatalog(), require_registered=True)


def test_a_query_the_head_no_longer_has_is_not_servable(svc, repos, live):
    """A stored snapshot outlives its query; the token must not reach it."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    pub = _replace_head_queries(svc, repos, pub, [QUERIES[1]])
    assert repos["data"].get(pub["id"], "revenue") is not None  # still stored
    with pytest.raises(ArtifactError) as exc:
        live.snapshot(pub, "revenue")
    assert exc.value.code == "no_such_query" and exc.value.status == 404


def test_a_snapshot_from_another_query_set_is_not_served_or_counted(svc, repos, live):
    """Same name, different SQL: the old rows are not this query's answer."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    changed = [dict(QUERIES[0], sql="SELECT 3 AS n FROM orders"), QUERIES[1]]
    pub = _replace_head_queries(svc, repos, pub, changed)
    assert live.snapshot(pub, "revenue") is None
    entry = next(q for q in live.manifest_for(pub)["queries"] if q["name"] == "revenue")
    assert entry["refreshed_at"] is None
    # The new query set has no data yet, so the cadence does not hold it back.
    assert live.can_refresh(pub) is True


def test_overlapping_runs_write_distinct_objects(svc, repos, live, store, monkeypatch):
    """Two runs claiming the same generation never share an object key."""
    pub = _artifact(svc, repos, mode="shared")
    original = repos["data"].latest_generation

    def racing(artifact_id, *, conn=None):
        # Another worker commits generation 1 between our claim and our fence.
        return original(artifact_id, conn=conn) + (1 if conn is not None else 0)

    repos["data"].latest_generation = racing  # type: ignore[assignment]
    try:
        loser = live.refresh_shared(pub, actor_user_id="u1")
    finally:
        del repos["data"].latest_generation
    assert loser.get("superseded") is True
    loser_keys = set(store.objects) - {k for k in store.objects if k.startswith("artifacts/")}
    winner = live.refresh_shared(pub, actor_user_id="u1")
    assert winner["refreshed"] is True
    published = {r["object_key"] for r in repos["data"].list(pub["id"])}
    assert published and not (published & loser_keys)


def test_a_failed_retry_keeps_the_last_successful_time_and_the_cadence_counts_from_the_attempt(
    svc, repos, live, runner
):
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=3600)
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    before = repos["data"].get(pub["id"], "revenue")["refreshed_at"]

    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    runner.results["SELECT 2 AS n FROM orders"] = RuntimeError("warehouse is down")
    live.refresh_shared(pub, actor_user_id="u1")

    row = repos["data"].get(pub["id"], "revenue")
    assert row["refreshed_at"] == before  # stale data is not relabelled fresh
    assert row["last_attempt_at"] is not None and row["last_attempt_at"] > before
    assert live.snapshot(pub, "revenue")["stale_seconds"] >= 7200
    assert live.can_refresh(pub) is False


def test_a_first_run_that_fails_has_no_refresh_time(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")
    live.refresh_shared(pub, actor_user_id="u1")
    row = repos["data"].get(pub["id"], "revenue")
    assert row["refreshed_at"] is None and row["object_key"] == ""
    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and snapshot["last_error"] == "warehouse is down"
    assert snapshot["refreshed_at"] is None


def test_viewer_mode_runs_under_the_viewer_row_whose_groups_resolve_live(svc, repos, live, runner):
    """Review claim: the viewer dict lacks groups. Not so -- the policy layer
    and catalog RBAC both derive groups from ``id`` at run time
    (``src.access_policy._resolve_identity`` / ``src.rbac.get_accessible_tables``),
    so the dict needs the identity, which it carries."""
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    assert {c["user"]["id"] for c in runner.calls} == {"u2"}
    assert {c["user"]["email"] for c in runner.calls} == {"b@example.com"}


def test_a_shared_run_over_its_row_cap_fails_with_no_rows_and_drops_the_last_ones(svc, repos, live, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    tables = repos["data"].get(pub["id"], "revenue")["source_tables"]
    _age_snapshots(repos, pub["id"], seconds=7200)
    limits["max_rows_per_query"] = 3
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[1], [2], [3]], truncated=True)

    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"]["error_code"] == "row_cap_exceeded"
    assert "more than 3 rows" in out["results"]["revenue"]["error"]
    row = repos["data"].get(pub["id"], "revenue")
    assert (row["object_key"], row["result_id"], row["truncated"], row["refreshed_at"]) == ("", None, True, None)
    assert tables and row["source_tables"] == tables
    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and snapshot["row_count"] is None and snapshot["truncated"] is False
    assert snapshot["error_code"] == "row_cap_exceeded" and "more than 3 rows" in snapshot["last_error"]
    assert live.snapshot(pub, "regions")["rows"] == [[1]]
    entries = {q["name"]: q for q in live.manifest_for(pub)["queries"]}
    assert entries["revenue"]["error_code"] == "row_cap_exceeded" and entries["revenue"]["row_count"] is None
    assert entries["regions"]["last_error"] is None and entries["regions"]["row_count"] == 1
    timing = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")
    assert [snapshot[k] for k in timing] == [entries["revenue"][k] for k in timing]
    assert snapshot["result_duration_ms"] is None and snapshot["last_attempt_status"] == "failed"


def test_a_later_different_failure_after_an_over_cap_run_is_served_as_that_failure(svc, repos, live, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 3
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[1], [2], [3]], truncated=True)
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("query timed out")

    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"]["error"] == "query timed out" and "error_code" not in out["results"]["revenue"]
    row = repos["data"].get(pub["id"], "revenue")
    assert (row["object_key"], row["truncated"], row["last_error"]) == ("", False, "query timed out")
    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and snapshot["last_error"] == "query timed out" and "error_code" not in snapshot


def test_exactly_the_cap_succeeds_and_a_byte_cut_below_it_names_the_byte_limit(svc, repos, live, runner, limits):
    limits["max_rows_per_query"] = 3
    pub = _artifact(svc, repos, mode="shared")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[1], [2], [3]])
    runner.results["SELECT 2 AS n FROM orders"] = FakeResult(rows=[[1], [2]], truncated=True)

    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"] == {"row_count": 3, "truncated": False, "error": None}
    assert live.snapshot(pub, "revenue")["rows"] == [[1], [2], [3]]
    cut = out["results"]["regions"]
    assert "byte" in cut["error"] and "more than" not in cut["error"] and "error_code" not in cut
    row = repos["data"].get(pub["id"], "regions")
    assert (row["object_key"], row["truncated"]) == ("", False)
    assert live.snapshot(pub, "regions")["rows"] == []


def test_a_catalog_row_ceiling_below_the_cap_is_reported_as_the_row_cap(svc, repos, live, runner, monkeypatch):
    monkeypatch.setenv("AGNES_MAX_QUERY_ROWS", "20")
    pub = _artifact(svc, repos, mode="shared")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(
        rows=[[1], [2]], truncated=True, truncated_reason="row_ceiling", truncated_limit=2
    )

    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"]["error_code"] == "row_cap_exceeded"
    assert "more than 2 rows" in out["results"]["revenue"]["error"]


def test_an_over_cap_refresh_that_lost_the_fence_writes_nothing(svc, repos, live, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    before = repos["data"].get(pub["id"], "revenue")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(truncated=True)

    out = live.refresh_shared({**pub, "head_version": (pub["head_version"] or 1) + 5}, actor_user_id="u1")

    assert out.get("superseded") is True
    after = repos["data"].get(pub["id"], "revenue")
    assert (after["object_key"], after["truncated"], after["last_error"]) == (before["object_key"], False, None)
    assert live.snapshot(pub, "revenue")["rows"] == [[1]]


def test_a_viewer_run_over_its_cap_drops_the_cached_rows(svc, repos, live, runner, cache, limits):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[99]])
    live.refresh_viewer(pub, viewer=VIEWER)
    _age_viewer_cache(cache, seconds=7200)
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[99]], truncated=True)

    out = live.refresh_viewer(pub, viewer=VIEWER)

    revenue = out["results"]["revenue"]
    assert revenue["rows"] == [] and revenue["refreshed_at"] is None
    assert revenue["error_code"] == "row_cap_exceeded" and revenue["truncated"] is False
    assert out["results"]["regions"]["rows"] == [[1]]
    assert _cached_rows(cache, "revenue") == []
    snapshot = live.snapshot(pub, "revenue", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"
    assert "more than 1 rows" in snapshot["last_error"]


def test_a_shared_result_stored_truncated_before_the_rule_is_served_as_the_refusal(svc, repos, live):
    from src.artifacts import reader_data_status

    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    with repos["data"].engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_data_snapshots SET truncated = true "
                "WHERE artifact_id = :pid AND query_name = 'revenue'"
            ),
            {"pid": pub["id"]},
        )

    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and snapshot["row_count"] is None and snapshot["truncated"] is False
    assert snapshot["error_code"] == "row_cap_exceeded" and "exceeded its row limit" in snapshot["last_error"]
    assert live.snapshot(pub, "regions")["rows"] == [[1]]
    status = reader_data_status.summarise(live.manifest_for(pub))
    assert status["last_error"]["code"] == "row_cap_exceeded" and status["truncated"] is False


def test_a_viewer_result_stored_truncated_is_refused_also_by_its_result_id(svc, repos, released, cache):
    pub = _artifact(svc, repos, mode="viewer")
    result_id = _viewer_result_id(released, pub)
    for key, raw in list(cache.values.items()):
        payload = json.loads(raw)
        if key.startswith("artdata:") and isinstance(payload, dict) and "results" in payload:
            payload["results"]["revenue"]["truncated"] = True
        elif key == f"artvr-r:{result_id}":
            payload["truncated"] = True
        cache.values[key] = json.dumps(payload)

    snapshot = released.snapshot(pub, "revenue", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"
    assert released.snapshot(pub, "regions", viewer=VIEWER)["rows"] == [[1]]
    found = released.get_viewer_result(pub, result_id, VIEWER)
    assert found["state"] == "withheld" and "rows" not in found and "row limit" in found["reason"]


# -- second review round -------------------------------------------------


def test_a_viewer_result_over_the_byte_cap_is_refused_per_query(svc, repos, live, runner, cache, limits):
    """Viewer mode applies the same per-query byte cap as shared mode: the
    oversized query becomes that query's error, the others still return."""
    limits["max_result_bytes"] = 200
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(columns=["n"], rows=[[i] for i in range(500)])
    out = live.refresh_viewer(pub, viewer=VIEWER)
    assert "limit" in out["results"]["revenue"]["error"]
    assert out["results"]["revenue"]["rows"] == []
    assert out["results"]["regions"]["rows"] == [[1]]
    # The oversized rows never reached the cache either.
    assert all(len(v) < 3000 for v in cache.values.values())


def test_a_failing_entry_does_not_keep_manual_refresh_always_available(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared", refresh_min_interval_s=3600)
    runner.results["SELECT 2 AS n FROM orders"] = RuntimeError("warehouse is down")
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.can_refresh(pub) is False
    assert live.refresh_shared(pub, actor_user_id="u1")["refreshed"] is False
    _age_snapshots(repos, pub["id"], seconds=7200)
    assert live.can_refresh(pub) is True


def test_a_failed_viewer_query_is_retried_inside_the_cadence(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("policy blew up")
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.can_refresh(pub, VIEWER) is True
    del runner.results["SELECT 1 AS n FROM orders"]
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.can_refresh(pub, VIEWER) is False


# -- third review round --------------------------------------------------


def test_two_runs_claiming_the_same_generation_commit_exactly_once(svc, repos, live):
    """Two overlapping shared refreshes both claim generation 1 and both reach
    the commit. Without a real fence, both read "max generation 0" under READ
    COMMITTED and the later upsert silently replaces the earlier one at the
    same generation. The commit's per-artifact lock makes the second run see
    the first one's rows and abandon."""
    import threading

    pub = _artifact(svc, repos, mode="shared")
    original = repos["data"].latest_generation
    # Hold each run at its fence read until the other has reached it too. With
    # the lock in place the second run cannot reach the read while the first
    # holds it, so the wait times out and the first run proceeds alone.
    barrier = threading.Barrier(2)

    def fenced(artifact_id, *, conn=None):
        value = original(artifact_id, conn=conn)
        if conn is not None:
            try:
                barrier.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
        return value

    repos["data"].latest_generation = fenced  # type: ignore[assignment]
    outcomes: list[dict] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            outcomes.append(live.refresh_shared(pub, actor_user_id="u1"))
        except Exception as exc:  # noqa: BLE001 -- surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    finally:
        del repos["data"].latest_generation
    assert not errors
    assert sorted(bool(o["refreshed"]) for o in outcomes) == [False, True]
    loser = next(o for o in outcomes if not o["refreshed"])
    assert loser.get("superseded") is True
    rows = repos["data"].list(pub["id"])
    assert {r["generation"] for r in rows} == {1}
    # Every published row belongs to ONE run: the winner's objects.
    assert len({r["object_key"].split("/")[3] for r in rows}) == 1


# -- typed values are JSON-safe at the source -----------------------------


def _typed_result() -> FakeResult:
    import uuid
    from datetime import date
    from decimal import Decimal

    return FakeResult(
        columns=["d", "t", "x", "u", "b", "nan", "n", "s", "f", "ok", "none"],
        rows=[
            [
                date(2026, 9, 22),
                datetime(2026, 9, 22, 10, 30, tzinfo=UTC),
                Decimal("1.50"),
                uuid.UUID("12345678-1234-5678-1234-567812345678"),
                b"ab",
                float("nan"),
                7,
                "x",
                2.5,
                True,
                None,
            ]
        ],
    )


# What ``POST /api/query`` returns for the same cells: primitives pass
# through, everything else is ``str()`` -- so an artifact reading a query sees
# exactly what an analyst running it sees. A non-finite float has no JSON form
# at all, so it becomes null rather than an unparseable ``NaN``.
_TYPED_ROW = [
    "2026-09-22",
    "2026-09-22 10:30:00+00:00",
    "1.50",
    "12345678-1234-5678-1234-567812345678",
    "b'ab'",
    None,
    7,
    "x",
    2.5,
    True,
    None,
]


def test_typed_values_are_stored_json_safe_by_a_shared_refresh(svc, repos, live, runner, store):
    runner.default = _typed_result()
    pub = _artifact(svc, repos, mode="shared")
    out = live.refresh_shared(pub, actor_user_id="u1")

    assert out["results"]["revenue"]["error"] is None
    row = repos["data"].get(pub["id"], "revenue")
    assert row["last_error"] is None
    payload = json.loads(store.objects[row["object_key"]])
    assert payload["rows"] == [_TYPED_ROW]


def test_typed_values_are_cached_and_returned_json_safe_by_a_viewer_refresh(svc, repos, live, runner, cache):
    runner.default = _typed_result()
    pub = _artifact(svc, repos, mode="viewer")
    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["results"]["revenue"]["error"] is None
    assert out["results"]["revenue"]["rows"] == [_TYPED_ROW]
    # Strict encoding: what the reader route hands to JSONResponse must
    # encode with no ``default=`` fallback and no NaN.
    json.dumps(out, allow_nan=False)
    assert _cached_rows(cache, "revenue") == [_TYPED_ROW]


# -- a snapshot answers for the authority that produced it (review #3) ----


def test_a_snapshot_is_never_served_under_another_backing_account(svc, repos, live, runner):
    """Refresh under a restricted account, switch to an account that may not
    read the table, then widen: the reader must not receive the first
    account's rows, and the old snapshot must not hold the cadence either."""
    pub = _artifact(svc, repos, mode="shared")
    runner.default = FakeResult(rows=[["restricted"]])
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "revenue")["rows"] == [["restricted"]]

    repos["pub"].set_data_settings(pub["id"], data_identity_user_id="u2")
    current = repos["pub"].get(pub["id"])

    assert live.snapshot(current, "revenue") is None
    assert all(q["row_count"] is None for q in live.manifest_for(current)["queries"])
    assert live.can_refresh(current) is True

    runner.default = FakeResult(rows=[["own"]])
    out = live.refresh_shared(current, actor_user_id="u1")
    assert out["refreshed"] is True
    assert runner.calls[-1]["user"]["id"] == "u2"
    assert live.snapshot(current, "revenue")["rows"] == [["own"]]


def test_switching_back_to_the_first_account_does_not_resurrect_its_old_snapshot(svc, repos, live):
    """Bound to the settings generation as well as the account: A -> B -> A
    must not bring back a snapshot produced before either change."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    repos["pub"].set_data_settings(pub["id"], data_identity_user_id="u2")
    repos["pub"].set_data_settings(pub["id"], data_identity_user_id="svc")
    assert live.snapshot(repos["pub"].get(pub["id"]), "revenue") is None


def test_sharing_a_link_rotation_or_trash_keep_the_dashboard(svc, repos, live, runner):
    """Who may READ is the audience rule's business, checked on every serve;
    a sharing change, a link rotation or trash + restore does not change what
    produces the rows, so the snapshot stays servable and nothing re-runs."""
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    ran = len(runner.calls)
    with repos["pub"].engine.begin() as conn:
        repos["pub"].bump_share_generation(conn, pub["id"])  # a sharing change
    repos["pub"].rotate_share_id(pub["id"])
    svc.trash(actor={"id": "u1"}, artifact_id=pub["id"])
    svc.restore(actor={"id": "u1"}, artifact_id=pub["id"])

    current = repos["pub"].get(pub["id"])
    assert current["share_generation"] > pub["share_generation"]
    assert current["data_generation"] == pub["data_generation"]
    assert live.snapshot(current, "revenue")["rows"] == [[1]]
    assert live.can_refresh(current) is False  # still fresh: no re-run forced
    assert len(runner.calls) == ran


@pytest.mark.parametrize(
    ("change", "retires"),
    [
        ({"data_identity_user_id": "u2"}, True),
        ({"remote_allowed": True}, True),
        ({"data_mode": "viewer", "data_identity_user_id": None}, True),
        ({"data_identity_user_id": "svc"}, False),  # re-saving the same account
        ({"refresh_min_interval_s": 7200}, False),
        ({"readership_enabled": True}, False),
        ({"public_snapshot_allowed": True}, False),
    ],
)
def test_only_a_change_of_producer_moves_the_data_generation(svc, repos, live, change, retires):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    repos["pub"].set_data_settings(pub["id"], **change)
    current = repos["pub"].get(pub["id"])
    assert (current["data_generation"] > pub["data_generation"]) is retires
    if current["data_mode"] == "shared":
        served = live.snapshot(current, "revenue")
        assert (served is None) is retires


def test_a_failed_run_under_a_new_account_does_not_carry_the_old_accounts_rows(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    runner.default = FakeResult(rows=[["restricted"]])
    live.refresh_shared(pub, actor_user_id="u1")
    repos["pub"].set_data_settings(pub["id"], data_identity_user_id="u2")
    current = repos["pub"].get(pub["id"])

    runner.default = RuntimeError("warehouse is down")
    out = live.refresh_shared(current, actor_user_id="u1")
    assert out["results"]["revenue"]["error"] == "warehouse is down"
    row = repos["data"].get(pub["id"], "revenue")
    assert row["object_key"] == "" and row["refreshed_at"] is None
    assert row["refreshed_by"] == "u2"
    snapshot = live.snapshot(current, "revenue")
    assert snapshot["rows"] == [] and snapshot["refreshed_at"] is None
    assert snapshot["last_error"] == "warehouse is down"


def test_a_settings_change_waits_for_an_in_flight_commit_and_then_retires_it(svc, repos, live):
    """The commit row-locks the artifact, so a settings change cannot land
    between the fence and the upserts; it waits, and its generation bump
    then retires what the run published."""
    import threading

    pub = _artifact(svc, repos, mode="shared")
    original_upsert = repos["data"].upsert
    changer: list[threading.Thread] = []
    blocked: list[bool] = []

    def upsert(conn, **kw):
        if not changer:
            thread = threading.Thread(
                target=lambda: repos["pub"].set_data_settings(pub["id"], data_identity_user_id="u2")
            )
            thread.start()
            changer.append(thread)
            thread.join(0.5)
            blocked.append(thread.is_alive())
        return original_upsert(conn, **kw)

    repos["data"].upsert = upsert  # type: ignore[method-assign]
    try:
        out = live.refresh_shared(pub, actor_user_id="u1")
    finally:
        del repos["data"].upsert
    changer[0].join(10)
    assert out["refreshed"] is True
    assert blocked == [True], "the settings write must wait for the snapshot commit"
    current = repos["pub"].get(pub["id"])
    assert current["data_identity_user_id"] == "u2"
    assert live.snapshot(current, "revenue") is None


def test_a_refresh_the_audience_rule_no_longer_allows_runs_nothing(svc, repos, live, runner, audience):
    """Re-checked when the job runs, not only when it was enqueued."""
    pub = _artifact(svc, repos, mode="shared")
    audience.ok = False
    with pytest.raises(ArtifactError) as exc:
        live.refresh_shared(pub, actor_user_id="u1")
    assert exc.value.code == "audience_exceeded"
    assert runner.calls == []


def test_a_failed_query_reads_as_one_plain_sentence(svc, repos, live, runner):
    from fastapi import HTTPException

    from src.source_access.refusals import SourceAccessRefusal

    google = (
        "403 POST https://bigquery.googleapis.com/bigquery/v2/projects/billing-proj/jobs?prettyPrint=false: "
        "Caller does not have required permission to use project billing-proj. Grant the caller the "
        "roles/serviceusage.serviceUsageConsumer role, or a custom role with the serviceusage.services.use "
        "permission, by visiting https://console.developers.google.com/iam-admin/iam/admin?project=billing-proj "
        "and then retry. Propagation of new permission may take a few minutes to take effect."
    )
    runner.results["SELECT 1 AS n FROM orders"] = HTTPException(
        status_code=502,
        detail={
            "kind": "cross_project_forbidden",
            "message": google,
            "billing_project": "billing-proj",
            "data_project": "data-proj",
            "hint": "Grant the SA roles/serviceusage.serviceUsageConsumer on the billing project billing-proj.",
        },
    )
    runner.results["SELECT 2 AS n FROM orders"] = SourceAccessRefusal(
        "protected_in_source", hint="You need permission to run BigQuery jobs in project billing-proj."
    )
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")

    text = live.snapshot(pub, "revenue")["last_error"]
    assert "{" not in text and "googleapis.com" not in text and "\n" not in text
    assert "billing-proj" in text and text.endswith(".")
    refused = live.snapshot(pub, "regions")["last_error"]
    assert "protected_in_source" not in refused and "billing-proj" in refused


# -- an authorization failure is not a transient one (review #7) ---------


def _denied() -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=403, detail="Table 'orders' is not in your stack.")


def test_a_shared_authorization_failure_drops_the_accounts_last_rows(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)

    runner.results["SELECT 1 AS n FROM orders"] = _denied()
    live.refresh_shared(pub, actor_user_id="u1")
    row = repos["data"].get(pub["id"], "revenue")
    assert row["object_key"] == "" and row["row_count"] == 0 and row["refreshed_at"] is None
    snapshot = live.snapshot(pub, "revenue")
    assert snapshot["rows"] == [] and "not in your stack" in snapshot["last_error"]
    # The sibling that still succeeds is unaffected.
    assert live.snapshot(pub, "regions")["rows"] == [[1]]


def test_a_viewer_authorization_failure_evicts_the_cached_rows(svc, repos, live, runner, cache):
    pub = _artifact(svc, repos, mode="viewer")
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[99]])
    live.refresh_viewer(pub, viewer=VIEWER)
    _age_viewer_cache(cache, seconds=7200)

    runner.results["SELECT 1 AS n FROM orders"] = _denied()
    out = live.refresh_viewer(pub, viewer=VIEWER)
    revenue = out["results"]["revenue"]
    assert revenue["rows"] == [] and revenue["refreshed_at"] is None
    assert "not in your stack" in revenue["error"]
    assert _cached_rows(cache, "revenue") == []
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == []


def test_cached_viewer_rows_are_rechecked_against_current_table_access(svc, repos, live, runner, cache, access):
    """A revoked grant must not keep being answered out of the cache — on a
    snapshot read and in the manifest — and a withheld result does not hold
    the refresh back behind the cadence: the refresh runs, and the query
    layer's own denial then evicts the rows."""
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]

    access.denied.add(("u2", "orders"))
    snapshot = live.snapshot(pub, "revenue", viewer=VIEWER)
    assert snapshot["rows"] == [] and "not in your stack" in snapshot["last_error"]
    manifest = {q["name"]: q for q in live.manifest_for(pub, viewer=VIEWER)["queries"]}
    assert manifest["revenue"]["row_count"] == 0 and manifest["revenue"]["last_error"]
    assert live.next_allowed_at(pub, VIEWER) is None
    runner.results["SELECT 1 AS n FROM orders"] = _denied()
    again = live.refresh_viewer(pub, viewer=VIEWER)
    assert again["results"]["revenue"]["rows"] == []

    access.denied.clear()  # access restored: the next refresh serves again
    del runner.results["SELECT 1 AS n FROM orders"]
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]


# -- viewer cache commits are atomic (review #18) ------------------------


def test_an_older_viewer_run_cannot_overwrite_a_newer_one_between_check_and_write(
    svc, repos, live, runner, cache, monkeypatch
):
    """The older run is paused AFTER its "is there a newer result?" check and
    BEFORE its write. The newer run must not be able to commit in that gap
    (the commit lock holds it), so the older run writes first and the newer
    one then replaces it — the final cache holds the newer result."""
    import contextvars
    import threading

    pub = _artifact(svc, repos, mode="viewer")
    run_by: contextvars.ContextVar[str] = contextvars.ContextVar("run_by")

    def run(sql, **kw):
        return FakeResult(rows=[[run_by.get()]])

    def refresh_as(name):
        run_by.set(name)
        live.refresh_viewer(pub, viewer=VIEWER)

    runner.run = run  # type: ignore[method-assign]
    in_gap = threading.Event()
    release = threading.Event()
    original = live._viewer_entry_at
    calls: dict[str, int] = {}

    def cached(key):
        name = threading.current_thread().name
        calls[name] = calls.get(name, 0) + 1
        value = original(key)
        if name == "older" and calls[name] == 3:
            in_gap.set()
            release.wait(10)
        return value

    def coordination_down(*args, **kwargs):
        raise CoordinationUnavailable("coordination is down")

    monkeypatch.setattr(live, "_viewer_entry_at", cached)
    monkeypatch.setattr(cache, "lease_acquire", coordination_down)
    older = threading.Thread(name="older", target=refresh_as, args=("older",))
    older.start()
    assert in_gap.wait(10)
    newer = threading.Thread(name="newer", target=refresh_as, args=("newer",))
    newer.start()
    newer.join(0.5)
    assert newer.is_alive(), "the newer run must wait for the older run's commit"
    release.set()
    older.join(10)
    newer.join(10)

    assert _cached_rows(cache, "revenue") == [["newer"]]


# -- usage telemetry (spec 2026-09-26 §2): one data_refresh event per completed run --


@pytest.fixture
def emitted(monkeypatch):
    calls: list[tuple] = []

    def _emit(event_name, artifact, *, actor=None, attributes=None, conn=None):
        if event_name == "agnes.artifact.data_refresh":  # not the create's version event
            calls.append((event_name, artifact["id"], actor, dict(attributes or {})))

    monkeypatch.setattr("src.artifacts.usage_telemetry.emit", _emit)
    return calls


def test_a_completed_shared_refresh_emits_one_data_refresh_event(svc, repos, live, emitted):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    assert emitted == [
        ("agnes.artifact.data_refresh", pub["id"], {"id": "u1"}, {"agnes.data.mode": "shared", "agnes.data.ok": True})
    ]
    # Inside the cadence nothing ran, so nothing completed.
    live.refresh_shared(pub, actor_user_id="u1")
    assert len(emitted) == 1


def test_a_principal_requested_shared_refresh_exports_no_identity(svc, repos, live, emitted):
    """Devin 4113370508: an agent-requested refresh is not the person
    behind the agent acting — the event's actor is marked as a principal,
    so ``is_human`` is false and no identity is exported."""
    from src.artifacts.usage_telemetry import is_human

    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1", by_principal=True)
    ((_name, _pid, actor, _attrs),) = emitted
    assert actor["id"] == "u1" and is_human(actor) is False


def test_enqueue_refresh_carries_whether_a_principal_asked(live, repos):
    payloads: list[dict] = []

    class _Jobs:
        def enqueue(self, kind, payload, **_kw):
            payloads.append(payload)
            return {"id": f"job{len(payloads)}"}

    live._jobs = _Jobs()
    live.enqueue_refresh("p1", "u1", by_principal=True)
    live.enqueue_refresh("p2", "u1")
    assert [p["requested_by_principal"] for p in payloads] == [True, False]


def test_initial_shared_run_is_enqueued_once_and_only_when_nothing_is_current(svc, repos, live, audience):
    jobs: list[dict] = []

    class _Jobs:
        def enqueue(self, kind, payload, **_kw):
            jobs.append(payload)
            return {"id": f"job{len(jobs)}"}

    live._jobs = _Jobs()
    pub = _artifact(svc, repos, mode="shared")
    assert live.enqueue_initial_run(pub, "u1", by_principal=True) == "job1"
    assert jobs[0]["requested_by_principal"] is True
    audience.ok = False
    assert live.enqueue_initial_run(pub, "u1") is None
    audience.ok = True
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.enqueue_initial_run(pub, "u1") is None
    viewer_pub = _artifact(svc, repos, mode="viewer")
    assert live.enqueue_initial_run(viewer_pub, "u1") is None
    assert len(jobs) == 1


@pytest.fixture
def queued_jobs(live, monkeypatch):
    jobs: list[dict] = []

    class _Jobs:
        def enqueue(self, kind, payload, **kw):
            jobs.append({**payload, "key": kw.get("idempotency_key")})
            return {"id": f"job{len(jobs)}"}

    live._jobs = _Jobs()
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    return jobs


def test_pinning_another_version_queues_a_run_when_its_queries_have_no_snapshot(svc, repos, live, queued_jobs):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    pub = _replace_head_queries(svc, repos, pub, [{"name": "other", "sql": "SELECT 3 AS n FROM orders"}])
    queued_jobs.clear()
    svc.set_head(actor={"id": "u1"}, artifact_id=pub["id"], mode="pinned", number=1)
    assert queued_jobs == []
    svc.set_head(actor={"id": "u1"}, artifact_id=pub["id"], mode="pinned", number=2)
    assert len(queued_jobs) == 1


def test_a_partial_settings_change_that_invalidates_the_snapshot_queues_a_run(
    svc, repos, live, queued_jobs, monkeypatch
):
    monkeypatch.setattr(svc, "_require_audience_covers", lambda *a, **k: None)
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    queued_jobs.clear()
    svc.set_data_settings(actor={"id": "u1"}, artifact_id=pub["id"], remote_allowed=True)
    assert len(queued_jobs) == 1


def test_a_completed_viewer_refresh_emits_one_event_as_the_viewer(svc, repos, live, emitted):
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    assert emitted == [
        ("agnes.artifact.data_refresh", pub["id"], VIEWER, {"agnes.data.mode": "viewer", "agnes.data.ok": True})
    ]


def test_a_failing_telemetry_hook_never_fails_the_refresh(svc, repos, live, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("telemetry down")

    pub = _artifact(svc, repos, mode="shared")
    monkeypatch.setattr("src.artifacts.usage_telemetry.emit", boom)
    assert live.refresh_shared(pub, actor_user_id="u1")["refreshed"] is True


def test_a_failed_query_reports_ok_false_and_no_error_text(svc, repos, live, runner, emitted):
    pub = _artifact(svc, repos, mode="shared")
    runner.default = RuntimeError("warehouse said: secret detail")
    live.refresh_shared(pub, actor_user_id=None)
    ((_name, _pid, actor, attrs),) = emitted
    assert actor is None and attrs == {"agnes.data.mode": "shared", "agnes.data.ok": False}


_BQ_TABLE_MODE = {"web_sessions": "service", "mat_sessions": "service"}


class BigQueryCatalog:
    def list_by_source(self, source_type):
        return [r for r in self.list_all() if r.get("source_type") == source_type]

    def list_all(self):
        return [
            {"id": "orders", "query_mode": "local", "source_type": "keboola"},
            {
                "id": "web_sessions",
                "query_mode": "remote",
                "source_type": "bigquery",
                "enforcement_mode": _BQ_TABLE_MODE["web_sessions"],
            },
            {
                "id": "mat_sessions",
                "query_mode": "materialized",
                "source_type": "bigquery",
                "enforcement_mode": _BQ_TABLE_MODE["mat_sessions"],
            },
        ]


def _records_service_bases(monkeypatch, runner, bases):
    from src.source_access import bq_references
    from src.source_access.bq_references import DryRun

    billing = SimpleNamespace(projects=SimpleNamespace(billing="data-prj"))
    real = runner.run

    def _run(sql, **kwargs):
        bq_references._note_source_bases(billing, "SELECT 1", DryRun(0, tuple(bases), "SELECT"))
        return real(sql, **kwargs)

    monkeypatch.setattr(runner, "run", _run)


def _set_table_modes(monkeypatch, **modes):
    for table, mode in modes.items():
        monkeypatch.setitem(_BQ_TABLE_MODE, table, mode)


def _refresh_counter(repos, artifact_id):
    with repos["data"].engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT COALESCE(SUM(value), 0) FROM artifact_counters WHERE scope = 'refreshes' AND key = :k"),
            {"k": artifact_id},
        ).scalar()


@pytest.fixture
def bq_passthrough(live, monkeypatch):
    import src.source_access.session_origin as so

    live._catalog = BigQueryCatalog()
    _set_table_modes(monkeypatch, web_sessions="passthrough", mat_sessions="passthrough")
    table = {
        "sess_pat": SimpleNamespace(origin="agent_pat", surface=SimpleNamespace(value="api"), agent_id="a1"),
        "sess_web": SimpleNamespace(origin="session", surface=SimpleNamespace(value="web"), agent_id=None),
    }
    monkeypatch.setattr(so, "_get_session", lambda sid: table.get(sid))
    return live


def _in_session(session_id):
    return SimpleNamespace(state=SimpleNamespace(token_payload={"scope": "chat", "chat_session_id": session_id}))


def _bq_viewer_artifact(svc, repos, live, monkeypatch):
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    pub = _artifact(svc, repos, mode="viewer", remote_allowed=True)
    live.store.objects[repos["pub"].get_version(pub["id"], 1)["queries_key"]] = json.dumps(
        {"schema": 1, "queries": [{"name": "sessions", "sql": "SELECT 1 AS n FROM web_sessions", "max_rows": 10}]}
    ).encode()
    return pub


def test_a_refused_session_gets_no_cached_viewer_rows(svc, repos, bq_passthrough, runner, cache, monkeypatch):
    from src.artifacts.agent_access import read_query
    from src.source_access.refusals import SourceAccessRefusal

    live = bq_passthrough
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    cache_before, runs_before, charged_before = (
        dict(cache.values),
        len(runner.calls),
        _refresh_counter(repos, pub["id"]),
    )

    with pytest.raises(SourceAccessRefusal) as exc:
        read_query(pub, "sessions", level="read", viewer=VIEWER, live=live, http_request=_in_session("sess_pat"))
    assert exc.value.reason == "principal_unresolvable"

    assert cache.values == cache_before
    assert len(runner.calls) == runs_before
    assert _refresh_counter(repos, pub["id"]) == charged_before


@pytest.mark.parametrize(("session_id", "served"), [("sess_pat", False), ("sess_web", True)])
def test_selection_grounding_serves_cached_viewer_rows_only_to_a_person_session(
    svc, repos, bq_passthrough, runner, monkeypatch, session_id, served
):
    from app.chat import artifact_selection_rich as rich

    live = bq_passthrough
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    runs_before = len(runner.calls)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr("app.artifacts.access.agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: "read")
    selection = rich.parse_rich_selection({"kind": "pick", "text": "n", "query": "sessions"})
    target = SimpleNamespace(artifact_id=pub["id"], version=1)

    resolved, dropped = rich._resolve_queries(VIEWER, pub, target, selection, session_id=session_id)

    if served:
        assert [d.name for d in resolved] == ["sessions"]
        assert dropped == []
    else:
        assert resolved == []
        assert dropped == [{"name": "sessions", "reason": "principal_unresolvable"}]
    assert len(runner.calls) == runs_before


def test_a_refused_refresh_leaves_the_cache_and_counters_untouched(
    svc, repos, bq_passthrough, runner, cache, monkeypatch
):
    from src.source_access.refusals import SourceAccessRefusal

    live = bq_passthrough
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    for key in list(cache.values):
        payload = json.loads(cache.values[key])
        payload["refreshed_at"] = "2000-01-01T00:00:00+00:00"
        cache.values[key] = json.dumps(payload)
    cache_before, runs_before, charged_before = (
        dict(cache.values),
        len(runner.calls),
        _refresh_counter(repos, pub["id"]),
    )

    assert charged_before >= 1
    assert live.next_allowed_at(pub, VIEWER) is None

    with pytest.raises(SourceAccessRefusal):
        live.refresh_viewer(pub, viewer=VIEWER, http_request=_in_session("sess_pat"))

    assert cache.values == cache_before
    assert len(runner.calls) == runs_before
    assert _refresh_counter(repos, pub["id"]) == charged_before


@pytest.mark.parametrize("request_factory", [lambda: None, lambda: _in_session("sess_web")], ids=["browser", "person"])
def test_a_person_still_gets_the_cached_viewer_rows(svc, repos, bq_passthrough, runner, monkeypatch, request_factory):
    from src.artifacts.agent_access import read_query

    live = bq_passthrough
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    runs_before = len(runner.calls)

    out = read_query(pub, "sessions", level="read", viewer=VIEWER, live=live, http_request=request_factory())

    assert out["rows"] == [[1]]
    assert len(runner.calls) == runs_before


def test_an_artifact_without_bigquery_is_not_session_checked(svc, repos, bq_passthrough, monkeypatch):
    from src.artifacts.agent_access import read_query

    live = bq_passthrough
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)

    out = read_query(pub, "revenue", level="read", viewer=VIEWER, live=live, http_request=_in_session("sess_pat"))
    assert out["rows"] == [[1]]


def _viewer_run_on(cache, key: str, day: str) -> None:
    payload = json.loads(cache.values[key])
    for entry in payload["results"].values():
        entry["run_date"] = day
    cache.values[key] = json.dumps(payload)


def test_with_retention_off_a_failed_refresh_over_an_earlier_day_reports_its_error(svc, repos, live, runner, cache):
    live.limits = {**live.limits, "viewer_result_retention_s": 0}
    pub = _artifact(svc, repos, mode="viewer")
    live.refresh_viewer(pub, viewer=VIEWER)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    _viewer_run_on(cache, live._viewer_cache_key(pub, VIEWER), yesterday)
    assert live.snapshot(pub, "revenue", viewer=VIEWER) is None
    runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse is down")

    refreshed = live.refresh_viewer(pub, viewer=VIEWER)["results"]["revenue"]
    assert refreshed["rows"] == [] and "warehouse is down" in refreshed["error"]
    served = live.snapshot(pub, "revenue", viewer=VIEWER)
    assert served["rows"] == [] and "warehouse is down" in served["last_error"]


def _bq_shared_artifact(svc, repos, live, table="web_sessions"):
    pub = _artifact(svc, repos, mode="shared", remote_allowed=True)
    live.store.objects[repos["pub"].get_version(pub["id"], 1)["queries_key"]] = json.dumps(
        {"schema": 1, "queries": [{"name": "sessions", "sql": f"SELECT 1 AS n FROM {table}", "max_rows": 10}]}
    ).encode()
    return pub


def _service_mode(monkeypatch):
    _set_table_modes(monkeypatch, web_sessions="service", mat_sessions="service")


def _passthrough_mode(monkeypatch):
    _set_table_modes(monkeypatch, web_sessions="passthrough", mat_sessions="passthrough")


def test_a_service_mode_shared_snapshot_is_refused_once_passthrough_is_on(svc, repos, live, monkeypatch):
    from src.artifacts.agent_access import read_query
    from src.source_access.refusals import SourceAccessRefusal

    live._catalog = BigQueryCatalog()
    pub = _bq_shared_artifact(svc, repos, live)
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "sessions")["rows"] == [[1]]

    _passthrough_mode(monkeypatch)
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kw: None)

    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert exc.value.reason == "passthrough_path_unsupported"
    with pytest.raises(SourceAccessRefusal):
        read_query(pub, "sessions", level="read", viewer=None, live=live)


def test_a_shared_snapshot_over_a_materialized_bigquery_table_is_refused_in_passthrough(svc, repos, live, monkeypatch):
    from src.source_access.refusals import SourceAccessRefusal

    live._catalog = BigQueryCatalog()
    pub = _bq_shared_artifact(svc, repos, live, table="mat_sessions")
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "sessions")["rows"] == [[1]]

    _passthrough_mode(monkeypatch)

    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert exc.value.reason == "passthrough_path_unsupported"


@pytest.mark.parametrize("table", ["web_sessions", "mat_sessions"])
def test_the_shared_manifest_withholds_service_counts_of_bigquery_data_in_passthrough(
    svc, repos, live, runner, monkeypatch, table
):
    live._catalog = BigQueryCatalog()
    pub = _bq_shared_artifact(svc, repos, live, table=table)
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    served = live.manifest_for(pub)["queries"][0]
    assert served["row_count"] == 1

    _passthrough_mode(monkeypatch)
    manifest = live.manifest_for(pub)
    entry = manifest["queries"][0]

    assert entry["row_count"] is None
    assert entry["truncated"] is False
    assert entry["last_error"] is None
    assert entry["withheld"] is True
    assert (entry["result_duration_ms"], entry["last_attempt_duration_ms"], entry["last_attempt_status"]) == (
        None,
        None,
        None,
    )
    from src.artifacts.reader_data_status import query_states

    assert query_states(manifest)[0]["state"] == "withheld"


def test_the_shared_manifest_keeps_counts_without_bigquery_in_passthrough(svc, repos, live, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _artifact(svc, repos, mode="shared")
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    _passthrough_mode(monkeypatch)

    assert live.manifest_for(pub)["queries"][0]["row_count"] == 1


def test_a_shared_snapshot_without_bigquery_is_still_served_in_passthrough(svc, repos, live, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _artifact(svc, repos, mode="shared")
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    _passthrough_mode(monkeypatch)

    assert live.snapshot(pub, "revenue")["rows"] == [[1]]


def test_a_viewer_entry_cached_in_service_mode_is_not_served_in_passthrough(svc, repos, live, runner, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    _service_mode(monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]

    _passthrough_mode(monkeypatch)

    assert live.snapshot(pub, "sessions", viewer=VIEWER) is None
    assert live.manifest_for(pub, viewer=VIEWER)["queries"][0]["row_count"] is None
    assert live.next_allowed_at(pub, VIEWER) is None
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]


def test_a_viewer_entry_cached_in_passthrough_keeps_two_cadences(svc, repos, live, cache, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    _passthrough_mode(monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    assert cache.ttls[live._viewer_cache_key(pub, VIEWER)] == 7200
    entry = json.loads(cache.values[live._viewer_cache_key(pub, VIEWER)])["results"]["sessions"]
    assert datetime.fromisoformat(entry["expires_at"]) <= datetime.now(UTC) + timedelta(seconds=7200)


def test_a_viewer_entry_cached_in_passthrough_stays_served_after_switching_back(svc, repos, live, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    _passthrough_mode(monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    _service_mode(monkeypatch)

    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]


def test_a_shared_snapshot_of_a_service_table_is_served_next_to_a_passthrough_table(svc, repos, live, monkeypatch):
    live._catalog = BigQueryCatalog()
    _set_table_modes(monkeypatch, web_sessions="service", mat_sessions="passthrough")
    _records_service_bases(monkeypatch, live.runner, [("data-prj", "ops", "web_src")])
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kw: None)

    assert live.snapshot(pub, "sessions")["rows"] == [[1]]


def test_a_shared_snapshot_is_refused_when_only_its_own_table_turns_passthrough(svc, repos, live, monkeypatch):
    from src.source_access.refusals import SourceAccessRefusal

    live._catalog = BigQueryCatalog()
    pub = _bq_shared_artifact(svc, repos, live)
    _service_mode(monkeypatch)
    live.refresh_shared(pub, actor_user_id="u1")
    _set_table_modes(monkeypatch, web_sessions="passthrough")
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kw: None)

    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "sessions")


def test_viewer_cache_stamps_the_mode_of_the_tables_it_reads(svc, repos, live, monkeypatch):
    live._catalog = BigQueryCatalog()
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    _set_table_modes(monkeypatch, web_sessions="service", mat_sessions="passthrough")
    _records_service_bases(monkeypatch, live.runner, [("data-prj", "ops", "web_src")])
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]

    _set_table_modes(monkeypatch, web_sessions="passthrough")

    assert live.snapshot(pub, "sessions", viewer=VIEWER) is None


FETCH_BUNDLE = {
    "schema": 1,
    "fetches": [
        {
            "name": "issues",
            "source": "github",
            "tool": "search_issues",
            "rows_path": "items",
            "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
        }
    ],
    "queries": [
        {"name": "open_issues", "sql": "SELECT count(*) AS n FROM issues", "over": "fetches"},
        {"name": "revenue", "sql": "SELECT 1 AS n FROM orders"},
    ],
}


def _unreachable(*_args, **_kwargs):
    raise AssertionError("a query over fetches reached the catalog")


@pytest.mark.parametrize(("switch_on", "code"), [(True, "fetch_execution_unavailable"), (False, "fetches_disabled")])
def test_a_query_over_fetches_never_reaches_the_catalog_runner(monkeypatch, switch_on, code):
    from src.artifacts import mcp_fetch_admission
    from src.artifacts.live_data import LiveDataService
    from src.artifacts.queries import parse_manifest

    monkeypatch.setattr(mcp_fetch_admission, "enabled", lambda: switch_on)
    runner = FakeRunner()
    live = LiveDataService(
        repo=None,
        data_repo=None,
        store=None,
        runner=runner,
        cache=FakeCache(),
        limits={"query_timeout_s": 5, "max_rows_per_query": 10},
        dependency_resolver=_unreachable,
    )
    manifest = parse_manifest(FETCH_BUNDLE)
    over = manifest.get("open_issues")
    with pytest.raises(ArtifactError) as run:
        live._run(over, {"id": "u1"})
    assert run.value.code == code
    with pytest.raises(ArtifactError) as resolve:
        live._resolve_executable(over)
    assert resolve.value.code == code
    entry = live._viewer_entry(
        over,
        artifact={"id": "a1"},
        manifest=manifest,
        viewer={"id": "u1"},
        http_request=None,
        previous={"open_issues": {"rows": [[9]], "expires_at": "2999-01-01T00:00:00+00:00"}},
        prior_cache={},
        attempt="2026-11-11T00:00:00+00:00",
        expires_at="2026-11-11T01:00:00+00:00",
    )
    assert entry["error_code"] == code and entry["rows"] == [] and entry["row_count"] == 0
    assert live._query_table_ids(over) == []
    assert runner.calls == []


class ReaderGate:
    def __init__(self) -> None:
        self.asked: list[Any] = []
        self.refuse: Any = lambda reader: False

    def __call__(self, artifact: dict, *, reader: Any, status_code: int = 409) -> None:
        self.asked.append(reader)
        if self.refuse(reader):
            raise ArtifactError(
                "audience_exceeded",
                status_code,
                "the live data of this artifact is not open to you",
                extra={"reason": "reader"},
            )


@pytest.fixture(autouse=True)
def reader_gate(monkeypatch) -> ReaderGate:
    gate = ReaderGate()
    monkeypatch.setattr("src.artifacts.audience.require_audience", gate)
    return gate


_PUBLISHER = {"id": "u1"}


def _publish(svc, pub, queries=None, content="<p>b</p>", data_reader: Any = _PUBLISHER) -> dict:
    return svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": content},
        note=None,
        base_version=pub["head_version"],
        title=None,
        design_system_ref=None,
        queries=queries,
        data_reader=data_reader,
    )


def test_a_shared_create_whose_query_is_over_its_cap_is_refused_and_leaves_no_artifact(
    svc, repos, runner, limits, monkeypatch
):
    monkeypatch.setattr(svc, "_check_data_settings_gates", lambda **kwargs: None)
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(truncated=True)

    with pytest.raises(ArtifactError) as exc:
        svc.create(
            actor={"id": "u1"},
            title="t",
            content={"html": "<p>a</p>"},
            visibility="instance",
            instance_audience="everyone",
            reader_menu=True,
            password=None,
            design_system_ref=None,
            queries=QUERIES,
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc"},
            data_reader={"id": "u1"},
        )

    assert (exc.value.code, exc.value.status) == ("row_cap_exceeded", 422)
    assert "'revenue'" in exc.value.message
    assert repos["pub"].list_all() == []
    assert {c["user"]["id"] for c in runner.calls} == {"svc"}
    assert {c["shared_identity"] for c in runner.calls} == {True}


def test_a_shared_update_whose_changed_query_is_over_its_cap_is_refused(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)

    with pytest.raises(ArtifactError) as exc:
        _publish(svc, pub, [QUERIES[0], {"name": "regions", "sql": "SELECT 3 AS n FROM orders"}])

    assert (exc.value.code, exc.value.status) == ("row_cap_exceeded", 422)
    assert "'regions'" in exc.value.message
    assert [c["sql"] for c in runner.calls] == ["SELECT 3 AS n FROM orders"]
    assert repos["pub"].get(pub["id"])["head_version"] == pub["head_version"]


def test_a_text_only_or_unchanged_publish_runs_no_query(svc, repos, runner):
    pub = _artifact(svc, repos, mode="shared")
    runner.calls.clear()

    written = _publish(svc, pub)
    pub = repos["pub"].get(pub["id"])
    again = _publish(svc, pub, [{**QUERIES[0], "description": "renamed"}, QUERIES[1]])

    assert runner.calls == []
    assert "warnings" not in written and "warnings" not in again


def test_lowering_max_rows_counts_as_a_changed_query(svc, repos, runner):
    pub = _artifact(svc, repos, mode="shared", queries=[{**QUERIES[0], "max_rows": 10}])
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(rows=[[1], [2]], truncated=True)

    with pytest.raises(ArtifactError) as exc:
        _publish(svc, pub, [{**QUERIES[0], "max_rows": 2}])

    assert exc.value.code == "row_cap_exceeded"
    assert [c["max_rows"] for c in runner.calls] == [2]


def test_a_viewer_mode_publish_is_not_checked_and_says_why(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="viewer")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)

    written = _publish(svc, pub, [{"name": "regions", "sql": "SELECT 3 AS n FROM orders"}])

    assert runner.calls == []
    [warning] = written["warnings"]
    assert warning["code"] == "row_check_unavailable" and warning["query"] is None
    assert "each reader" in warning["reason"]


def test_a_check_that_cannot_run_lets_the_publish_through_with_a_warning(svc, repos, runner, limits, monkeypatch):
    pub = _artifact(svc, repos, mode="shared")
    limits["publish_row_check_s"] = 3
    runner.results["SELECT 3 AS n FROM orders"] = TimeoutError("the warehouse did not answer in time")
    ticks = iter([0.0, 0.0, 0.0, 10.0])
    monkeypatch.setattr("src.artifacts.publish_row_check.monotonic", lambda: next(ticks, 10.0))

    written = _publish(
        svc,
        pub,
        [
            {"name": "revenue", "sql": "SELECT 3 AS n FROM orders"},
            {"name": "regions", "sql": "SELECT 4 AS n FROM orders"},
        ],
    )

    assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
    assert [(c["sql"], c["timeout_s"]) for c in runner.calls] == [("SELECT 3 AS n FROM orders", 3)]
    warnings = {w["query"]: w for w in written["warnings"]}
    assert set(warnings) == {"revenue", "regions"}
    assert {w["code"] for w in warnings.values()} == {"row_check_unavailable"}
    assert "deadline" in warnings["regions"]["reason"]


def test_a_shared_artifact_without_a_usable_account_publishes_with_a_warning(svc, repos, live, runner):
    pub = _artifact(svc, repos, mode="shared")
    live.users.rows["svc"]["active"] = False

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert runner.calls == []
    [warning] = written["warnings"]
    assert (warning["code"], warning["query"]) == ("row_check_unavailable", "revenue")


def _notifications(monkeypatch) -> list[tuple[str, dict]]:
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: sent.append((user, payload))
    )
    return sent


def test_the_owner_is_told_once_when_a_shared_refresh_goes_over_the_cap(svc, repos, live, runner, limits, monkeypatch):
    sent = _notifications(monkeypatch)
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(truncated=True)

    _age_snapshots(repos, pub["id"], seconds=7200)
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    live.refresh_shared(pub, actor_user_id="u1")

    [(user, payload)] = sent
    assert user == "u1"
    assert payload["kind"] == "artifact_row_cap"
    assert payload["event_key"] == f"artifact_row_cap:{pub['id']}:revenue:{pub['head_version']}"
    assert payload["target_id"] == pub["id"] and payload["url"].startswith(f"/artifacts/{pub['id']}")
    assert "SELECT" not in json.dumps(payload)


def test_an_over_cap_refresh_that_lost_the_fence_tells_nobody(svc, repos, live, runner, limits, monkeypatch):
    sent = _notifications(monkeypatch)
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    _age_snapshots(repos, pub["id"], seconds=7200)
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(truncated=True)

    out = live.refresh_shared({**pub, "head_version": (pub["head_version"] or 1) + 5}, actor_user_id="u1")

    assert out.get("superseded") is True
    assert sent == []


def test_a_publish_that_inherits_an_older_over_cap_bundle_is_refused(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    _publish(svc, pub, [QUERIES[0], {"name": "regions", "sql": "SELECT 3 AS n FROM orders"}])
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 2 AS n FROM orders"] = FakeResult(truncated=True)
    runner.calls.clear()

    with pytest.raises(ArtifactError) as exc:
        svc.submit_version(
            actor={"id": "u1"},
            artifact_id=pub["id"],
            content={"html": "<p>c</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
            require_head=False,
            data_reader={"id": "u1"},
        )

    assert exc.value.code == "row_cap_exceeded" and "'regions'" in exc.value.message
    assert [c["sql"] for c in runner.calls] == ["SELECT 2 AS n FROM orders"]
    assert repos["pub"].get(pub["id"])["head_version"] == 2


def test_a_check_slower_than_its_deadline_lets_the_publish_through_on_time(svc, repos, runner, limits, monkeypatch):
    import threading

    pub = _artifact(svc, repos, mode="shared")
    limits["publish_row_check_s"] = 1
    release = threading.Event()
    finished: list[str] = []
    real = runner.run

    def slow(sql, **kwargs):
        release.wait(60)
        finished.append(sql)
        return real(sql, **kwargs)

    monkeypatch.setattr(runner, "run", slow)
    try:
        written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

        assert finished == []
        assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
        [warning] = written["warnings"]
        assert (warning["code"], warning["query"], warning["reason_code"]) == (
            "row_check_unavailable",
            "revenue",
            "deadline",
        )
    finally:
        release.set()


def test_a_spent_daily_version_quota_refuses_before_any_query_runs(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_versions_per_day"] = 1
    runner.calls.clear()

    with pytest.raises(ArtifactError) as exc:
        _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert exc.value.code == "quota_exceeded"
    assert runner.calls == []


def test_a_working_copy_publish_never_runs_the_row_check(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    _publish(svc, pub, [QUERIES[0], {"name": "regions", "sql": "SELECT 3 AS n FROM orders"}])
    svc.set_head(actor={"id": "u1"}, artifact_id=pub["id"], mode="pinned", number=1)
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    runner.calls.clear()

    written = svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>c</p>"},
        note=None,
        base_version=2,
        title=None,
        design_system_ref=None,
        check_row_cap=False,
    )

    assert written["number"] == 3 and "warnings" not in written
    assert runner.calls == []


def test_a_row_check_that_cannot_start_lets_the_publish_through(svc, repos, live, runner, monkeypatch):
    pub = _artifact(svc, repos, mode="shared")

    def broken(*args, **kwargs):
        raise RuntimeError("no live data service on this server")

    monkeypatch.setattr(live, "row_check_identity", broken)
    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
    [warning] = written["warnings"]
    assert (warning["code"], warning["query"]) == ("row_check_unavailable", "revenue")
    assert runner.calls == []


def test_a_row_check_still_queued_at_its_deadline_never_starts(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from src.artifacts import publish_row_check
    from src.artifacts.queries import parse_manifest

    pool = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(publish_row_check, "_EXECUTOR", pool)
    release = threading.Event()
    pool.submit(release.wait, 10)
    built: list[bool] = []

    try:
        out = publish_row_check.check(
            lambda: built.append(True),
            {"publish_row_check_s": 1},
            data_mode="shared",
            identity_user_id="svc",
            candidate=parse_manifest(QUERIES),
            head=None,
        )
    finally:
        release.set()
        pool.shutdown(wait=True)

    assert {w["query"] for w in out} == {"revenue", "regions"}
    assert all("deadline" in w["reason"] for w in out)
    assert built == []


def test_a_row_check_that_gets_no_thread_lets_the_publish_through(svc, repos, runner, monkeypatch):
    pub = _artifact(svc, repos, mode="shared")

    def no_thread(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr("src.artifacts.publish_row_check._EXECUTOR", SimpleNamespace(submit=no_thread))
    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
    [warning] = written["warnings"]
    assert (warning["code"], warning["query"]) == ("row_check_unavailable", "revenue")
    assert runner.calls == []


def test_a_row_check_that_starts_after_its_deadline_still_reports_every_query(monkeypatch):
    from concurrent.futures import Future

    from src.artifacts import publish_row_check
    from src.artifacts.queries import parse_manifest

    clock = iter([0.0, 5.0, 5.0, 5.0, 5.0])
    monkeypatch.setattr(publish_row_check, "monotonic", lambda: next(clock))

    class Inline:
        def submit(self, fn, *args):
            done: Future = Future()
            done.set_result(fn(*args))
            return done

    monkeypatch.setattr(publish_row_check, "_EXECUTOR", Inline())
    built: list[bool] = []
    out = publish_row_check.check(
        lambda: built.append(True),
        {"publish_row_check_s": 1},
        data_mode="shared",
        identity_user_id="svc",
        candidate=parse_manifest(QUERIES),
        head=None,
    )

    assert {w["query"] for w in out} == {"revenue", "regions"}
    assert all("deadline" in w["reason"] for w in out)
    assert built == []


def test_an_engine_error_never_reaches_the_publish_warning(svc, repos, runner):
    pub = _artifact(svc, repos, mode="shared")
    runner.results["SELECT 3 AS n FROM orders"] = RuntimeError("Conversion Error: could not convert 'ACME-SECRET-42'")

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    [warning] = written["warnings"]
    assert (warning["query"], warning["reason_code"]) == ("revenue", "engine_error")
    assert "ACME-SECRET-42" not in json.dumps(written["warnings"])


def test_a_report_outside_its_accounts_audience_is_not_checked(svc, repos, runner, limits, audience):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    audience.ok = False

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert runner.calls == []
    assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
    [warning] = written["warnings"]
    assert (warning["code"], warning["query"], warning["reason_code"]) == (
        "row_check_unavailable",
        "revenue",
        "not_started",
    )


def test_an_admin_capped_editor_gets_no_row_check_where_the_data_route_refuses(
    svc, repos, runner, limits, audience, reader_gate
):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    reader_gate.refuse = lambda reader: True
    runner.calls.clear()

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}])

    assert audience.ok is True
    assert reader_gate.asked == [_PUBLISHER]
    assert runner.calls == []
    assert repos["pub"].get(pub["id"])["head_version"] == written["number"]
    [warning] = written["warnings"]
    assert (warning["code"], warning["query"], warning["reason_code"]) == (
        "row_check_unavailable",
        "revenue",
        "not_started",
    )


def test_a_chat_session_publisher_is_judged_by_its_session_readers(svc, repos, runner, limits, reader_gate):
    from src.artifacts.audience import READER_SESSION_KEY

    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    chat = {"id": "u1", READER_SESSION_KEY: "chat-1"}
    reader_gate.refuse = lambda reader: isinstance(reader, dict) and reader.get(READER_SESSION_KEY) is not None
    runner.calls.clear()

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}], data_reader=chat)

    assert reader_gate.asked == [chat]
    assert runner.calls == []
    assert [(w["query"], w["reason_code"]) for w in written["warnings"]] == [("revenue", "not_started")]


def test_a_browser_reader_covered_by_the_account_audience_gets_the_row_check(
    svc, repos, runner, limits, reader_gate, monkeypatch
):
    from src.artifacts.session_readers import BrowserReader

    monkeypatch.setattr("src.artifacts.audience.data_approvals_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.audience.needs_approval", lambda artifact, reader: False)
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    browser = BrowserReader({"id": "u1"})

    with pytest.raises(ArtifactError) as exc:
        _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}], data_reader=browser)

    assert exc.value.code == "row_cap_exceeded"
    assert reader_gate.asked == [browser]


def test_a_reader_who_relies_on_a_data_approval_gets_no_row_check(svc, repos, runner, limits, reader_gate, monkeypatch):
    from src.artifacts.session_readers import BrowserReader

    monkeypatch.setattr("src.artifacts.audience.data_approvals_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.audience.needs_approval", lambda artifact, reader: True)
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT id FROM orders"] = FakeResult(truncated=True)
    runner.calls.clear()

    written = _publish(
        svc, pub, [{"name": "probe", "sql": "SELECT id FROM orders"}], data_reader=BrowserReader({"id": "u1"})
    )

    assert runner.calls == []
    assert [(w["query"], w["reason_code"]) for w in written["warnings"]] == [("probe", "not_started")]


def test_a_publish_with_no_data_reader_gets_no_row_check(svc, repos, runner, limits, reader_gate):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    runner.calls.clear()

    written = _publish(svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}], data_reader=None)

    assert reader_gate.asked == []
    assert runner.calls == []
    assert [(w["query"], w["reason_code"]) for w in written["warnings"]] == [("revenue", "not_started")]


def test_a_create_by_a_chat_session_gets_no_row_check(svc, repos, runner, limits, monkeypatch, reader_gate):
    from src.artifacts.audience import READER_SESSION_KEY

    monkeypatch.setattr(svc, "_check_data_settings_gates", lambda **kwargs: None)
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 1 AS n FROM orders"] = FakeResult(truncated=True)

    created = svc.create(
        actor={"id": "u1"},
        title="t",
        content={"html": "<p>a</p>"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
        queries=QUERIES,
        data_settings={"data_mode": "shared", "data_identity_user_id": "svc"},
        data_reader={"id": "u1", READER_SESSION_KEY: "chat-1"},
    )

    assert runner.calls == []
    assert {w["reason_code"] for w in created["warnings"]} == {"not_started"}


def test_an_agent_publishing_shared_data_gets_no_row_check(svc, runner, limits, reader_gate):
    from src.artifacts.queries import parse_manifest

    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    runner.calls.clear()

    out = svc._publish_row_check(
        "shared",
        "svc",
        parse_manifest([{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}]),
        None,
        actor={"id": "u1", "agent_id": "agent-1"},
        data_reader={"id": "u1"},
    )

    assert runner.calls == []
    assert reader_gate.asked == []
    assert [(w["query"], w["reason_code"]) for w in out] == [("revenue", "not_started")]


def test_an_oversized_document_is_refused_for_its_size_before_any_query_runs(svc, repos, runner, limits):
    pub = _artifact(svc, repos, mode="shared")
    limits["max_rows_per_query"] = 1
    runner.results["SELECT 3 AS n FROM orders"] = FakeResult(truncated=True)
    limits["max_html_bytes"] = 64
    runner.calls.clear()

    with pytest.raises(ArtifactError) as exc:
        _publish(
            svc, pub, [{"name": "revenue", "sql": "SELECT 3 AS n FROM orders"}], content="<p>" + "x" * 200 + "</p>"
        )

    assert exc.value.status == 413
    assert runner.calls == []


class TimeBoundCatalog(FakeCatalog):
    def __init__(self, bound: str) -> None:
        self.rule = f"SELECT * FROM orders WHERE CURRENT_TIMESTAMP < TIMESTAMPTZ '{bound}'"

    def list_all(self):
        return [{**row, "access_policy_sql": self.rule} if row["id"] == "orders" else row for row in CATALOG]


def test_a_shared_result_past_a_time_bound_hides_its_timing_and_reads_as_withheld(svc, repos, live):
    from src.artifacts.reader_data_status import query_states

    timing = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")
    shown = {q["name"]: q for q in live.manifest_for(pub)["queries"]}["revenue"]
    assert shown["last_attempt_status"] == "succeeded" and "withheld" not in shown

    live._catalog = TimeBoundCatalog((datetime.now(UTC) - timedelta(minutes=10)).isoformat())
    _age_snapshots(repos, pub["id"], seconds=3600)
    manifest = live.manifest_for(pub)
    entry = {q["name"]: q for q in manifest["queries"]}["revenue"]
    assert entry["withheld"] is True and [entry[k] for k in timing] == [None, None, None]
    assert {q["name"]: q["state"] for q in query_states(manifest)}["revenue"] == "withheld"
    snapshot = live.snapshot(pub, "revenue", include_rows=False)
    assert [snapshot[k] for k in timing] == [None, None, None]


def _core(live):
    from src.artifacts.compute import ArtifactCompute

    return ArtifactCompute(live)


def _reader(pub, viewer=VIEWER):
    from src.artifacts.compute import ComputeContext, PersonOrigin

    return ComputeContext.in_process(pub, viewer, origin=PersonOrigin.for_user(viewer))


def _direct(live, pub, viewer=VIEWER, names=None, cancelled=None) -> list[dict]:
    import threading

    lines: list = []
    core = _core(live)
    queries = core._compute_items(pub, viewer, names or live.manifest(pub).names)
    core._compute_run_all(
        _reader(pub, viewer),
        queries,
        generation=1,
        emit=lines.append,
        cancelled=cancelled or threading.Event(),
        room=threading.Semaphore(100),
    )
    return [json.loads(line.wire) for line in lines]


def _switch_on(monkeypatch) -> None:
    from app import switches
    from src.artifacts import manifest_cache

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == manifest_cache.SWITCH or real(name))
    manifest_cache.clear()


def test_w4_a_direct_open_runs_as_the_reader_and_returns_the_rows_a_refresh_returns(
    svc, repos, live, runner, monkeypatch
):
    pub = _artifact(svc, repos, mode="viewer")
    plain_run = runner.run

    def policied(sql, *, user, **kwargs):
        plain_run(sql, user=user, **kwargs)
        return FakeResult(columns=["who", "n"], rows=[[user["id"], int(sql.split()[1])]])

    monkeypatch.setattr(runner, "run", policied)
    lines = _direct(live, pub)
    refreshed = live.refresh_viewer(pub, viewer=VIEWER)["results"]
    assert {line["name"]: line["rows"] for line in lines} == {
        name: refreshed[name]["rows"] for name in ("revenue", "regions")
    }
    assert {line["name"]: line["rows"] for line in lines} == {"revenue": [["u2", 1]], "regions": [["u2", 2]]}
    assert all(call["user"] == VIEWER and call["shared_identity"] is False for call in runner.calls)
    assert all(line["generation"] == 1 and line["row_count"] == 1 and line["truncated"] is False for line in lines)


def test_w5_a_table_turned_remote_fails_its_own_line_and_the_rest_still_stream(svc, repos, live, runner, monkeypatch):
    _switch_on(monkeypatch)
    monkeypatch.setattr(sys.modules[__name__], "CATALOG", [*CATALOG, {"id": "ledger", "query_mode": "local"}])
    queries = [
        {"name": "revenue", "sql": "SELECT 1 AS n FROM orders"},
        {"name": "late", "sql": "SELECT 2 AS n FROM ledger"},
    ]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    assert live.manifest(pub).names == ["revenue", "late"]
    monkeypatch.setattr(sys.modules[__name__], "CATALOG", [*CATALOG, {"id": "ledger", "query_mode": "remote"}])
    lines = {line["name"]: line for line in _direct(live, pub)}
    from src.artifacts import manifest_cache

    manifest_cache.clear()
    assert lines["revenue"]["rows"] == [[1]]
    assert lines["late"]["error"]["code"] == "invalid_queries" and lines["late"]["error"]["status"] == 422
    assert "remote tables are not allowed in this artifact" in lines["late"]["error"]["message"]
    assert [call["sql"] for call in runner.calls] == ["SELECT 1 AS n FROM orders"]


def test_w7_a_direct_open_runs_four_at_a_time_and_streams_in_completion_order(svc, repos, live, runner, monkeypatch):
    import threading

    from tests._wait import wait_until

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(16)]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    guard = threading.Lock()
    others_done = threading.Event()
    state = {"running": 0, "peak": 0, "done": 0}
    plain_run = runner.run

    def run(sql, **kwargs):
        with guard:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
        try:
            if sql.startswith("SELECT 0 "):
                assert others_done.wait(30)
                wait_until(lambda: len(emitted) == 15, timeout=30)
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with guard:
                state["running"] -= 1
                if not sql.startswith("SELECT 0 "):
                    state["done"] += 1
                    if state["done"] == 15:
                        others_done.set()

    emitted: list = []
    monkeypatch.setattr(runner, "run", run)
    core = _core(live)
    core._compute_run_all(
        _reader(pub),
        core._compute_items(pub, VIEWER, live.manifest(pub).names),
        generation=1,
        emit=emitted.append,
        cancelled=threading.Event(),
        room=threading.Semaphore(100),
    )
    lines = [json.loads(line.wire) for line in emitted]
    assert state["peak"] <= 4
    assert [line["name"] for line in lines][-1] == "q0"
    assert sorted(line["name"] for line in lines) == sorted(f"q{i}" for i in range(16))
    assert all(line["rows"] == [[int(line["name"][1:])]] for line in lines)


def test_w7_a_direct_open_runs_at_most_four_queries_of_a_reader_at_once(svc, repos, live, runner, monkeypatch):
    import threading

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(16)]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    barrier = threading.Barrier(4, timeout=30)
    guard = threading.Lock()
    state = {"running": 0, "peak": 0}
    plain_run = runner.run

    def run(sql, **kwargs):
        with guard:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
        barrier.wait()
        try:
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with guard:
                state["running"] -= 1

    monkeypatch.setattr(runner, "run", run)
    lines = _direct(live, pub)
    assert state["peak"] == 4 and len(lines) == 16


def test_w7_a_direct_open_and_a_refresh_of_one_reader_share_its_four_query_slots(svc, repos, live, runner, monkeypatch):
    import threading

    from tests._wait import wait_until

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(6)]
    opened, refreshed = (_artifact(svc, repos, mode="viewer", queries=queries) for _ in range(2))
    changed = threading.Condition()
    state = {"running": 0, "peak": 0}
    proceed = threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        with changed:
            state["running"] += 1
            state["peak"] = max(state["peak"], state["running"])
            changed.notify_all()
        try:
            assert proceed.wait(30)
            plain_run(sql, **kwargs)
            return FakeResult(rows=[[int(sql.split()[1])]])
        finally:
            with changed:
                state["running"] -= 1

    monkeypatch.setattr(runner, "run", run)
    outs: dict = {}
    threads = [
        threading.Thread(target=lambda: outs.update(direct=_direct(live, opened)), daemon=True),
        threading.Thread(
            target=lambda: outs.update(refresh=live.refresh_viewer(refreshed, viewer=VIEWER)), daemon=True
        ),
    ]
    for thread in threads:
        thread.start()
    with changed:
        assert changed.wait_for(lambda: state["running"] >= 4, timeout=30)
    wait_until(lambda: state["running"] + _waiting_for_a_query_slot() >= 8, timeout=30)
    proceed.set()
    for thread in threads:
        thread.join(60)
    assert state["peak"] == 4
    assert len(outs["direct"]) == 6 and len(outs["refresh"]["results"]) == 6


def test_w8_a_cancelled_open_starts_no_queued_query_and_leaves_no_slot_held(svc, repos, live, runner, monkeypatch):
    import threading

    from src.artifacts import live_data

    queries = [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders"} for i in range(8)]
    pub = _artifact(svc, repos, mode="viewer", queries=queries)
    cancelled = threading.Event()
    running = threading.Semaphore(0)
    proceed = threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        running.release()
        assert proceed.wait(30)
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    outs: list = []
    opened = threading.Thread(target=lambda: outs.append(_direct(live, pub, cancelled=cancelled)), daemon=True)
    opened.start()
    for _ in range(4):
        assert running.acquire(timeout=30)
    cancelled.set()
    proceed.set()
    opened.join(60)
    assert len(runner.calls) == 4
    assert len(outs[0]) == 4
    assert live_data._VIEWER_QUERY_SLOTS.total_held() == 0


def test_w8_a_cancelled_open_stops_waiting_for_a_query_slot(svc, repos, live, runner, monkeypatch):
    import contextlib
    import threading
    import time

    from src.artifacts import live_data
    from tests._wait import wait_until

    pub = _artifact(svc, repos, mode="viewer")
    cancelled = threading.Event()
    release = threading.Event()
    holding = threading.Event()

    def hold_every_slot():
        with contextlib.ExitStack() as stack:
            for _ in range(live_data._viewer_query_concurrency()[0]):
                stack.enter_context(live_data._VIEWER_QUERY_SLOTS.hold("u2", live_data._viewer_query_concurrency, 1))
            holding.set()
            release.wait(30)

    holder = threading.Thread(target=hold_every_slot, daemon=True)
    holder.start()
    assert holding.wait(30)
    outs: list = []
    opened = threading.Thread(target=lambda: outs.append(_direct(live, pub, cancelled=cancelled)), daemon=True)
    opened.start()
    wait_until(lambda: _waiting_for_a_query_slot() >= 2, timeout=30)
    started = time.monotonic()
    cancelled.set()
    opened.join(30)
    release.set()
    holder.join(30)
    assert time.monotonic() - started < 10
    assert outs == [[]] and runner.calls == []


def test_w9_a_certified_query_with_inputs_is_left_to_the_refresh(svc, repos, live, runner, monkeypatch):
    from src.artifacts import certified_entries

    pub = _artifact(svc, repos, mode="viewer")
    monkeypatch.setattr(certified_entries, "reads_inputs", lambda query: query.name == "revenue")
    lines = {line["name"]: line for line in _direct(live, pub)}
    assert lines["revenue"]["error"]["code"] == "direct_unsupported"
    assert lines["regions"]["rows"] == [[1]]
    assert [call["sql"] for call in runner.calls] == ["SELECT 2 AS n FROM orders"]


def test_w10_a_direct_open_keeps_nothing_on_the_server(svc, repos, live, runner, store, cache):
    pub = _artifact(svc, repos, mode="viewer")
    objects = set(store.objects)
    kept = dict(cache.values)
    assert len(_direct(live, pub)) == 2
    assert cache.values == kept
    assert set(store.objects) == objects
    assert repos["data"].list(pub["id"]) == []
    assert live._viewer_cached(pub, VIEWER) is None


def test_w6_a_direct_open_names_only_published_queries_once(svc, repos, live):
    pub = _artifact(svc, repos, mode="viewer")
    for names, code in ((["nope"], "no_such_query"), (["revenue", "revenue"], "invalid_body"), ([], "invalid_body")):
        with pytest.raises(ArtifactError) as exc:
            _core(live)._compute_items(pub, VIEWER, names)
        assert (exc.value.status, exc.value.code) == (400, code)


def test_a_readers_direct_opens_draw_only_their_own_daily_budget(svc, repos, live, monkeypatch, limits):
    monkeypatch.setitem(limits, "max_refreshes_per_day", 2)
    pub = _artifact(svc, repos, mode="viewer")
    other = {"id": "u1", "email": "a@example.com", "groups": []}
    _core(live)._compute_charge(pub, VIEWER)
    _core(live)._compute_charge(pub, VIEWER)
    with pytest.raises(ArtifactError) as exc:
        _core(live)._compute_charge(pub, VIEWER)
    assert (exc.value.status, exc.value.code) == (429, "direct_open_quota_exhausted")
    _core(live)._compute_charge(pub, other)
    assert live._reserve_daily(pub["id"], 2) == 2


def test_an_unexpected_query_failure_holds_one_buffer_permit_for_its_one_line(svc, repos, live, monkeypatch):
    import threading

    pub = _artifact(svc, repos, mode="viewer")
    core = _core(live)
    plain_entry = core._compute_entry

    def entry(query, **kwargs):
        if query.name == "revenue":
            raise RuntimeError("boom")
        return plain_entry(query, **kwargs)

    monkeypatch.setattr(core, "_compute_entry", entry)
    room = threading.BoundedSemaphore(2)
    lines: list[dict] = []

    def deliver(line) -> None:
        lines.append(json.loads(line.wire))
        room.release()

    core._compute_run_all(
        _reader(pub),
        core._compute_items(pub, VIEWER, ["revenue", "regions"]),
        generation=1,
        emit=deliver,
        cancelled=threading.Event(),
        room=room,
    )
    by_name = {line["name"]: line for line in lines}
    assert by_name["revenue"]["error"]["code"] == "query_failed" and by_name["regions"]["rows"] == [[1]]


def test_a_delivered_line_is_not_kept_while_slower_queries_run(svc, repos, live, runner, monkeypatch):
    import gc
    import threading
    import weakref

    from tests._wait import wait_until

    class Line:
        def __init__(self, name: str) -> None:
            self.name = name

    pub = _artifact(svc, repos, mode="viewer")
    slow_may_finish = threading.Event()
    plain_run = runner.run

    def run(sql, **kwargs):
        if sql.startswith("SELECT 2"):
            assert slow_may_finish.wait(30)
        return plain_run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", run)
    core = _core(live)
    monkeypatch.setattr(core, "_compute_line", lambda name, generation, entry, item=None: Line(name))
    delivered: list = []
    opened = threading.Thread(
        target=lambda: core._compute_run_all(
            _reader(pub),
            core._compute_items(pub, VIEWER, ["revenue", "regions"]),
            generation=1,
            emit=lambda line: delivered.append(weakref.ref(line)),
            cancelled=threading.Event(),
            room=threading.Semaphore(10),
        ),
        daemon=True,
    )
    opened.start()
    wait_until(lambda: len(delivered) == 1, timeout=30)
    try:
        wait_until(lambda: gc.collect() is not None and delivered[0]() is None, timeout=5)
    finally:
        slow_may_finish.set()
        opened.join(30)


def test_a_large_direct_result_is_encoded_in_bounded_chunks_and_still_size_checked(live, monkeypatch):
    from src.artifacts import compute

    rows = [[index, f"row {index}"] for index in range(5000)]
    entry = {"columns": ["n", "label"], "rows": rows, "row_count": len(rows), "truncated": False}
    encoded_lists: list[int] = []
    plain = compute._compact_json

    def counted(value):
        if isinstance(value, list):
            encoded_lists.append(len(value))
        return plain(value)

    monkeypatch.setattr(compute, "_compact_json", counted)
    line = json.loads(_core(live)._compute_line("big", 1, entry))
    assert line["rows"] == rows and line["name"] == "big" and line["row_count"] == 5000
    assert encoded_lists and max(encoded_lists) < len(rows)
    monkeypatch.setitem(live.limits, "max_result_bytes", 4096)
    refused = json.loads(_core(live)._compute_line("big", 1, entry))
    assert refused["error"]["code"] == "result_too_large" and "rows" not in refused


def test_the_direct_size_limit_counts_exactly_the_encoded_result(live, monkeypatch):
    entry = {"columns": ["v"], "rows": [[1]], "row_count": 1, "truncated": False}
    exact = len(json.dumps({"name": "a", "generation": 1, **entry}, separators=(",", ":")).encode("utf-8"))
    monkeypatch.setitem(live.limits, "max_result_bytes", exact)
    assert json.loads(_core(live)._compute_line("a", 1, entry))["rows"] == [[1]]
    monkeypatch.setitem(live.limits, "max_result_bytes", exact - 1)
    assert json.loads(_core(live)._compute_line("a", 1, entry))["error"]["code"] == "result_too_large"
