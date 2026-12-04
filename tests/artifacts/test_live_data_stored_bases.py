from __future__ import annotations

from types import SimpleNamespace

import pytest

from connectors.bigquery.access import BqQueryTimeout
from src.source_access import bq_references
from src.source_access.bq_references import DryRun
from src.source_access.refusals import SourceAccessRefusal
from tests.artifacts import test_live_data as _live

FakeRunner = _live.FakeRunner
VIEWER = _live.VIEWER
_artifact = _live._artifact
_bq_shared_artifact = _live._bq_shared_artifact
_bq_viewer_artifact = _live._bq_viewer_artifact

store = _live.store
cache = _live.cache
limits = _live.limits
repos = _live.repos
svc = _live.svc
audience = _live.audience
access = _live.access

PROJECT = "data-prj"
HR_BASE = (PROJECT, "hr", "employees")
_BILLING = SimpleNamespace(projects=SimpleNamespace(billing=PROJECT))
_MODES = {"web_sessions": "service", "hr_base": "service"}
_MATERIALIZED: dict[str, list[list[str]] | None] = {}


class PhysicalCatalog:
    def list_all(self):
        return [
            {"id": "orders", "name": "orders", "query_mode": "local", "source_type": "keboola"},
            {
                "id": "web_sessions",
                "name": "web_sessions",
                "query_mode": "remote",
                "source_type": "bigquery",
                "bucket": "ops",
                "source_table": "v_sessions",
                "enforcement_mode": _MODES["web_sessions"],
            },
            {
                "id": "hr_base",
                "name": "hr_base",
                "query_mode": "remote",
                "source_type": "bigquery",
                "bucket": "hr",
                "source_table": "employees",
                "enforcement_mode": _MODES["hr_base"],
            },
            {
                "id": "mat_hr",
                "name": "mat_hr",
                "query_mode": "materialized",
                "source_type": "bigquery",
                "enforcement_mode": "service",
            },
        ]

    def list_by_source(self, source_type):
        return [r for r in self.list_all() if r.get("source_type") == source_type]


class NotingRunner(FakeRunner):
    def __init__(self) -> None:
        super().__init__()
        self.bases: list[tuple[str, str, str]] | None = None

    def run(self, sql, **kwargs):
        if self.bases is not None:
            bq_references._note_source_bases(_BILLING, "SELECT 1", DryRun(0, tuple(self.bases), "SELECT"))
        return super().run(sql, **kwargs)


@pytest.fixture
def runner() -> NotingRunner:
    return NotingRunner()


@pytest.fixture
def live(repos, store, runner, cache, limits, audience, access, monkeypatch):
    from src.artifacts.live_data import LiveDataService

    monkeypatch.setattr("src.source_access.modes.default_data_project", lambda: PROJECT)
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: PhysicalCatalog(), raising=False)
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda artifact, **kw: None)
    monkeypatch.setitem(_MODES, "web_sessions", "service")
    monkeypatch.setitem(_MODES, "hr_base", "service")
    _MATERIALIZED.clear()
    monkeypatch.setattr(
        "src.source_access.stored_results.materialized_record", lambda table_id: _MATERIALIZED.get(table_id)
    )
    return LiveDataService(
        repo=repos["pub"],
        data_repo=repos["data"],
        store=store,
        runner=runner,
        cache=cache,
        limits=limits,
        users_repo=_live.FakeUsers(),
        catalog_repo=PhysicalCatalog(),
        audience_check=audience.covers,
        table_access=access.can_read,
    )


def _base_turns_passthrough(monkeypatch):
    monkeypatch.setitem(_MODES, "hr_base", "passthrough")


def test_a_shared_snapshot_records_the_tables_it_was_built_from(svc, repos, live, runner):
    runner.bases = [HR_BASE]
    pub = _bq_shared_artifact(svc, repos, live)

    live.refresh_shared(pub, actor_user_id="u1")

    assert repos["data"].get(pub["id"], "sessions")["source_bases"] == [list(HR_BASE)]


