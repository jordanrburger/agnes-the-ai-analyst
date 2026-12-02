# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError
from src.semantic import certified_query as binder
from src.semantic import certified_query_inputs as query_inputs
from tests.artifacts.test_live_data import _artifact
from tests.metric_governance_helpers import enable_metric_governance
from tests.artifacts.test_verified_numbers import (  # noqa: F401
    VIEWER,
    Emails,
    FakeAccess,
    FakeAudience,
    FakeCache,
    FakeResult,
    FakeRunner,
    FakeUsers,
    access,
    audience,
    cache,
    catalog,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
    sync_states,
)

SLUG = "big_values"
SQL = "SELECT SUM(amount) AS total FROM subs WHERE amount > $n"
PARAMETERS = [{"name": "n", "type": "int", "min": 0}]
ENTRY = {"name": "big", "certified_query": SLUG, "params": {"n": 3}}


@pytest.fixture
def certified(pg_engine, repos, catalog, sync_states, monkeypatch):
    enable_metric_governance(monkeypatch)
    from src.repositories.certified_queries_pg import CertifiedQueriesPgRepository

    repo = CertifiedQueriesPgRepository(pg_engine)
    from src.repositories.artifact_certified_locks_pg import ArtifactCertifiedLocksPgRepository

    locks = ArtifactCertifiedLocksPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.certified_queries_repo", lambda: repo, raising=False)
    monkeypatch.setattr("src.repositories.artifact_certified_locks_repo", lambda: locks, raising=False)
    monkeypatch.setattr("src.repositories.users_repo", lambda: Emails(), raising=False)
    specs = binder.normalize_parameters(PARAMETERS)
    parsed = binder.parse_template(SQL)
    snapshot = binder.definition_snapshot(parsed.canonical_sql(), specs, None)
    query = repo.create(
        slug=SLUG,
        title="Big values",
        question="What is the total above a threshold?",
        sql=SQL,
        parameters=PARAMETERS,
        inputs=[],
        metric_id=None,
        definition=snapshot,
        definition_hash=binder.hash_snapshot(snapshot),
        canon_version=binder.CANON_VERSION,
        created_by="u1",
    )

    def certify(owner: str = "svc") -> dict:
        repo.set_owner(query["id"], owner)
        return repo.certify(
            query_id=query["id"],
            expected_definition_hash=query["definition_hash"],
            owner_user_id=owner,
            reference_params={"n": 1},
            expected_result={"columns": ["total"], "rows": [[1]]},
            tolerance={},
            certified_by="u1",
            admin_override=False,
        )

    def check(certification: dict, status: str = "ok", age: timedelta = timedelta()) -> None:
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO certified_query_checks (certification_id, last_check_at, status) "
                    "VALUES (:id, :at, :status) ON CONFLICT (certification_id) "
                    "DO UPDATE SET last_check_at = :at, status = :status"
                ),
                {"id": certification["id"], "at": datetime.now(UTC) - age, "status": status},
            )

    def change(sql: str, parameters: list[dict] = PARAMETERS, inputs: list[dict] | None = None) -> None:
        stored = query_inputs.stored(query_inputs.normalize_inputs(inputs))
        specs = binder.normalize_parameters(parameters)
        snapshot = binder.definition_snapshot(binder.parse_template(sql).canonical_sql(), specs, None, stored)
        fields = {"sql": sql, "parameters": parameters, "inputs": stored, "definition": snapshot}
        query.update(repo.update(query["id"], **fields, definition_hash=binder.hash_snapshot(snapshot)))

    def recertify(sql: str, parameters: list[dict] = PARAMETERS, inputs: list[dict] | None = None) -> dict:
        change(sql, parameters, inputs)
        return certify()

    return {
        "repo": repo,
        "query": query,
        "certify": certify,
        "check": check,
        "change": change,
        "recertify": recertify,
    }


