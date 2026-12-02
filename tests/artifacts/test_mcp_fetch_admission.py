from __future__ import annotations

import inspect
import json
import time
from types import SimpleNamespace

import pytest

from src.artifacts import mcp_fetch_admission as admission
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import parse_manifest, validate_manifest

FETCH = {
    "name": "issues",
    "source": "github",
    "tool": "search_issues",
    "arguments": {"q": {"$concat": ["updated:>=", {"$relative_date": {"days_ago": 7}}]}, "perPage": 50},
    "rows_path": "items",
    "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
    "paging": {"page_arg": "page", "per_page_arg": "perPage"},
    "max_pages": 3,
}
BUNDLE = {
    "schema": 1,
    "fetches": [FETCH],
    "queries": [{"name": "n", "sql": "SELECT count(*) AS n FROM issues", "over": "fetches"}],
}
PROPERTIES = {"q": {"type": "string"}, "perPage": {"type": "integer"}, "page": {"type": "integer"}}
SCHEMA = {
    "type": "object",
    "properties": PROPERTIES,
    "required": ["q"],
    "additionalProperties": False,
}
SOURCE = {"id": "src-1", "name": "github", "enabled": True, "scope": "per_user"}
TOOL = {
    "tool_id": "t-1",
    "source_id": "src-1",
    "original_name": "search_issues",
    "mode": "passthrough",
    "enabled": True,
    "mutating": False,
    "input_schema": SCHEMA,
}


class _Sources:
    def __init__(self, *rows: dict) -> None:
        self.rows = {row["name"]: row for row in rows}

    def get_by_name(self, name: str):
        return self.rows.get(name)


class _Tools:
    def __init__(self, *rows: dict) -> None:
        self.rows = list(rows)

    def list_for_source(self, source_id: str):
        return [row for row in self.rows if row["source_id"] == source_id]


@pytest.fixture(autouse=True)
def _fresh_verdicts():
    admission._verdicts.clear()
    admission._timeouts.clear()


def _fetches(**over):
    return parse_manifest({**BUNDLE, "fetches": [{**FETCH, **over}]}).fetches


def _admit(fetches=None, *, source=SOURCE, tool=TOOL, allowlist=("github/search_issues",), switch_on=True):
    return admission.admit_all(
        _fetches() if fetches is None else fetches,
        switch_on=switch_on,
        allowlist=allowlist,
        sources_repo=_Sources(*([source] if source else [])),
        tools_repo=_Tools(*([tool] if tool else [])),
    )[0]


def test_a_listed_read_only_passthrough_tool_of_a_per_user_source_is_admitted_with_its_schema_checked():
    result = _admit()
    assert result.admitted and result.schema_checked and result.tool == TOOL


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"switch_on": False}, "fetches_disabled"),
        ({"allowlist": ()}, "fetch_tool_not_allowed"),
        ({"allowlist": ("github/other_tool",)}, "fetch_tool_not_allowed"),
        ({"source": None}, "fetch_source_unavailable"),
        ({"source": {**SOURCE, "enabled": False}}, "fetch_source_unavailable"),
        ({"source": {**SOURCE, "scope": "shared"}}, "fetch_source_not_per_user"),
        ({"source": {**SOURCE, "scope": None}}, "fetch_source_not_per_user"),
        ({"tool": None}, "fetch_tool_unavailable"),
        ({"tool": {**TOOL, "enabled": False}}, "fetch_tool_unavailable"),
        ({"tool": {**TOOL, "mode": "materialize"}}, "fetch_tool_unavailable"),
        ({"tool": {**TOOL, "mutating": True}}, "fetch_tool_mutating"),
        ({"tool": {**TOOL, "mutating": None}}, "fetch_tool_mutating"),
    ],
)
def test_a_fetch_is_refused_unless_every_admission_rule_holds(kwargs, code):
    result = _admit(**kwargs)
    assert not result.admitted and result.code == code


