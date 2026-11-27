from __future__ import annotations

import copy

import pytest

from src.workflows import data_sources, step_data
from src.workflows.actions.disclosure import read_sources_of
from src.workflows.actions.errors import ActionRefused
from src.workflows.validator import ValidationContext, validate_definition

ON = {"agent_workflows"}


@pytest.fixture(autouse=True)
def switches_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name, *a, **k: True if name in ON else real(name, *a, **k))


def _base() -> dict:
    return {
        "workflow": "parts-support",
        "goal": "Find the part a customer asks about",
        "owner": "owner@example.com",
        "trigger": "manual",
        "budget": {"usd": 5},
        "bindings": {
            "manuals": {"collection": "col_abc"},
            "alerts": {"slack_channel": "#alerts"},
            "support": {"agent": "support"},
        },
        "do": [
            {
                "find": {
                    "agent": "$bindings.support",
                    "task": "Find the part",
                    "data": {
                        "tables": ["parts", "collection_col_abc_stock_1a2b"],
                        "collections": ["$bindings.manuals"],
                    },
                    "budget": {"usd": 0.5, "queries": 5, "rows": 200},
                    "output_schema": {"part": "string"},
                }
            },
            {
                "tell": {
                    "call": "slack.post_message",
                    "input": {"channel": "$bindings.alerts", "text": "Part: $find.output.part"},
                    "approval": "none",
                }
            },
        ],
    }


def _codes(raw: dict, ctx: ValidationContext | None = None) -> list[str]:
    return [i.code for i in validate_definition(raw, ctx or ValidationContext()).errors]


def test_named_tables_and_collections_are_sources_the_owner_acknowledges_per_destination():
    result = validate_definition(_base())
    assert result.valid, [i.public() for i in result.errors]
    assert result.normalized["do"][0]["find"]["data"] == _base()["do"][0]["find"]["data"]
    required = result.disclosure["acknowledgements_required"]
    tables = {p["source"]["value"] for p in required if p["source"]["kind"] == "agnes_table"}
    assert tables == {"parts", "collection_col_abc_stock_1a2b"}
    assert any(p["source"]["kind"] == "collection" and p["source"]["binding"] == "manuals" for p in required)
    assert read_sources_of(_base()) == [
        {"kind": "agnes_table", "value": "parts"},
        {"kind": "agnes_table", "value": "collection_col_abc_stock_1a2b"},
        {"kind": "collection", "value": "col_abc"},
    ]


@pytest.mark.parametrize(
    ("data", "code"),
    [
        ({"collections": ["col_abc"]}, "data_collection_binding"),
        ({"collections": ["$bindings.alerts"]}, "data_collection_binding"),
        ({"tables": ['parts"; drop']}, "invalid_data_table"),
        ({"tables": []}, "agent_data_empty"),
    ],
)
def test_data_names_registered_tables_and_collection_bindings_only(data, code):
    raw = _base()
    raw["do"][0]["find"]["data"] = data
    assert code in _codes(raw)


def test_a_service_workflow_agent_cannot_name_data_yet():
    assert "agent_data_service" in _codes(_base(), ValidationContext(instance_only=True))


def test_a_query_reads_only_the_named_tables_at_their_pinned_identity():
    named = ["parts@2026-01-01", "stock@2026-01-02"]
    data_sources.require_named({"parts": "parts@2026-01-01"}, named)
    with pytest.raises(ActionRefused) as outside:
        data_sources.require_named({"parts": "parts@2026-01-01", "salaries": "salaries@x"}, named)
    assert outside.value.code == "table_not_named"
    assert "salaries" in outside.value.message
    with pytest.raises(ActionRefused) as changed:
        data_sources.require_named({"parts": "parts@2026-02-01"}, named)
    assert changed.value.code == "tables_changed"
    with pytest.raises(ActionRefused) as nothing:
        data_sources.require_named({}, named)
    assert nothing.value.code == "table_not_named"


