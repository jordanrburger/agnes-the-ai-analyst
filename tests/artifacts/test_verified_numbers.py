# ruff: noqa: F811
from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

import app.api.metric_approvals  # noqa: F401
import src.semantic.metric_approval  # noqa: F401
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import InvalidQueries
from tests.artifacts import reader_fixtures as _fx
from tests.artifacts.test_live_data import (  # noqa: F401
    VIEWER,
    FakeAccess,
    FakeAudience,
    FakeCache,
    FakeResult,
    FakeRunner,
    FakeUsers,
    _artifact,
    _patch_catalog_factory,
    access,
    audience,
    cache,
    limits,
    repos,
    runner,
    store,
    svc,
)
from tests.metric_governance_helpers import enable_metric_governance

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

METRIC_ID = "revenue/mrr"
ENTRY = {
    "name": "mrr_by_country",
    "metric": METRIC_ID,
    "dimensions": ["country"],
    "time_range": {"last_days": 30},
    "grain": "month",
}
TABLE_ROW = {"id": "subs_tbl", "name": "subs", "query_mode": "local"}


class Catalog:
    def __init__(self) -> None:
        self.rows = [dict(TABLE_ROW)]

    def list_all(self):
        return self.rows

    def get(self, table_id):
        return next((r for r in self.rows if r["id"] == table_id), None)


class SyncStates:
    def __init__(self) -> None:
        self.states = {
            "subs_tbl": {
                "hash": "h1",
                "last_sync": datetime.now(UTC) - timedelta(minutes=5),
                "key_kind": "id",
            }
        }

    def get_table_state(self, key):
        return self.states.get(key)


class Emails:
    def get_by_ids(self, ids):
        return {i: "approver@example.com" for i in ids}


class Owners:
    def get(self, metric_id):
        return None


@pytest.fixture(autouse=True)
def _metric_governance_on(e2e_env, monkeypatch):
    enable_metric_governance(monkeypatch)


@pytest.fixture
def catalog(repos, monkeypatch):
    rows = Catalog()
    _patch_catalog_factory(monkeypatch, lambda: rows)
    return rows


@pytest.fixture
def sync_states(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    parquet = tmp_path / "extracts" / "local" / "data" / "subs.parquet"
    parquet.parent.mkdir(parents=True)
    parquet.write_bytes(b"PAR1")
    hour_ago = time.time() - 3600
    os.utime(parquet, (hour_ago, hour_ago))
    states = SyncStates()
    monkeypatch.setattr("src.repositories.sync_state_repo", lambda: states, raising=False)
    return states


@pytest.fixture
def metrics(pg_engine, repos, catalog, sync_states, monkeypatch):
    from src.repositories.metric_approvals_pg import MetricApprovalsPgRepository
    from src.repositories.metric_execution_policies_pg import MetricExecutionPoliciesPgRepository
    from src.repositories.metrics_pg import MetricPgRepository
    from src.semantic.metric_contract import (
        definition_hash,
        definition_snapshot,
        normalize_contract,
        prefill_contract,
    )

    metric_repo = MetricPgRepository(pg_engine)
    approvals = MetricApprovalsPgRepository(pg_engine)
    policies = MetricExecutionPoliciesPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.metric_execution_policies_repo", lambda: policies, raising=False)
    metric = metric_repo.create(
        id=METRIC_ID,
        name="mrr",
        display_name="MRR",
        category="revenue",
        sql="SELECT SUM(amount) FROM subs",
        table_name="subs",
        expression="SUM(amount)",
        time_column="billed_on",
        filters=["status = 'active'"],
        dimensions=["country"],
        source="manual",
    )
    contract = normalize_contract({**prefill_contract(metric, "subs_tbl"), "grains": ["day", "month"]})
    monkeypatch.setattr("src.repositories.metric_repo", lambda: metric_repo, raising=False)
    monkeypatch.setattr("src.repositories.metric_approvals_repo", lambda: approvals, raising=False)
    monkeypatch.setattr("src.semantic.metric_approval.metric_approvals_repo", lambda: approvals)
    monkeypatch.setattr("src.semantic.metric_approval.metric_execution_policies_repo", lambda: policies)
    monkeypatch.setattr("src.semantic.metric_approval.metric_owners_repo", lambda: Owners())
    monkeypatch.setattr("src.semantic.metric_approval.users_repo", lambda: Emails())

    def approve(max_age_s: int = 3600, time_column_cast: str | None = None) -> dict:
        approved = (
            normalize_contract({**contract, "time_column_cast": time_column_cast}) if time_column_cast else contract
        )
        return approvals.create(
            metric_id=METRIC_ID,
            definition_hash=definition_hash(metric, approved),
            definition=definition_snapshot(metric, approved),
            contract=approved,
            owner_user_id=None,
            approved_by="u1",
            admin_override=False,
            max_age_s=max_age_s,
        )

    yield {"metric_repo": metric_repo, "approvals": approvals, "policies": policies, "approve": approve}
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM metric_execution_policies WHERE metric_id = :m"), {"m": METRIC_ID})
        conn.execute(sa.text("DELETE FROM metric_approvals WHERE metric_id = :m"), {"m": METRIC_ID})
        conn.execute(sa.text("DELETE FROM metric_definitions WHERE id = :m"), {"m": METRIC_ID})


@pytest.fixture
def live(repos, store, runner, cache, limits, audience, access, catalog):
    from src.artifacts.live_data import LiveDataService

    return LiveDataService(
        repo=repos["pub"],
        data_repo=repos["data"],
        store=store,
        runner=runner,
        cache=cache,
        limits=limits,
        users_repo=FakeUsers(),
        catalog_repo=catalog,
        audience_check=audience.covers,
        table_access=access.can_read,
        dependency_resolver=lambda sql: ["subs_tbl"],
    )


def _published(svc, repos):
    return _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])