def test_a_mutating_tool_is_refused_for_everyone_since_admission_takes_no_caller():
    assert "actor" not in inspect.signature(admission.admit_all).parameters
    assert "user" not in inspect.signature(admission.admit_all).parameters
    assert _admit(tool={**TOOL, "mutating": True}).code == "fetch_tool_mutating"


def test_arguments_are_checked_against_the_tool_inputs_after_dates_resolve_and_paging_is_injected(monkeypatch):
    from datetime import date

    monkeypatch.setattr(admission, "today", lambda: date(2026, 3, 1))
    assert admission.first_page_arguments(_fetches()[0]) == {"q": "updated:>=2026-02-22", "perPage": 50, "page": 1}
    wrong_type = _admit(
        tool={**TOOL, "input_schema": {**SCHEMA, "properties": {**PROPERTIES, "q": {"type": "integer"}}}}
    )
    assert wrong_type.code == "fetch_arguments_invalid" and "is not of type 'integer'" in wrong_type.message
    no_page = {**SCHEMA, "properties": {"q": {"type": "string"}, "perPage": {"type": "integer"}}}
    assert _admit(tool={**TOOL, "input_schema": no_page}).code == "fetch_arguments_invalid"


def test_a_cursor_paged_fetch_is_checked_with_the_first_page_arguments_actually_sent():
    cursor_schema = {
        "type": "object",
        "properties": {
            "q": {"type": "string"},
            "perPage": {"type": "integer"},
            "cursor": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
        },
        "additionalProperties": False,
    }
    fetches = _fetches(paging={"cursor_arg": "cursor", "next_cursor_path": "next"})
    assert "cursor" not in admission.first_page_arguments(fetches[0])
    assert _admit(fetches, tool={**TOOL, "input_schema": cursor_schema}).admitted


def test_relative_dates_resolve_against_today_when_the_schema_constrains_dates(monkeypatch):
    from datetime import date

    monkeypatch.setattr(admission, "today", lambda: date(2026, 11, 11))
    dated = {
        "type": "object",
        "properties": {
            "since": {"type": "string", "format": "date", "pattern": "^202[6-9]-"},
            "perPage": {"type": "integer"},
            "page": {"type": "integer"},
        },
        "required": ["since"],
        "additionalProperties": False,
    }
    fetches = _fetches(arguments={"since": {"$relative_date": {"days_ago": 30}}, "perPage": 50})
    result = _admit(fetches, tool={**TOOL, "input_schema": dated})
    assert result.admitted and result.schema_checked


def test_a_remote_ref_in_a_stored_schema_is_refused_without_any_network_call(monkeypatch):
    import socket
    import urllib.request

    calls: list[object] = []

    def no_network(*args, **kwargs):
        calls.append(args)
        raise OSError("network is not allowed in this test")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    remote = {"type": "object", "properties": {"q": {"$ref": "http://169.254.169.254/x"}}}
    result = _admit(tool={**TOOL, "input_schema": remote})
    assert result.code == "fetch_tool_schema_unevaluable"
    assert calls == []


def test_a_catastrophic_pattern_in_the_tools_input_schema_is_refused_within_its_cpu_bound(monkeypatch):
    from src import schema_evaluation

    monkeypatch.setattr(schema_evaluation, "EVALUATION_CPU_S", 1)
    children: list[object] = []
    real_evaluate = schema_evaluation.evaluate

    def counted(instance, schema):
        children.append(schema)
        return real_evaluate(instance, schema)

    monkeypatch.setattr(schema_evaluation, "evaluate", counted)
    hostile = {**SCHEMA, "properties": {**PROPERTIES, "q": {"type": "string", "pattern": "^(a+)+$"}}}
    fetches = _fetches(arguments={"q": "a" * 40 + "!", "perPage": 50})
    cpu_before = time.process_time()
    result = _admit(fetches, tool={**TOOL, "input_schema": hostile})
    assert result.code == "fetch_tool_schema_unevaluable" and not result.admitted
    assert "1 seconds of CPU time" in str(result.message)
    assert time.process_time() - cpu_before < 1
    assert _admit(fetches, tool={**TOOL, "input_schema": hostile}).code == "fetch_tool_schema_unevaluable"
    assert len(children) == 1