def _verification(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    return live.snapshot(pub, "big")


def test_publish_refuses_a_query_with_no_current_certification(svc, repos, certified):
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    assert raised.value.code == "certified_query_not_certified"
    assert raised.value.status == 422


def test_publish_pins_the_certification_and_usage_follows_the_head(svc, repos, certified, store, pg_engine):
    certification = certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    version = repos["pub"].get_version(pub["id"], 1)
    stored = json.loads(store.objects[version["queries_key"]])["queries"][0]
    assert stored["certified_query"] == SLUG
    assert stored["params"] == {"n": 3}
    assert stored["pin"]["certification_id"] == certification["id"]
    assert stored["pin"]["definition_hash"] == certification["definition_hash"]
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT query_name, certified_query_id, certification_id FROM artifact_certified_query_usage")
        ).all()
    assert rows == [("big", certified["query"]["id"], certification["id"])]
    repos["pub"].update_settings(pub["id"], status="trashed")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_certified_query_usage")).scalar() == 0


def test_a_healthy_check_under_the_reference_identity_verifies(svc, repos, certified, live):
    certified["check"](certified["certify"]())
    snapshot = _verification(svc, repos, live)
    verification = snapshot["verification"]
    assert (verification["status"], verification["reason"]) == ("verified", None)
    assert verification["kind"] == "certified_query"
    assert verification["certified_query_slug"] == SLUG
    assert verification["certified_query_title"] == "Big values"
    assert verification["check_health"] == "healthy"
    assert verification["last_check_at"]


def test_a_different_data_identity_no_longer_fails_verification(svc, repos, certified, live):
    certified["check"](certified["certify"](owner="u2"))
    verification = _verification(svc, repos, live)["verification"]
    assert (verification["status"], verification["reason"]) == ("verified", None)


def test_a_missing_check_is_unverified_and_a_failing_or_overdue_one_lapses(svc, repos, certified, live):
    certification = certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")

    def verdict():
        verification = live.snapshot(pub, "big")["verification"]
        return verification["status"], verification["reason"]

    assert verdict() == ("unverified", "check_missing")
    certified["check"](certification, status="mismatch")
    assert verdict() == ("lapsed", "check_mismatch")
    certified["check"](certification, status="ok", age=timedelta(hours=30))
    assert verdict() == ("lapsed", "check_overdue")


def test_switch_off_refuses_publishing_and_serves_existing_entries_unverified(svc, repos, certified, live, monkeypatch):
    certified["check"](certified["certify"]())
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    verification = live.snapshot(pub, "big")["verification"]
    assert (verification["status"], verification["reason"]) == ("unverified", "feature_disabled")
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[dict(ENTRY, name="other")])
    assert raised.value.code == "feature_disabled"


def test_a_moved_check_time_shows_the_catch_up_sweep_as_due_now(svc, repos, certified, tmp_path, monkeypatch):
    import yaml

    from app.instance_config import reset_cache
    from src.semantic.certified_query_checks import next_scheduled_sweep

    certified["certify"]()
    _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.safe_dump({"certified_queries": {"check_time": "04:15"}}))
    (state / "scheduler_last_run.json").write_text(
        json.dumps({"certified-queries-check": "2026-10-12T02:30:00+00:00"})
    )
    reset_cache()

    now = datetime(2026, 10, 12, 10, 0, tzinfo=UTC)
    assert next_scheduled_sweep(certified["query"]["id"], now) == now