def test_publish_refuses_a_metric_with_no_current_approval(svc, repos, metrics):
    with pytest.raises(ArtifactError) as raised:
        svc.create(
            actor={"id": "u1"},
            title="t",
            content={"html": "<p>a</p>"},
            visibility="instance",
            instance_audience="everyone",
            comments_open=False,
            reader_menu=True,
            password=None,
            design_system_ref=None,
            queries=[dict(ENTRY)],
        )
    assert raised.value.code == "metric_not_approved"
    assert raised.value.status == 422


def test_publish_pins_the_approval_and_records_metric_usage(svc, repos, metrics, store, pg_engine):
    approval = metrics["approve"]()
    pub = _published(svc, repos)
    version = repos["pub"].get_version(pub["id"], 1)
    stored = json.loads(store.objects[version["queries_key"]])["queries"][0]
    assert stored["pin"]["approval_id"] == approval["id"]
    assert stored["pin"]["definition_hash"] == approval["definition_hash"]
    assert "compiled_sql" not in stored
    assert version["queries_metrics"] == [
        {"query_name": "mrr_by_country", "metric_id": METRIC_ID, "approval_id": approval["id"]}
    ]
    with pg_engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT query_name, metric_id FROM artifact_metric_usage")).all()
    assert rows == [("mrr_by_country", METRIC_ID)]
    repos["pub"].update_settings(pub["id"], status="trashed")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_metric_usage")).scalar() == 0


def test_a_bundle_cannot_carry_its_own_pin(svc, repos, metrics):
    metrics["approve"]()
    forged = dict(ENTRY, pin={"approval_id": "x", "definition_hash": "y", "table": "subs_tbl"})
    with pytest.raises(InvalidQueries):
        _artifact(svc, repos, mode="shared", queries=[forged])