def test_a_shared_snapshot_built_from_a_table_that_turns_passthrough_is_withheld(svc, repos, live, runner, monkeypatch):
    runner.bases = [HR_BASE]
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "sessions")["rows"] == [[1]]

    _base_turns_passthrough(monkeypatch)

    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert exc.value.reason == "passthrough_path_unsupported"
    assert live.manifest_for(pub)["queries"][0]["row_count"] is None


def test_a_shared_snapshot_built_from_other_tables_stays_served(svc, repos, live, runner, monkeypatch):
    runner.bases = [(PROJECT, "ops", "events")]
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "sessions")["rows"] == [[1]]
    assert live.manifest_for(pub)["queries"][0]["row_count"] == 1


def test_an_unrecorded_bigquery_snapshot_is_withheld_while_anything_reads_as_each_person(
    svc, repos, live, runner, monkeypatch
):
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")
    assert live.snapshot(pub, "sessions")["rows"] == [[1]]

    _base_turns_passthrough(monkeypatch)
    runner.bases = [(PROJECT, "ops", "events")]
    runner.default = BqQueryTimeout(58)
    monkeypatch.setattr(live, "next_allowed_at", lambda *a, **k: None)
    live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")

    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "sessions")
    assert live.manifest_for(pub)["queries"][0]["withheld"] is True


def test_an_unrecorded_snapshot_without_bigquery_stays_served(svc, repos, live, monkeypatch):
    pub = _artifact(svc, repos, mode="shared")
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "revenue")["rows"] == [[1]]


def test_a_failed_refresh_keeps_the_record_of_the_rows_it_carries(svc, repos, live, runner, monkeypatch):
    runner.bases = [HR_BASE]
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")
    runner.default = RuntimeError("warehouse down")
    monkeypatch.setattr(live, "next_allowed_at", lambda *a, **k: None)

    live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")

    row = repos["data"].get(pub["id"], "sessions")
    assert row["last_error"]
    assert row["source_bases"] == [list(HR_BASE)]


def test_a_service_viewer_entry_built_from_a_table_that_turns_passthrough_is_not_served(
    svc, repos, live, runner, monkeypatch
):
    runner.bases = [HR_BASE]
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)
    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "sessions", viewer=VIEWER) is None
    assert live.manifest_for(pub, viewer=VIEWER)["queries"][0]["row_count"] is None


def test_a_service_viewer_entry_built_from_other_tables_stays_served(svc, repos, live, runner, monkeypatch):
    runner.bases = [(PROJECT, "ops", "events")]
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.refresh_viewer(pub, viewer=VIEWER)

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]


def test_a_shared_snapshot_over_a_materialized_table_records_that_tables_bases(svc, repos, live):
    _MATERIALIZED["mat_hr"] = [list(HR_BASE)]
    pub = _bq_shared_artifact(svc, repos, live, table="mat_hr")

    live.refresh_shared(pub, actor_user_id="u1")

    assert repos["data"].get(pub["id"], "sessions")["source_bases"] == [list(HR_BASE)]


def test_a_shared_snapshot_over_a_materialized_table_built_from_other_tables_stays_served(
    svc, repos, live, monkeypatch
):
    _MATERIALIZED["mat_hr"] = [[PROJECT, "ops", "events"]]
    pub = _bq_shared_artifact(svc, repos, live, table="mat_hr")
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "sessions")["rows"] == [[1]]
    assert live.manifest_for(pub)["queries"][0]["row_count"] == 1


def test_a_shared_snapshot_over_a_materialized_table_whose_base_turns_passthrough_is_withheld_for_good(
    svc, repos, live, monkeypatch
):
    _MATERIALIZED["mat_hr"] = [list(HR_BASE)]
    pub = _bq_shared_artifact(svc, repos, live, table="mat_hr")
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)

    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert "Refresh it" not in exc.value.hint
    assert "cannot" in exc.value.hint