def test_auto_refresh_covers_a_certified_entry_only_with_the_switch_on_and_a_healthy_certification(
    svc, repos, certified, live, sync_states, monkeypatch
):
    certification = certified["certify"]()
    certified["check"](certification)
    sql_entry = {"name": "raw_orders", "sql": "SELECT 1 AS n FROM orders", "description": None}
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY), sql_entry])

    assert live.auto_refresh_candidates(pub) == []

    certified["repo"].set_refresh_on_open(certified["query"]["id"], True)
    assert live.auto_refresh_candidates(pub) == ["big"]
    due = {q["name"]: q["auto_refresh_due"] for q in live.manifest_for(pub, viewer={"id": "u1"})["queries"]}
    assert due == {"big": True, "raw_orders": False}

    out = live.refresh_shared(pub, actor_user_id="u1", only=["big", "raw_orders"], auto=True)
    assert out["refreshed"] is True
    assert repos["data"].get(pub["id"], "big")["refreshed_at"] is not None
    assert repos["data"].get(pub["id"], "raw_orders") is None
    assert live.auto_refresh_candidates(pub) == []

    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.auto_refresh_candidates(pub) == []
    sync_states.states["subs_tbl"]["last_sync"] = datetime.now(UTC)
    assert live.auto_refresh_candidates(pub) == ["big"]

    certified["check"](certification, age=timedelta(hours=30))
    assert live.auto_refresh_candidates(pub) == []

    certified["check"](certification)
    assert live.auto_refresh_candidates(pub) == ["big"]
    certified["repo"].revoke_active(certified["query"]["id"], "u1", "wrong")
    assert live.auto_refresh_candidates(pub) == []


def test_a_certified_entry_over_two_tables_is_due_when_only_the_second_resyncs(catalog, sync_states, tmp_path):
    import os
    import time

    from src.artifacts import certified_entries

    parquet = tmp_path / "extracts" / "local" / "data" / "orders.parquet"
    parquet.write_bytes(b"PAR1")
    os.utime(parquet, (time.time() - 3600, time.time() - 3600))
    catalog.rows.append({"id": "orders_tbl", "name": "orders", "query_mode": "local"})
    first = datetime.now(UTC) - timedelta(minutes=5)
    sync_states.states["subs_tbl"]["last_sync"] = first
    sync_states.states["orders_tbl"] = {"hash": "h2", "last_sync": first, "key_kind": "id"}
    tables = ["subs_tbl", "orders_tbl"]
    stored = {
        "evidence": {
            "kind": "certified_query",
            "dependencies": [
                {"table_id": "subs_tbl", "as_of": first.isoformat()},
                {"table_id": "orders_tbl", "as_of": first.isoformat()},
            ],
        }
    }
    now = datetime.now(UTC)

    assert certified_entries._source_is_newer_than_result(tables, now, stored, catalog.rows) is False
    sync_states.states["orders_tbl"]["last_sync"] = first + timedelta(minutes=2)
    assert certified_entries._source_is_newer_than_result(tables, now, stored, catalog.rows) is True
    catalog.rows[1]["query_mode"] = "remote"
    assert certified_entries._source_is_newer_than_result(tables, now, stored, catalog.rows) is False


NEW_SQL = "SELECT SUM(amount) AS total, COUNT(*) AS orders FROM orders WHERE amount > $n"
BOUND_NEW_SQL = NEW_SQL.replace("$n", "3")


@pytest.fixture
def two_tables(live, catalog):
    catalog.rows.append({"id": "orders_tbl", "name": "orders", "query_mode": "local"})
    live._dependency_resolver = lambda sql: ["orders_tbl"] if "FROM orders" in sql else ["subs_tbl"]


def test_a_shared_entry_follows_a_new_certification_and_never_shows_the_old_rows_as_new(
    svc, repos, certified, live, runner, access, two_tables, monkeypatch
):
    first = certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "big")["rows"] == [[1]]

    certified["change"](NEW_SQL)
    changed = live.snapshot(pub, "big")
    assert (changed["rows"], changed["verification"]["reason"]) == ([], "definition_changed")
    assert live.auto_refresh_candidates(pub) == []

    second = certified["certify"]()
    stale = live.snapshot(pub, "big")
    assert (stale["rows"], stale["row_count"]) == ([], None)
    assert (stale["verification"]["status"], stale["verification"]["reason"]) == (
        "lapsed",
        "certification_superseded",
    )
    assert live.manifest_for(pub)["queries"][0]["row_count"] is None
    assert live.auto_refresh_candidates(pub) == []
    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.auto_refresh_candidates(pub) == ["big"]

    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total", "orders"], rows=[[7, 2]])
    live.refresh_shared(pub, actor_user_id="u1", only=["big"], auto=True)
    fresh = live.snapshot(pub, "big")
    assert (fresh["columns"], fresh["rows"]) == (["total", "orders"], [[7, 2]])
    evidence = repos["data"].get(pub["id"], "big")["evidence"]
    assert evidence["certification_id"] == second["id"] != first["id"]
    assert evidence["definition_hash"] == second["definition_hash"] != first["definition_hash"]
    assert [d["table_id"] for d in evidence["dependencies"]] == ["orders_tbl"]
    access.denied.add(("svc", "orders_tbl"))
    assert live.tables_unreadable_by("svc", live.manifest(pub)) == ["orders_tbl"]