def test_refresh_verifies_and_the_projection_hides_sql_from_a_reader_without_table_access(
    svc, repos, metrics, live, access
):
    metrics["approve"]()
    pub = _published(svc, repos)
    live.refresh_shared(pub, actor_user_id="u1")

    snapshot = live.snapshot(pub, "mrr_by_country")
    verification = snapshot["verification"]
    assert verification["status"] == "verified"
    assert verification["metric_id"] == METRIC_ID
    assert verification["approved_by_email"] == "approver@example.com"
    assert verification["result_id"]
    assert verification["data_as_of"] and verification["expires_at"]
    assert "compiled_sql" not in json.dumps(snapshot)

    allowed = live.verification_detail(pub, "mrr_by_country", {"id": "u1"}, verification["result_id"])
    assert allowed["compiled_sql"].startswith("SELECT")
    assert [d["table_id"] for d in allowed["dependencies"]] == ["subs_tbl"]

    access.denied.add(("u2", "subs_tbl"))
    assert live.verification_detail(pub, "mrr_by_country", {"id": "u2"}, verification["result_id"]) is None


def test_a_viewer_run_of_a_metric_entry_records_the_same_evidence_as_shared_mode(svc, repos, metrics, live, runner):
    metrics["approve"]()
    live._viewer_gate = lambda artifact, version: None
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])
    result_id = live.refresh_viewer(pub, viewer=VIEWER)["results"]["mrr_by_country"]["result_id"]

    found = live.get_viewer_result(pub, result_id, VIEWER)
    assert found["state"] == "ready"
    assert found["evidence"]["kind"] == "metric"
    assert found["evidence"]["metric_id"] == METRIC_ID
    assert found["evidence"]["compiled_sql"].startswith("SELECT")
    assert found["evidence"]["execution_scope"] == {"scoped": False, "tables": []}


def _viewer_published(svc, repos, live):
    live._viewer_gate = lambda artifact, version: None
    return _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])


def test_a_viewer_metric_entry_is_verified_and_a_scoped_run_is_verified_narrowed(svc, repos, metrics, live, runner):
    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    live.refresh_viewer(pub, viewer=VIEWER)
    verification = live.snapshot(pub, "mrr_by_country", viewer=VIEWER)["verification"]
    assert (verification["status"], verification["reason"], verification["data_mode"]) == ("verified", None, "viewer")

    runner.default = FakeResult(row_scope={"policied_tables": ["subs_tbl"]})
    live.refresh_viewer(pub, viewer={**VIEWER, "id": "u9"})
    narrowed = live.snapshot(pub, "mrr_by_country", viewer={**VIEWER, "id": "u9"})["verification"]
    assert (narrowed["status"], narrowed["reason"]) == ("verified_narrowed", None)


def test_a_result_without_a_recorded_scope_is_not_silently_verified(svc, repos, metrics, live):
    from src.artifacts import verified_metrics

    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    live.refresh_viewer(pub, viewer=VIEWER)
    entry = live._viewer_cached(pub, VIEWER)["results"]["mrr_by_country"]
    entry["evidence"].pop("execution_scope")
    verification = verified_metrics.evaluate(
        live.manifest(pub).get("mrr_by_country"), mode="viewer", row=entry, has_object=True, now=datetime.now(UTC)
    )
    assert (verification["status"], verification["reason"]) == ("unverified", "scope_unknown")


def test_another_readers_result_id_is_refused_like_an_unknown_one(svc, repos, metrics, live):
    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    result_id = live.refresh_viewer(pub, viewer=VIEWER)["results"]["mrr_by_country"]["result_id"]
    other = {**VIEWER, "id": "u9"}
    with pytest.raises(ArtifactError) as foreign:
        live.get_viewer_result(pub, result_id, other)
    with pytest.raises(ArtifactError) as unknown:
        live.get_viewer_result(pub, "0" * 32, other)
    assert (foreign.value.code, foreign.value.status) == (unknown.value.code, unknown.value.status)
    assert live.get_viewer_result(pub, result_id, VIEWER)["state"] == "ready"


def _inspect_ctx(pub, user=VIEWER):
    from types import SimpleNamespace

    return SimpleNamespace(artifact=pub, user=user)


def test_the_inspection_page_withholds_a_revoked_result(svc, repos, metrics, live):
    from app.api import artifacts_reader

    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    result_id = live.refresh_viewer(pub, viewer=VIEWER)["results"]["mrr_by_country"]["result_id"]
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    item = artifacts_reader._viewer_result_item(live, None, _inspect_ctx(pub), None, result_id)
    assert item["rows"] == [] and item["verification"]["status"] == "lapsed"