def test_distinct_schema_checks_wait_for_the_evaluation_pool_instead_of_each_starting_a_child(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from src import schema_evaluation
    from tests._wait import wait_until

    lock = threading.Lock()
    release = threading.Event()
    running = peak = 0

    def child(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        release.wait(10)
        with lock:
            running -= 1
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", child)
    workers = schema_evaluation._EVALUATION_WORKERS
    misses = workers + 3
    tools = [{**TOOL, "input_schema": {**SCHEMA, "title": f"schema {n}"}} for n in range(misses)]
    with ThreadPoolExecutor(max_workers=misses) as callers:
        pending = [callers.submit(_admit, tool=tool) for tool in tools]
        try:
            wait_until(
                lambda: running == misses or (schema_evaluation._evaluations_held == misses and running == workers)
            )
        finally:
            release.set()
        admissions = [future.result(timeout=10) for future in pending]
    assert peak == workers
    assert all(a.admitted and a.schema_checked for a in admissions)


def _evaluator_down(instance, schema):
    from src import schema_evaluation

    raise schema_evaluation.EvaluatorUnavailable("the evaluator could not be started")


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        pytest.param("evaluate", _evaluator_down, id="down"),
        pytest.param("_EVALUATION_ADMISSION_LIMIT", 0, id="pool_full"),
    ],
)
def test_an_evaluator_that_cannot_run_refuses_the_fetch_and_is_not_remembered_as_a_verdict(
    monkeypatch, attribute, value
):
    from src import schema_evaluation

    monkeypatch.setattr(schema_evaluation, attribute, value)
    result = _admit()
    assert result.code == "fetch_schema_check_unavailable" and not result.admitted
    with pytest.raises(ArtifactError) as exc:
        admission.require_admitted(
            _fetches(),
            switch_on=True,
            allowlist=("github/search_issues",),
            sources_repo=_Sources(SOURCE),
            tools_repo=_Tools(TOOL),
        )
    assert exc.value.code == "fetch_schema_check_unavailable" and exc.value.status == 503
    monkeypatch.undo()
    assert _admit().admitted


@pytest.mark.parametrize(
    ("schema", "code"),
    [
        (None, "fetch_tool_schema_unavailable"),
        ("{not json", "fetch_tool_schema_unavailable"),
        ({"type": 12}, "fetch_tool_schema_unavailable"),
        (False, "fetch_arguments_invalid"),
        (True, None),
        ({}, None),
        ({"$schema": "https://invalid.example/schema", "type": "object"}, "fetch_tool_schema_unavailable"),
        ({"$schema": 5, "type": "object"}, "fetch_tool_schema_unavailable"),
        ({**SCHEMA, "$schema": "http://json-schema.org/draft-07/schema#"}, None),
        ({**SCHEMA, "$schema": "https://json-schema.org/draft/2020-12/schema"}, None),
    ],
)
def test_the_schema_check_fails_closed_and_honours_boolean_schemas(schema, code):
    result = _admit(tool={**TOOL, "input_schema": schema})
    assert result.code == code
    assert result.admitted is (code is None)


def test_an_unexpected_failure_building_the_sample_arguments_is_a_refusal_not_a_crash(monkeypatch):
    def broken(fetch, day=None):
        raise TypeError("boom")

    monkeypatch.setattr(admission, "first_page_arguments", broken)
    result = _admit()
    assert result.code == "fetch_arguments_invalid" and "boom" not in str(result.message)