def test_a_failed_run_after_a_new_certification_carries_no_old_rows_and_stays_due(
    svc, repos, certified, live, runner, two_tables, monkeypatch
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    certified["recertify"](NEW_SQL)
    runner.results[BOUND_NEW_SQL] = RuntimeError("warehouse down")
    live.refresh_shared(pub, actor_user_id="u1", only=["big"])
    row = repos["data"].get(pub["id"], "big")
    assert (row["object_key"], row["row_count"]) == ("", 0)
    assert live.snapshot(pub, "big")["rows"] == []
    assert live.auto_refresh_candidates(pub) == []
    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.auto_refresh_candidates(pub) == ["big"]


@pytest.mark.parametrize("mode", ["shared", "viewer"])
def test_rows_computed_while_the_query_is_certified_again_are_not_kept(
    svc, repos, certified, live, runner, two_tables, mode, monkeypatch
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode=mode, queries=[dict(ENTRY)])
    run = runner.run

    def recertified_meanwhile(sql, **kwargs):
        monkeypatch.setattr(runner, "run", run)
        certified["recertify"](NEW_SQL)
        return run(sql, **kwargs)

    monkeypatch.setattr(runner, "run", recertified_meanwhile)
    if mode == "shared":
        live.refresh_shared(pub, actor_user_id="u1")
        snapshot = live.snapshot(pub, "big")
        assert (snapshot["rows"], snapshot["verification"]["reason"]) == ([], "certification_superseded")
        assert repos["data"].get(pub["id"], "big")["object_key"] == ""
    else:
        result = live.refresh_viewer(pub, viewer=VIEWER)["results"]["big"]
        assert result["rows"] == [] and "certified again" in result["error"]
        assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_a_viewer_entry_follows_and_no_route_serves_the_old_rows(svc, repos, certified, live, runner, two_tables):
    from src.artifacts.live_data import _ViewerQueryBusy

    certified["certify"]()
    raw = {"name": "raw_orders", "sql": "SELECT 1 AS n FROM orders"}
    pub = _artifact(svc, repos, mode="viewer", queries=[raw, dict(ENTRY)])
    live._viewer_gate = lambda _artifact, _version: None
    live.refresh_viewer(pub, viewer=VIEWER)
    old = live.snapshot(pub, "big", viewer=VIEWER)
    assert old["rows"] == [[1]]
    assert live.get_viewer_result(pub, old["result_id"], VIEWER)["state"] == "ready"
    manifest = live.manifest(pub)
    cached = live._viewer_cached(pub, VIEWER)["results"]

    certified["recertify"](NEW_SQL)
    assert live.snapshot(pub, "big", viewer=VIEWER) is None
    assert live.get_viewer_result(pub, old["result_id"], VIEWER)["state"] == "withheld"
    assert live._served_results(pub, manifest, VIEWER, cached)["big"]["rows"] == []
    busy = live._viewer_busy_entry(
        manifest.get("big"),
        _ViewerQueryBusy(1, 1),
        pid=pub["id"],
        previous=cached,
        prior_cache={},
        attempt=datetime.now(UTC).isoformat(),
    )
    assert busy["rows"] == [] and busy.get("result_id") is None

    live.limits.update(max_result_bytes=6000, max_viewer_cache_bytes_per_reader=6000)
    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total"], rows=[["x" * 5400]])
    full = live.refresh_viewer(pub, viewer=VIEWER)["results"]["big"]
    assert full["rows"] == [] and "over the 6000 byte limit" in full["error"]

    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total", "orders"], rows=[[7, 2]])
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "big", viewer=VIEWER)["rows"] == [[7, 2]]