def test_opening_the_inspection_page_schedules_no_code_review(svc, repos, metrics, live, monkeypatch):
    from app.api import artifacts_reader

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repos["pub"], raising=False)
    metrics["approve"]()
    pub = _artifact(svc, repos, mode="viewer", queries=[dict(ENTRY)])
    head = pub["head_version"]
    before = repos["pub"].get_version(pub["id"], head).get("code_review_state")
    items = artifacts_reader._viewer_numbers(live, None, _inspect_ctx(pub), None, None)
    assert items and all(item["rows"] == [] and item["error"] for item in items)
    assert repos["pub"].get_version(pub["id"], head).get("code_review_state") == before


def test_a_held_report_withholds_a_viewer_filtered_result_on_the_inspection_page(svc, repos, metrics, live):
    from app.api import artifacts_reader
    from src.artifacts.filtered_runs import FilteredRuns

    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    runs = FilteredRuns(live)
    live._viewer_gate = lambda artifact, version: {"message": "held for review"}
    item = artifacts_reader._viewer_result_item(live, runs, _inspect_ctx(pub), None, "0" * 32)
    assert item["rows"] == [] and item["error"] == "held for review"


def test_a_restricted_session_is_refused_like_an_unknown_result(svc, repos, metrics, live, monkeypatch):
    from app.api import artifacts_reader
    from src.artifacts.filtered_runs import FilteredRuns

    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    runs = FilteredRuns(live)
    unknown = artifacts_reader._viewer_result_item(live, runs, _inspect_ctx(pub), None, "0" * 32)

    def refuse(artifact, viewer, request):
        raise ArtifactError("principal_not_supported", 403, "restricted")

    monkeypatch.setattr(live, "require_person_session", refuse)
    refused = artifacts_reader._viewer_result_item(live, runs, _inspect_ctx(pub), None, "0" * 32)
    assert refused["error"] == unknown["error"] and refused["rows"] == []


def test_the_check_numbers_capability_follows_the_switch_and_the_mode(svc, repos, metrics, live, monkeypatch):
    from app.api.artifacts_reader import verifiable_numbers_capability

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repos["pub"], raising=False)
    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    assert verifiable_numbers_capability(pub, signed_in=True) is True
    assert verifiable_numbers_capability(pub, signed_in=False) is False
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    assert verifiable_numbers_capability(pub, signed_in=True) is False


def test_a_revoked_approval_lapses_the_number_and_withholds_its_rows(svc, repos, metrics, live):
    metrics["approve"]()
    pub = _published(svc, repos)
    live.refresh_shared(pub, actor_user_id="u1")
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")

    snapshot = live.snapshot(pub, "mrr_by_country")
    assert snapshot["verification"]["status"] == "lapsed"
    assert snapshot["verification"]["reason"] == "approval_revoked"
    assert snapshot["rows"] == []


def test_a_result_over_its_row_cap_stays_a_failed_unverified_number(svc, repos, metrics, live, runner, limits):
    metrics["approve"]()
    pub = _published(svc, repos)
    limits["max_rows_per_query"] = 1
    runner.default = FakeResult(truncated=True)
    live.refresh_shared(pub, actor_user_id="u1")

    snapshot = live.snapshot(pub, "mrr_by_country")
    verification = snapshot["verification"]
    assert (verification["status"], verification["reason"]) == ("unverified", "row_cap_exceeded")
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"


def test_invalid_time_values_make_a_cast_metric_unverified(svc, repos, metrics, live, runner):
    from src.semantic.metric_compiler import compile_invalid_time_check

    approval = metrics["approve"](time_column_cast="DATE")
    check = compile_invalid_time_check(approval["contract"], relation="subs")
    pub = _published(svc, repos)

    live.refresh_shared(pub, actor_user_id="u1")
    verification = live.snapshot(pub, "mrr_by_country")["verification"]
    assert (verification["status"], verification["reason"]) == ("unverified", "invalid_time_values")

    runner.results[check] = FakeResult(columns=["value"], rows=[[0]])
    live.refresh_shared(pub, actor_user_id="u1", only=["mrr_by_country"])
    assert live.snapshot(pub, "mrr_by_country")["verification"]["status"] == "verified"