def test_the_scope_comes_from_the_activation_pins_with_the_step_limits():
    body = _base()["do"][0]["find"]
    pins = {
        "tables": {"find": ["parts@1", "collection_col_abc_stock_1a2b@2"]},
        "collections": {"manuals": "col_abc"},
    }
    assert step_data.pinned_scope(body, "find", pins) == {
        "tables": ["parts@1", "collection_col_abc_stock_1a2b@2"],
        "collections": {"manuals": "col_abc"},
        "queries": 5,
        "rows": 200,
    }
    unpinned = step_data.pinned_scope(body, "find", {"collections": {"manuals": "col_abc"}})
    assert isinstance(unpinned, str) and "activate it again" in unpinned
    short = step_data.pinned_scope(body, "find", {**pins, "tables": {"find": ["parts@1"]}})
    assert isinstance(short, str) and "collection_col_abc_stock_1a2b" in short
    defaults = copy.deepcopy(body)
    defaults["budget"] = {"usd": 1}
    assert step_data.limits(defaults) == {"queries": 20, "rows": 5000}
    assert step_data.pinned_scope({"agent": "x"}, "find", pins) is None


def test_the_run_view_lists_what_the_agent_read_with_its_limits():
    reads = [
        {"kind": "query", "sql": "select 1", "rows": 3, "outcome": "ok"},
        {"kind": "query", "sql": "select * from salaries", "rows": 0, "outcome": "refused", "error": "not named"},
    ]
    view = step_data.run_view({"_agnes_data_reads": reads, "ok": True}, {"queries": 5, "rows": 200})
    assert view == {
        "data_reads": reads,
        "data_limits": {"queries": 5, "rows": 200, "queries_used": 2, "rows_used": 3},
    }
    assert step_data.run_view({"ok": True}, {"queries": 5, "rows": 200}) is None


def test_the_data_tools_skip_the_approval_card_only_inside_a_step_that_names_data(monkeypatch):
    from app.chat import runner

    monkeypatch.setenv("AGNES_ACTION_MODE", "1")
    monkeypatch.delenv("AGNES_STEP_DATA", raising=False)
    assert runner._mcp_tool_is_read_only("mcp__agnes__query_tables") is False
    monkeypatch.setenv("AGNES_STEP_DATA", '{"tables": [{"name": "parts"}]}')
    assert runner._mcp_tool_is_read_only("mcp__agnes__query_tables") is True
    monkeypatch.delenv("AGNES_ACTION_MODE")
    assert runner._mcp_tool_is_read_only("mcp__agnes__query_tables") is False


def test_the_sandbox_registers_only_the_tools_of_the_named_sources():
    from cli.mcp import step_data as sandbox

    added: list[str] = []

    class Server:
        def add_tool(self, fn, *, name, description, annotations):
            added.append(name)
            assert annotations.read_only_hint is True

    tables_only = '{"tables": [{"name": "parts"}], "limits": {"queries": 5, "rows": 200}}'
    assert sandbox.register(Server(), {"AGNES_STEP_DATA": tables_only}) is True
    assert added == ["query_tables"]
    assert sandbox.register(Server(), {}) is False


@pytest.mark.parametrize("path", ["query", "search", "read"])
def test_a_person_cannot_use_the_step_data_routes(seeded_app, path):
    body = {
        "query": {"sql": "select 1"},
        "search": {"collection": "col_abc", "query": "pump"},
        "read": {"collection": "col_abc", "file_id": "cf_1"},
    }[path]
    response = seeded_app["client"].post(
        f"/api/workflow-steps/data/{path}",
        json=body,
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_a_workflow_step"


class _Runs:
    def __init__(self):
        self.reads: list[dict] = []

    def step_data_reads(self, session_id):
        return list(self.reads)

    def record_step_data_read(self, session_id, entry, *, max_queries, max_rows):
        if len(self.reads) >= max_queries or sum(r["rows"] for r in self.reads) + entry["rows"] > max_rows:
            return False
        self.reads.append(entry)
        return True


def _session(queries=3, rows=5):
    return step_data.StepSession(
        "sess_1", "u_owner", {"tables": ["parts@1"], "collections": {}, "queries": queries, "rows": rows}
    )


@pytest.fixture
def runs(monkeypatch):
    import src.repositories as repositories

    store = _Runs()
    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: store)
    monkeypatch.setattr(data_sources, "owner_user", lambda user_id: {"id": user_id})
    return store