def test_stored_parameters_that_no_longer_fit_run_nothing_and_name_the_parameter(
    svc, repos, certified, live, runner, two_tables
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    certified["recertify"](NEW_SQL.replace("$n", "$threshold"), [{"name": "threshold", "type": "int"}])
    live.refresh_shared(pub, actor_user_id="u1")
    snapshot = live.snapshot(pub, "big")
    assert runner.calls == [] and snapshot["rows"] == []
    assert snapshot["verification"]["reason"] == "parameters_incompatible"
    assert "unexpected parameter: n" in snapshot["last_error"]


def test_a_followed_definition_that_reads_a_remote_table_is_refused_at_the_run(
    svc, repos, certified, live, runner, catalog, two_tables
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    catalog.rows[-1]["query_mode"] = "remote"
    certified["recertify"](NEW_SQL)
    live.refresh_shared(pub, actor_user_id="u1")
    assert runner.calls == []
    assert "remote" in live.snapshot(pub, "big")["last_error"]


def test_a_stored_entry_keeps_its_hash_and_still_parses():
    import hashlib

    from src.artifacts.queries import parse_manifest

    pin = {
        "certified_query_id": "q1",
        "certification_id": "c1",
        "definition_hash": "h1",
        "reference_owner_user_id": "svc",
        "tables": ["subs_tbl"],
    }
    entry = {"name": "big", "sql": None, "description": None, "certified_query": SLUG, "params": {"n": 3}, "pin": pin}
    stored = json.dumps({"schema": 1, "queries": [entry]}, sort_keys=True, separators=(",", ":")).encode()
    assert parse_manifest(json.loads(stored)).hash == hashlib.sha256(stored).hexdigest()


def test_a_failed_viewer_run_is_due_again_on_open_after_the_interval(svc, repos, certified, live, runner, monkeypatch):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])
    runner.default = RuntimeError("warehouse down")
    live.refresh_viewer(pub, viewer=VIEWER)
    failed = live.snapshot(pub, "big", viewer=VIEWER)
    assert failed["rows"] == [] and failed["last_error"]
    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_a_throttled_shared_refresh_answers_with_the_certification_of_now(
    svc, repos, certified, live, two_tables, monkeypatch
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    real = live.next_allowed_at

    def recertified_after(artifact, viewer=None):
        pending = real(artifact, viewer)
        certified["recertify"](NEW_SQL)
        return pending

    monkeypatch.setattr(live, "next_allowed_at", recertified_after)
    out = live.refresh_shared(pub, actor_user_id="u1")
    assert out["refreshed"] is False and out["results"]["big"]["row_count"] is None


def test_a_failed_refresh_that_kept_current_rows_is_due_again_on_open(svc, repos, certified, live, runner, monkeypatch):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    runner.default = RuntimeError("warehouse down")
    live.refresh_shared(pub, actor_user_id="u1", only=["big"])
    assert live.snapshot(pub, "big")["rows"] == [[1]]
    assert live.auto_refresh_candidates(pub) == []
    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.auto_refresh_candidates(pub) == ["big"]
    runner.default = FakeResult(columns=["total"], rows=[[2]])
    live.refresh_shared(pub, actor_user_id="u1", only=["big"], auto=True)
    assert live.auto_refresh_candidates(pub) == []


@pytest.mark.parametrize("mode", ["shared", "viewer"])
def test_a_newer_certification_is_not_followed_while_governance_is_off(
    svc, repos, certified, live, runner, two_tables, monkeypatch, mode
):
    from src.artifacts import certified_entries

    certified["certify"]()
    pub = _artifact(svc, repos, mode=mode, queries=[dict(ENTRY)])

    def refresh() -> None:
        if mode == "shared":
            live.refresh_shared(pub, actor_user_id="u1", only=["big"])
        else:
            live.refresh_viewer(pub, viewer=VIEWER)

    def shown() -> dict:
        return live.snapshot(pub, "big", viewer=VIEWER if mode == "viewer" else None)

    monkeypatch.setattr(live, "next_allowed_at", lambda artifact, viewer=None: None)
    refresh()
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    certified["certify"]()
    ran = len(runner.calls)
    refresh()
    kept = shown()
    assert len(runner.calls) == ran
    assert (kept["rows"], kept["verification"]["reason"]) == ([[1]], "feature_disabled")
    assert kept["last_error"] == certified_entries.NOT_FOLLOWED_TEXT

    certified["recertify"](NEW_SQL)
    refresh()
    assert len(runner.calls) == ran
    assert shown()["rows"] == []

    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: True)
    runner.results[BOUND_NEW_SQL] = FakeResult(columns=["total"], rows=[[7]])
    refresh()
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    assert shown()["rows"] == [[7]]