def test_a_revoke_committed_during_the_run_prevents_a_verified_commit(svc, repos, metrics, live, runner):
    metrics["approve"]()
    pub = _published(svc, repos)
    original = runner.run

    def revoking_run(sql, **kwargs):
        outcome = original(sql, **kwargs)
        metrics["approvals"].revoke_active(METRIC_ID, "u1", "revoked mid-run")
        return outcome

    runner.run = revoking_run
    out = live.refresh_shared(pub, actor_user_id="u1")

    row = repos["data"].get(pub["id"], "mrr_by_country")
    assert row["evidence"]["lapsed"] == "approval_revoked"
    assert row["object_key"] == "" and row["result_id"] is None
    assert out["results"]["mrr_by_country"]["error"]


def test_a_remote_table_is_never_verified(svc, repos, metrics, live, catalog):
    metrics["approve"]()
    pub = _published(svc, repos)
    catalog.rows[0]["query_mode"] = "remote"
    repos["pub"].set_data_settings(pub["id"], remote_allowed=True)
    pub = repos["pub"].get(pub["id"])
    live.refresh_shared(pub, actor_user_id="u1")

    verification = live.snapshot(pub, "mrr_by_country")["verification"]
    assert (verification["status"], verification["reason"]) == ("unverified", "remote_table")


def test_a_failing_invalid_time_count_keeps_the_result_and_remote_tables_skip_it(
    svc, repos, metrics, live, runner, catalog
):
    from src.semantic.metric_compiler import compile_invalid_time_check

    approval = metrics["approve"](time_column_cast="DATE")
    pub = _published(svc, repos)
    runner.results[compile_invalid_time_check(approval["contract"], relation="subs")] = RuntimeError("scan cap")

    live.refresh_shared(pub, actor_user_id="u1")
    snapshot = live.snapshot(pub, "mrr_by_country")
    assert snapshot["verification"]["reason"] == "invalid_time_check_failed"
    assert snapshot["row_count"] == 1

    catalog.rows[0]["query_mode"] = "remote"
    repos["pub"].set_data_settings(pub["id"], remote_allowed=True)
    runner.calls.clear()
    live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1", only=["mrr_by_country"])
    assert not any("TRY_CAST" in call["sql"] and "COUNT(*)" in call["sql"] for call in runner.calls)


def test_auto_refresh_runs_only_due_metric_entries_the_owner_allows(svc, repos, metrics, live):
    metrics["approve"]()
    sql_entry = {"name": "raw_orders", "sql": "SELECT 1 AS n FROM orders", "description": None}
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY), sql_entry])

    assert live.auto_refresh_candidates(pub) == []
    metrics["policies"].set_refresh_on_open(METRIC_ID, True, "u1")
    assert live.auto_refresh_candidates(pub) == ["mrr_by_country"]
    due = {q["name"]: q["auto_refresh_due"] for q in live.manifest_for(pub, viewer={"id": "u1"})["queries"]}
    assert due == {"mrr_by_country": True, "raw_orders": False}

    out = live.refresh_shared(pub, actor_user_id="u1", only=["mrr_by_country", "raw_orders"], auto=True)

    assert out["refreshed"] is True
    assert repos["data"].get(pub["id"], "mrr_by_country")["refreshed_at"] is not None
    assert repos["data"].get(pub["id"], "raw_orders") is None
    assert live.auto_refresh_candidates(pub) == []

    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    assert live.auto_refresh_candidates(pub) == []


def test_a_policy_turned_off_before_the_worker_runs_skips_the_refresh(svc, repos, metrics, live):
    metrics["approve"]()
    pub = _published(svc, repos)
    metrics["policies"].set_refresh_on_open(METRIC_ID, True, "u1")
    admitted = live.auto_refresh_candidates(pub)
    assert admitted == ["mrr_by_country"]

    metrics["policies"].set_refresh_on_open(METRIC_ID, False, "u1")
    out = live.refresh_shared(pub, actor_user_id="u1", only=admitted, auto=True)

    assert out["refreshed"] is False
    assert repos["data"].get(pub["id"], "mrr_by_country") is None