def test_publishing_refuses_with_the_first_refusal_and_lists_every_refused_fetch(monkeypatch):
    monkeypatch.setattr(admission, "enabled", lambda: True)
    monkeypatch.setattr(admission, "allowed_tools", lambda: frozenset())
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: _Sources(SOURCE), raising=False)
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: _Tools(TOOL), raising=False)
    bundle = {**BUNDLE, "fetches": [FETCH, {**FETCH, "name": "more"}]}
    with pytest.raises(ArtifactError) as exc:
        validate_manifest(bundle, remote_allowed=False, catalog=[], fetch_gate=admission.PUBLISH_GATE)
    assert exc.value.code == "fetch_tool_not_allowed" and exc.value.status == 422
    assert [f["name"] for f in exc.value.extra["findings"]] == ["issues", "more"]
    monkeypatch.setattr(admission, "allowed_tools", lambda: frozenset({"github/search_issues"}))
    manifest = validate_manifest(bundle, remote_allowed=False, catalog=[], fetch_gate=admission.PUBLISH_GATE)
    assert manifest.fetch_names == ["issues", "more"]


def test_publishing_fetches_with_the_switch_off_is_fetches_disabled(monkeypatch):
    monkeypatch.setattr(admission, "enabled", lambda: False)
    with pytest.raises(ArtifactError) as exc:
        validate_manifest(BUNDLE, remote_allowed=False, catalog=[], fetch_gate=admission.PUBLISH_GATE)
    assert exc.value.code == "fetches_disabled" and exc.value.status == 422


def test_viewer_mode_is_required_for_a_manifest_with_fetches():
    manifest = parse_manifest(BUNDLE)
    with pytest.raises(ArtifactError) as exc:
        admission.require_viewer_mode("shared", manifest)
    assert exc.value.code == "fetch_needs_viewer_mode" and exc.value.status == 409
    admission.require_viewer_mode("viewer", manifest)
    admission.require_viewer_mode("none", manifest)
    admission.require_viewer_mode("shared", parse_manifest([{"name": "n", "sql": "SELECT 1"}]))


def test_the_owner_only_chat_pin_exemption_never_covers_a_version_with_fetches(monkeypatch):
    from src.artifacts import owner_only_data

    sql = "SELECT count(*) AS n FROM issues"
    pinned = {"schema": 1, "queries": [{"name": "value", "sql": sql, "max_rows": 1}]}
    stored: dict[str, bytes] = {}
    monkeypatch.setattr(
        "src.artifacts.store.artifacts_object_store", lambda: SimpleNamespace(get_bytes=stored.get), raising=False
    )
    key = owner_only_data.query_key_of(sql)
    stored["plain"] = json.dumps(pinned).encode()
    assert owner_only_data._version_runs_only_the_pinned_query({"queries_key": "plain"}, key)
    stored["fetches"] = json.dumps({**pinned, "fetches": [FETCH]}).encode()
    assert not owner_only_data._version_runs_only_the_pinned_query({"queries_key": "fetches"}, key)
    over = {"schema": 1, "queries": [{"name": "value", "sql": sql, "max_rows": 1, "over": "fetches"}]}
    stored["over"] = json.dumps(over).encode()
    assert not owner_only_data._version_runs_only_the_pinned_query({"queries_key": "over"}, key)


def _counted_child(monkeypatch):
    from src import schema_evaluation

    calls = []

    def child(*args, **kwargs):
        calls.append(1)
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", child)
    return calls


def test_a_schema_check_is_reused_for_a_day_and_redone_when_the_schema_changes(monkeypatch):
    from cachetools import TTLCache

    now = [0.0]
    monkeypatch.setattr(
        admission,
        "_verdicts",
        TTLCache(maxsize=admission.VERDICT_CACHE_SIZE, ttl=admission.VERDICT_TTL_S, timer=lambda: now[0]),
    )
    calls = _counted_child(monkeypatch)

    assert _admit().schema_checked
    now[0] = 23 * 3600
    assert _admit().schema_checked
    assert len(calls) == 1

    assert _admit(tool={**TOOL, "input_schema": {**SCHEMA, "title": "changed"}}).schema_checked
    assert len(calls) == 2

    now[0] = 25 * 3600
    assert _admit().schema_checked
    assert len(calls) == 3