def test_an_inherited_publish_checks_the_newest_certification(svc, repos, certified, monkeypatch):
    from src.semantic import certified_query_checks

    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    newest = certified["recertify"](NEW_SQL)
    queued: list[str] = []
    monkeypatch.setattr(certified_query_checks, "enqueue_check", queued.append)
    svc.submit_version(
        actor={"id": "u1"},
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    assert queued == [newest["id"]]


@pytest.mark.parametrize("mode", ["shared", "viewer"])
@pytest.mark.parametrize("when", ["during_the_run", "before_the_commit"])
def test_rows_of_a_newer_certification_are_not_committed_once_governance_is_off(
    svc, repos, certified, live, runner, two_tables, monkeypatch, mode, when
):
    governance = {"on": True}
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: governance["on"])
    certified["certify"]()
    pub = _artifact(svc, repos, mode=mode, queries=[dict(ENTRY)])
    monkeypatch.setattr(live, "next_allowed_at", lambda artifact, viewer=None: None)

    def refresh() -> None:
        if mode == "shared":
            live.refresh_shared(pub, actor_user_id="u1", only=["big"])
        else:
            live.refresh_viewer(pub, viewer=VIEWER)

    refresh()
    certified["certify"]()
    runner.default = FakeResult(columns=["total"], rows=[[2]])
    if when == "during_the_run":
        run = runner.run
        monkeypatch.setattr(runner, "run", lambda *a, **k: governance.update(on=False) or run(*a, **k))
    else:
        name = "_recheck_certified" if mode == "shared" else "_recheck_viewer"
        recheck = getattr(live, name)

        def second_connection(*_args):
            raise AssertionError("a lookup inside the commit used a second connection")

        def rechecked(*args):
            governance["on"] = False
            with monkeypatch.context() as inside:
                for lookup in ("get", "get_certification", "newest_active_certifications"):
                    inside.setattr(certified["repo"], lookup, second_connection)
                return recheck(*args)

        monkeypatch.setattr(live, name, rechecked)
    refresh()
    shown = live.snapshot(pub, "big", viewer=VIEWER if mode == "viewer" else None)
    assert governance["on"] is False and shown["rows"] == [[1]]


def test_rows_of_an_active_followed_certification_stay_while_governance_is_off(
    svc, repos, certified, live, two_tables, monkeypatch, pg_engine
):
    certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    followed = certified["recertify"](NEW_SQL)
    live.refresh_shared(pub, actor_user_id="u1")
    certified["certify"]()
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    assert live.snapshot(pub, "big")["rows"] == [[1]]
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE certified_query_certifications SET revoked_at = now() WHERE id = :id"),
            {"id": followed["id"]},
        )
    assert live.snapshot(pub, "big")["rows"] == []


DATED_SQL = "SELECT SUM(amount) AS total FROM subs WHERE day >= $date_from AND day < $date_to AND day <= $as_of"
DATED_PARAMETERS = [
    {"name": "date_from", "type": "date"},
    {"name": "date_to", "type": "date"},
    {"name": "as_of", "type": "date"},
]