def test_the_inspection_page_needs_a_session_and_ignores_a_data_token(reader_client, monkeypatch):
    from app.api import artifacts_reader
    from app.artifacts.reader_auth import mint_data_token
    from tests.artifacts import reader_fixtures as fx

    overrides = reader_client.app.dependency_overrides
    monkeypatch.setitem(overrides, artifacts_reader.live_data_dependency, lambda: None)
    navigation = {"sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
    assert reader_client.get("/p/sharE1/numbers", headers=navigation).status_code == 403
    for scripted in (
        {"sec-fetch-mode": "cors", "sec-fetch-dest": "empty"},
        {**navigation, "origin": "null"},
        {},
    ):
        refused = reader_client.get("/p/sharE1/numbers", headers=scripted)
        assert refused.status_code == 403
        assert "sign in" not in refused.text
    token = mint_data_token(
        fx.make_artifact(),
        user_id="owner-1",
        version_number=1,
        queries_hash="",
        binding={"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": "owner-1", "rsid": "rs-test"},
    )
    refused = reader_client.get("/p/sharE1/numbers", headers={**navigation, "authorization": f"Bearer {token}"})
    assert refused.status_code == 403


def test_the_inspection_page_wears_the_instance_brand_and_offers_certification_only_where_it_helps():
    from html.parser import HTMLParser
    from urllib.parse import parse_qs, urlparse

    from app.artifacts import pages

    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.hrefs = []

        def handle_starttag(self, tag, attrs):
            if (
                tag == "a"
                and dict(attrs).get("class") == "primary"
                and "requests/new" in (dict(attrs).get("href") or "")
            ):
                self.hrefs.append(dict(attrs)["href"])

    def links(page):
        parser = Links()
        parser.feed(page)
        return [(urlparse(h), parse_qs(urlparse(h).query)) for h in parser.hrefs]

    def item(name, status, reason, result_id=None):
        verification = {"status": status, "reason": reason, "kind": "sql", "result_id": result_id}
        return {"name": name, "columns": [], "rows": [], "total_rows": 0, "verification": verification}

    request = {"origin": "https://main.example.com", "artifact_id": "a1", "version": 3}
    page = pages.numbers_page(
        "sharE1",
        "Report",
        [
            item("author_sql", "unverified", "sql_entry"),
            item("old_data", "lapsed", "data_too_old", "res1"),
            item("broken_check", "lapsed", "check_mismatch", "res3"),
            item("good", "verified", None, "res2"),
        ],
        brand="<b>Acme</b>",
        request=request,
    )
    assert "<b>Acme</b>" not in page and "Agnes" not in page
    found = links(page)
    assert len(found) == 1
    url, query = found[0]
    assert url.netloc == "main.example.com" and url.path == "/metric-catalog/requests/new"
    assert query == {"artifact": ["a1"], "query": ["author_sql"], "version": ["3"]}

    lapsed = item("withdrawn", "lapsed", "approval_revoked")
    lapsed["error"] = "withdrawn"
    lapsed["result_id"] = "res9"
    ((_, query),) = links(pages.numbers_page("sharE1", "Report", [lapsed], request=request))
    assert query["result"] == ["res9"] and query["query"] == ["withdrawn"]


TIMING = ("result_duration_ms", "last_attempt_duration_ms", "last_attempt_status")


def test_one_manifest_read_and_its_snapshots_read_each_metric_row_once(svc, repos, metrics, live, monkeypatch):
    from src.request_memo import request_memo

    metrics["approve"]()
    entries = [{**ENTRY, "name": f"mrr_{n}"} for n in range(5)]
    pub = _artifact(svc, repos, mode="shared", queries=entries)
    live.refresh_shared(pub, actor_user_id="u1")
    calls = {"approval": 0, "metric": 0}
    approvals, metric_repo = metrics["approvals"], metrics["metric_repo"]
    real_approval, real_metric = approvals.get, metric_repo.get

    def approval(approval_id):
        calls["approval"] += 1
        return real_approval(approval_id)

    def metric(metric_id):
        calls["metric"] += 1
        return real_metric(metric_id)

    monkeypatch.setattr(approvals, "get", approval)
    monkeypatch.setattr(metric_repo, "get", metric)
    with request_memo():
        manifest = live.manifest_for(pub)
        snapshots = [live.snapshot(pub, entry["name"]) for entry in entries]

    assert not any(q.get("withheld") for q in manifest["queries"])
    assert all(snapshot["rows"] for snapshot in snapshots)
    assert calls == {"approval": 1, "metric": 1}


def test_a_revoked_shared_metric_is_withheld_in_the_status_lists_and_freshness(svc, repos, metrics, live):
    from src.artifacts import reader_data_status

    metrics["approve"]()
    pub = _published(svc, repos)
    live.refresh_shared(pub, actor_user_id="u1")
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")

    manifest = live.manifest_for(pub)
    entry = manifest["queries"][0]
    assert entry["withheld"] is True and [entry[k] for k in TIMING] == [None, None, None]
    summary = reader_data_status.summarise(manifest)
    assert summary["withheld"] == ["mrr_by_country"]
    assert (summary["failed_updates"], summary["not_computed"]) == ([], [])
    assert (summary["refreshed_at"], summary["oldest_as_of"], summary["last_error"]) == (None, None, None)

    blocked = {"queries": [{"name": "rev", "withheld": True, "refreshed_at": None, "last_error": None}]}
    lists = reader_data_status.summarise(blocked)
    assert (lists["withheld"], lists["not_computed"], lists["failed_updates"]) == (["rev"], [], [])


def test_a_revoked_shared_metric_whose_object_is_gone_shows_no_timing(svc, repos, metrics, live, store):
    metrics["approve"]()
    pub = _published(svc, repos)
    live.refresh_shared(pub, actor_user_id="u1")
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")
    store.objects.pop(repos["data"].get(pub["id"], "mrr_by_country")["object_key"])

    snapshot = live.snapshot(pub, "mrr_by_country")
    assert snapshot["last_error"] == "snapshot_unavailable"
    assert [snapshot[k] for k in TIMING] == [None, None, None]


def test_a_revoked_viewer_metric_is_withheld_in_the_manifest_as_in_the_snapshot(svc, repos, metrics, live):
    from src.artifacts.reader_data_status import query_states

    metrics["approve"]()
    pub = _viewer_published(svc, repos, live)
    live.refresh_viewer(pub, viewer=VIEWER)
    shown = live.manifest_for(pub, viewer=VIEWER)["queries"][0]
    assert shown["row_count"] == 1 and shown["last_attempt_status"] == "succeeded" and "withheld" not in shown
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")

    manifest = live.manifest_for(pub, viewer=VIEWER)
    entry = manifest["queries"][0]
    assert entry["withheld"] is True and entry["row_count"] is None
    assert [entry[k] for k in TIMING] == [None, None, None]
    assert query_states(manifest)[0]["state"] == "withheld"
    snapshot = live.snapshot(pub, "mrr_by_country", viewer=VIEWER)
    assert snapshot["rows"] == [] and [snapshot[k] for k in TIMING] == [None, None, None]


def test_a_capped_metric_whose_approval_is_revoked_shows_no_timing_in_either_view(
    svc, repos, metrics, live, runner, limits
):
    metrics["approve"]()
    pub = _published(svc, repos)
    limits["max_rows_per_query"] = 1
    runner.default = FakeResult(truncated=True)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "mrr_by_country")["last_attempt_status"] == "failed"
    metrics["approvals"].revoke_active(METRIC_ID, "u1", "wrong")

    snapshot = live.snapshot(pub, "mrr_by_country")
    entry = live.manifest_for(pub)["queries"][0]
    assert snapshot["error_code"] == "row_cap_exceeded" and snapshot["rows"] == []
    assert [snapshot[k] for k in TIMING] == [entry[k] for k in TIMING] == [None, None, None]
    assert entry["withheld"] is True