def test_a_requests_missing_schema_checks_run_together_on_the_bounded_pool(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from src import schema_evaluation
    from tests._wait import wait_until

    lock = threading.Lock()
    release = threading.Event()
    running = peak = 0

    held: list[int] = []

    def child(*args, **kwargs):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
            held.append(schema_evaluation._evaluations_held)
        release.wait(10)
        with lock:
            running -= 1
        return {"verdict": "ok", "message": ""}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", child)
    workers = schema_evaluation._EVALUATION_WORKERS
    checks = [
        ({"q": "x"}, {**SCHEMA, "title": f"schema {n}"}, ())
        for n in range(schema_evaluation._EVALUATION_ADMISSION_LIMIT + 4)
    ]
    with ThreadPoolExecutor(max_workers=1) as caller:
        done = caller.submit(admission.prefetch_verdicts, checks)
        try:
            wait_until(lambda: running == workers)
        finally:
            release.set()
        assert done.result(timeout=10) == len(checks)
    assert peak == workers
    assert max(held) <= workers
    calls = _counted_child(monkeypatch)
    for arguments, schema, ignored in checks:
        assert admission._verdict(arguments, schema, ignored).kind == "ok"
    assert calls == []


@pytest.mark.parametrize(
    "unfit",
    [
        pytest.param({"source": {**SOURCE, "scope": "shared"}}, id="shared_source"),
        pytest.param({"tool": {**TOOL, "mutating": True}}, id="mutating_tool"),
        pytest.param({"tool": {**TOOL, "enabled": False}}, id="disabled_tool"),
    ],
)
def test_an_ineligible_input_tool_is_never_queued_for_a_schema_check(monkeypatch, unfit):
    from src import refresh_auth_cache
    from src.artifacts import mcp_fetch
    from src.semantic import certified_query_inputs

    source = unfit.get("source", SOURCE)
    tool = unfit.get("tool", TOOL)
    monkeypatch.setattr(refresh_auth_cache, "mcp_source_by_name", lambda repo, name: source)
    monkeypatch.setattr(mcp_fetch, "passthrough_tool", lambda src, name: tool if tool.get("enabled", True) else None)
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: object())
    query = {
        "inputs": [
            {
                "name": "issues",
                "source": "github",
                "tool": "search_issues",
                "arguments": {"q": "is:open"},
                "rows_path": "items",
                "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
            }
        ]
    }
    assert certified_query_inputs.schema_checks(query, [], {}) == []
    monkeypatch.setattr(refresh_auth_cache, "mcp_source_by_name", lambda repo, name: SOURCE)
    monkeypatch.setattr(mcp_fetch, "passthrough_tool", lambda src, name: TOOL)
    assert len(certified_query_inputs.schema_checks(query, [], {})) == 1


def test_a_timed_out_schema_check_is_reused_for_a_minute_and_a_real_mismatch_for_a_day(monkeypatch):
    from cachetools import TTLCache

    from src import schema_evaluation
    from src._subprocess_runner import SubprocessJobError

    now = [0.0]
    monkeypatch.setattr(
        admission,
        "_timeouts",
        TTLCache(maxsize=admission.VERDICT_CACHE_SIZE, ttl=admission.TIMEOUT_TTL_S, timer=lambda: now[0]),
    )
    calls = []

    def starved(*args, **kwargs):
        calls.append("timeout")
        raise SubprocessJobError("timed out", exit_code=None, stderr="")

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", starved)
    assert admission.prefetch_verdicts([({"q": "x"}, SCHEMA, ())]) == 1
    assert admission._verdict({"q": "x"}, SCHEMA).kind == "unevaluable"
    assert calls == ["timeout"]

    def mismatch(*args, **kwargs):
        calls.append("mismatch")
        return {"verdict": "mismatch", "message": "q is not a string"}

    monkeypatch.setattr(schema_evaluation, "run_subprocess_job", mismatch)
    now[0] = admission.TIMEOUT_TTL_S + 1
    assert admission._verdict({"q": "x"}, SCHEMA).kind == "mismatch"
    now[0] += 10 * admission.TIMEOUT_TTL_S
    assert admission._verdict({"q": "x"}, SCHEMA).kind == "mismatch"
    assert calls == ["timeout", "mismatch"]