def _on(monkeypatch, day: str) -> None:
    from datetime import date

    monkeypatch.setattr("src.artifacts.reader_params.today", lambda: date.fromisoformat(day))


def _dated_sql(date_from: str, date_to: str, as_of: str) -> str:
    return (
        DATED_SQL.replace("$date_from", f"DATE '{date_from}'")
        .replace("$date_to", f"DATE '{date_to}'")
        .replace("$as_of", f"DATE '{as_of}'")
    )


def test_relative_date_forms_resolve_against_the_given_utc_day():
    from datetime import date

    from src.artifacts.reader_params import resolve_relative

    day = date(2026, 11, 24)
    forms = [
        "today",
        {"months_ago": 12},
        {"months_ago": 0},
        {"months_ago": -1},
        {"year_start": 0},
        {"year_start": 1},
        {"year_start": -1},
        {"year_start": -2},
        {"month_end_ago": 1},
        {"month_end_ago": 0},
        {"month_end_ago": 9},
    ]
    assert [resolve_relative(form, "d", day) for form in forms] == [
        "2026-11-24",
        "2025-11-01",
        "2026-11-01",
        "2026-12-01",
        "2026-01-01",
        "2025-01-01",
        "2027-01-01",
        "2028-01-01",
        "2026-10-31",
        "2026-11-30",
        "2026-02-28",
    ]


def test_a_sql_entry_resolves_months_ago_with_the_shared_resolver(monkeypatch):
    from types import SimpleNamespace

    from src.artifacts import reader_params

    _on(monkeypatch, "2026-11-24")
    query = SimpleNamespace(
        sql="SELECT 1 FROM t WHERE d >= $from AND d < $to",
        parameters=[
            {"name": "from", "type": "date", "min": {"months_ago": 24}, "default": {"months_ago": 12}},
            {"name": "to", "type": "date", "min": {"months_ago": 24}, "default": {"months_ago": 0}},
        ],
    )
    bound = reader_params.bind_entry(query)
    assert "DATE '2025-11-01'" in bound.sql and "DATE '2026-11-01'" in bound.sql
    picked = reader_params.bind_entry(query, reader_params.decode({"from": {"year_start": 0}}))
    assert "DATE '2026-01-01'" in picked.sql


def test_a_certified_entry_stores_relative_dates_as_written_and_moves_with_the_utc_day(
    svc, repos, certified, live, runner, store, monkeypatch
):
    certified["recertify"](DATED_SQL, DATED_PARAMETERS)
    _on(monkeypatch, "2026-11-24")
    written = {"date_from": {"months_ago": 12}, "date_to": {"months_ago": 0}, "as_of": "today"}
    entry = {"name": "big", "certified_query": SLUG, "params": written}
    pub = _artifact(svc, repos, mode="shared", queries=[entry])
    version = repos["pub"].get_version(pub["id"], 1)
    assert json.loads(store.objects[version["queries_key"]])["queries"][0]["params"] == written

    first = _dated_sql("2025-11-01", "2026-11-01", "2026-11-24")
    runner.results[first] = FakeResult(columns=["total"], rows=[[1]])
    live.refresh_shared(pub, actor_user_id="u1")
    assert runner.calls[-1]["sql"] == first
    assert live.snapshot(pub, "big")["rows"] == [[1]]
    evidence = repos["data"].get(pub["id"], "big")["evidence"]
    assert evidence["params_stored"] == written
    assert evidence["params_echo"] == {"date_from": "2025-11-01", "date_to": "2026-11-01", "as_of": "2026-11-24"}

    query = live.manifest(pub).get("big")
    found = {"result_id": repos["data"].get(pub["id"], "big")["result_id"]}
    proof = live.certified_binding(pub, "big", found, VIEWER)
    assert live.certified_denial(pub, query, VIEWER, proof) is None

    _on(monkeypatch, "2026-12-02")
    assert live.certified_denial(pub, query, VIEWER, proof) is not None
    moved = live.snapshot(pub, "big")
    assert moved["rows"] == [] and moved["verification"]["reason"] == "dates_moved"
    assert live.auto_refresh_candidates(pub) == ["big"]

    assert live.next_allowed_at(pub) is None
    second = _dated_sql("2025-12-01", "2026-12-01", "2026-12-02")
    runner.results[second] = FakeResult(columns=["total"], rows=[[2]])
    live.refresh_shared(pub, actor_user_id="u1")
    assert runner.calls[-1]["sql"] == second
    assert live.snapshot(pub, "big")["rows"] == [[2]]