def test_a_query_is_kept_with_its_rows_and_cut_to_the_rows_left(runs, monkeypatch):
    seen = {}

    class Result:
        columns = ["id"]
        rows = [[1], [2], [3], [4]]
        truncated = False

    def run(sql, named, user, *, max_rows, max_bytes):
        seen.update(sql=sql, named=named, user=user, max_rows=max_rows)
        return Result(), ["parts"]

    monkeypatch.setattr(data_sources, "run_named_query", run)
    answer = step_data.run_query(_session(rows=3), "select id from parts")
    assert seen == {"sql": "select id from parts", "named": ["parts@1"], "user": {"id": "u_owner"}, "max_rows": 3}
    assert answer["rows"] == [[1], [2], [3]] and answer["truncated"] is True
    assert answer["limits"] == {"queries": 3, "rows": 3, "queries_used": 1, "rows_used": 3}
    assert runs.reads[0]["sources"] == ["agnes_table:parts"] and runs.reads[0]["outcome"] == "ok"
    with pytest.raises(step_data.StepDataRefused) as spent:
        step_data.run_query(_session(rows=3), "select id from parts")
    assert spent.value.code == "row_limit_reached"
    assert len(runs.reads) == 1


def test_a_refused_query_is_kept_and_counts_until_the_limit(runs, monkeypatch):
    def refuse(sql, named, user, *, max_rows, max_bytes):
        raise ActionRefused("the query reads salaries, which this step does not name", code="table_not_named")

    monkeypatch.setattr(data_sources, "run_named_query", refuse)
    for _ in range(2):
        with pytest.raises(step_data.StepDataRefused) as refused:
            step_data.run_query(_session(queries=2), "select * from salaries")
        assert refused.value.code == "table_not_named"
    assert [r["outcome"] for r in runs.reads] == ["refused", "refused"]
    assert runs.reads[0]["error"].startswith("the query reads salaries")
    with pytest.raises(step_data.StepDataRefused) as limit:
        step_data.run_query(_session(queries=2), "select * from parts")
    assert limit.value.code == "query_limit_reached"
    assert len(runs.reads) == 2


def test_a_search_must_name_a_collection_of_the_step(runs):
    session = step_data.StepSession(
        "sess_1", "u_owner", {"tables": [], "collections": {"manuals": "col_abc"}, "queries": 3, "rows": 5}
    )
    with pytest.raises(step_data.StepDataRefused) as refused:
        step_data.search(session, "col_other", "pump", 5)
    assert refused.value.code == "collection_not_named"
    assert runs.reads == []