def test_a_shared_snapshot_over_an_untraceable_materialized_table_has_no_record(svc, repos, live, monkeypatch):
    _MATERIALIZED["mat_hr"] = None
    pub = _bq_shared_artifact(svc, repos, live, table="mat_hr")
    live.refresh_shared(pub, actor_user_id="u1")

    assert repos["data"].get(pub["id"], "sessions")["source_bases"] is None
    _base_turns_passthrough(monkeypatch)
    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert "Refresh it" not in exc.value.hint


def test_an_unrecorded_snapshot_a_refresh_can_rebuild_says_so(svc, repos, live, monkeypatch):
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)

    with pytest.raises(SourceAccessRefusal) as exc:
        live.snapshot(pub, "sessions")
    assert "Refresh it" in exc.value.hint


def test_a_service_viewer_entry_over_a_materialized_table_built_from_other_tables_stays_served(
    svc, repos, live, monkeypatch
):
    _MATERIALIZED["mat_hr"] = [[PROJECT, "ops", "events"]]
    pub = _bq_viewer_artifact(svc, repos, live, monkeypatch)
    live.store.objects[repos["pub"].get_version(pub["id"], 1)["queries_key"]] = (
        b'{"schema": 1, "queries": [{"name": "sessions", "sql": "SELECT 1 AS n FROM mat_hr", "max_rows": 10}]}'
    )
    live.refresh_viewer(pub, viewer=VIEWER)

    _base_turns_passthrough(monkeypatch)

    assert live.snapshot(pub, "sessions", viewer=VIEWER)["rows"] == [[1]]


def test_a_throttled_refresh_withholds_the_counts_of_a_withheld_row(svc, repos, live, runner, monkeypatch):
    runner.bases = [HR_BASE]
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)
    answer = live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")

    assert answer["refreshed"] is False
    assert answer["results"]["sessions"] == {"row_count": None, "truncated": False, "error": None}


def test_a_throttled_refresh_keeps_the_counts_of_a_served_row(svc, repos, live, runner, monkeypatch):
    runner.bases = [(PROJECT, "ops", "events")]
    pub = _bq_shared_artifact(svc, repos, live)
    live.refresh_shared(pub, actor_user_id="u1")

    _base_turns_passthrough(monkeypatch)
    answer = live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")

    assert answer["results"]["sessions"]["row_count"] == 1


def test_a_query_that_never_succeeded_shows_its_error_instead_of_a_refusal(svc, repos, live, runner, monkeypatch):
    _base_turns_passthrough(monkeypatch)
    pub = _bq_shared_artifact(svc, repos, live)
    runner.default = BqQueryTimeout(58)
    live.refresh_shared(pub, actor_user_id="u1")
    assert repos["data"].get(pub["id"], "sessions")["source_bases"] is None
    runner.bases = [(PROJECT, "ops", "events")]
    monkeypatch.setattr(live, "next_allowed_at", lambda *a, **k: None)
    live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")
    monkeypatch.delattr(live, "next_allowed_at")

    snap = live.snapshot(pub, "sessions")
    entry = live.manifest_for(pub)["queries"][0]
    answer = live.refresh_shared(repos["pub"].get(pub["id"]), actor_user_id="u1")

    timeout = str(BqQueryTimeout(58))
    assert timeout in snap["last_error"]
    assert snap["rows"] == []
    assert timeout in entry["last_error"]
    assert "withheld" not in entry
    assert answer["refreshed"] is False
    assert timeout in answer["results"]["sessions"]["error"]


def test_the_error_of_a_query_that_read_a_passthrough_base_stays_withheld(svc, repos, live, runner, monkeypatch):
    _base_turns_passthrough(monkeypatch)
    pub = _bq_shared_artifact(svc, repos, live)
    runner.bases = [HR_BASE]
    runner.default = RuntimeError("Bad int64 value: 'a value from the table'")
    live.refresh_shared(pub, actor_user_id="u1")

    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "sessions")
    entry = live.manifest_for(pub)["queries"][0]
    assert entry["withheld"] is True
    assert entry["last_error"] is None