@pytest.mark.parametrize(
    ("params", "named"),
    [
        ({"date_from": {"months_ago": 1201}, "date_to": "today", "as_of": "today"}, "date_from"),
        ({"date_from": "today", "date_to": {"weeks_ago": 1}, "as_of": "today"}, "date_to"),
        ({"date_from": "today", "date_to": "today", "as_of": {"year_start": True}}, "as_of"),
    ],
)
def test_a_malformed_relative_date_is_refused_at_publish_naming_the_parameter(
    svc, repos, certified, monkeypatch, params, named
):
    certified["recertify"](DATED_SQL, DATED_PARAMETERS)
    _on(monkeypatch, "2026-11-24")
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[{"name": "big", "certified_query": SLUG, "params": params}])
    assert raised.value.status == 422 and f"'{named}'" in raised.value.findings[0]["error"]


def test_a_relative_date_on_a_parameter_that_is_not_a_date_is_refused_at_publish(svc, repos, certified):
    certified["certify"]()
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[{**ENTRY, "params": {"n": {"days_ago": 1}}}])
    assert raised.value.status == 422 and "'n'" in raised.value.findings[0]["error"]


def test_certification_and_the_run_endpoint_keep_literal_dates_only():
    with pytest.raises(binder.CertifiedQueryError):
        binder.coerce_value("date", "today", "as_of")
    with pytest.raises(binder.CertifiedQueryError):
        binder.coerce_value("date", {"months_ago": 0}, "as_of")


def test_a_viewer_result_of_moved_dates_is_a_miss(svc, repos, certified, live, runner, monkeypatch):
    certified["recertify"](DATED_SQL, DATED_PARAMETERS)
    _on(monkeypatch, "2026-11-24")
    params = {"date_from": {"months_ago": 1}, "date_to": {"months_ago": 0}, "as_of": "today"}
    pub = _artifact(svc, repos, mode="viewer", queries=[{"name": "big", "certified_query": SLUG, "params": params}])
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "big", viewer=VIEWER) is not None
    _on(monkeypatch, "2026-11-25")
    assert live.snapshot(pub, "big", viewer=VIEWER) is None


def test_the_cli_sends_a_relative_date_param_as_an_object():
    from cli.commands.artifact import _filters_body

    raw = ["from=date:months_ago:12", "to=date:year_start:-1", "as_of=today", "label=months_ago:1"]
    assert _filters_body(None, None, None, raw)["params"] == {
        "from": {"months_ago": 12},
        "to": {"year_start": -1},
        "as_of": "today",
        "label": "months_ago:1",
    }


def test_a_capped_certified_entry_shows_the_same_timing_in_both_views_after_its_certification_is_revoked(
    svc, repos, certified, live, runner, limits
):
    certified["check"](certified["certify"]())
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    limits["max_rows_per_query"] = 1
    runner.default = FakeResult(truncated=True)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "big")["last_attempt_status"] == "failed"
    certified["repo"].revoke_active(certified["query"]["id"], "u1", "wrong")

    timing = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")
    snapshot = live.snapshot(pub, "big")
    entry = live.manifest_for(pub)["queries"][0]
    assert snapshot["rows"] == [] and snapshot["result_duration_ms"] is None
    assert [snapshot[k] for k in timing] == [entry[k] for k in timing]