def test_readiness_pins_the_named_tables_and_names_a_missing_or_unreadable_one(monkeypatch):
    from datetime import UTC, datetime

    import src.repositories as repositories
    from src.workflows import readiness

    rows = {"parts": {"registered_at": "2026-01-01"}, "collection_col_abc_stock_1a2b": {"registered_at": "2026-01-02"}}

    class Registry:
        def get(self, table_id):
            return rows.get(table_id)

    readable = {"parts", "collection_col_abc_stock_1a2b"}
    monkeypatch.setattr(repositories, "table_registry_repo", lambda: Registry())
    monkeypatch.setattr(data_sources, "owner_can_read_table", lambda owner, table: table in readable)

    def check(definition):
        run = readiness._Run("wf_1", datetime.now(UTC))
        report = readiness.ReadinessReport("wf_1", 1, None, False, None)
        readiness._agent_data_checks(run, report, definition, "u_owner")
        return run.checks, report.pins

    checks, pins = check(_base())
    assert [c.code for c in checks] == ["data_tables_pinned"]
    assert pins["tables"]["find"] == ["collection_col_abc_stock_1a2b@2026-01-02", "parts@2026-01-01"]

    readable.discard("parts")
    checks, pins = check(_base())
    assert [(c.code, c.status, c.path) for c in checks] == [("data_table_access", "red", "do.find.data.tables")]
    assert "find" not in pins["tables"]

    missing = _base()
    missing["do"][0]["find"]["data"]["tables"] = ["nowhere"]
    checks, _pins = check(missing)
    assert checks[0].code == "data_table_missing" and "nowhere" in checks[0].message


@pytest.mark.parametrize(
    ("files", "red"),
    [
        (
            [
                {
                    "filename": "a.csv",
                    "processing_status": "indexed",
                    "processing_detail": {"kind": "tabular", "derived_table_ids": ["collection_col_abc_a_1"]},
                },
                {"filename": "b.xlsx", "processing_status": "pending", "processing_detail": None},
            ],
            True,
        ),
        (
            [
                {
                    "filename": "a.csv",
                    "processing_status": "indexed",
                    "processing_detail": {"kind": "tabular", "derived_table_ids": ["collection_col_abc_a_1"]},
                },
                {"filename": "manual.pdf", "processing_status": "indexed", "processing_detail": {"kind": "text"}},
            ],
            False,
        ),
        ([], False),
    ],
)
def test_readiness_is_red_when_a_bound_collection_holds_only_tables(monkeypatch, files, red):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    import src.ingest.runner
    import src.repositories as repositories
    from src.workflows import readiness

    assert src.ingest.runner.corpus_files_repo is repositories.corpus_files_repo
    monkeypatch.setattr(data_sources, "owner_can_read_collection", lambda owner, collection: True)
    monkeypatch.setattr(
        repositories, "corpus_files_repo", lambda: SimpleNamespace(list_for_corpus=lambda corpus, limit: files)
    )
    run = readiness._Run("wf_1", datetime.now(UTC))
    readiness._data_read_checks(run, readiness.ReadinessReport("wf_1", 1, None, False, None), _base(), "u_owner")
    found = [c for c in run.checks if c.code == "collection_files_are_tables"]
    assert bool(found) == red
    if red:
        assert found[0].status == "red" and found[0].path == "bindings.manuals"
        assert "bind them as tables (collection_col_abc_a_1)" in found[0].message
        assert found[0].fix is not None and "data.tables (collection_col_abc_a_1)" in found[0].fix.text


def test_a_collection_binding_no_step_reads_is_not_checked(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    import src.ingest.runner
    import src.repositories as repositories
    from src.workflows import readiness

    assert src.ingest.runner.corpus_files_repo is repositories.corpus_files_repo
    tabular = [
        {
            "filename": "a.csv",
            "processing_status": "indexed",
            "processing_detail": {"kind": "tabular", "derived_table_ids": ["collection_col_abc_a_1"]},
        }
    ]
    monkeypatch.setattr(data_sources, "owner_can_read_collection", lambda owner, collection: False)
    monkeypatch.setattr(
        repositories, "corpus_files_repo", lambda: SimpleNamespace(list_for_corpus=lambda corpus, limit: tabular)
    )
    definition = _base()
    definition["do"][0]["find"]["data"] = {"tables": ["parts"]}
    run = readiness._Run("wf_1", datetime.now(UTC))
    report = readiness.ReadinessReport("wf_1", 1, None, False, None)
    readiness._data_read_checks(run, report, definition, "u_owner")
    assert not [c for c in run.checks if c.code in ("binding_collection", "collection_files_are_tables")]
    assert report.pins["collections"] == {}
