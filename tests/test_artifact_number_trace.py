from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.number_trace import BindingInvalid, CellBinding, answer, locate, parse_binding, resolve

UNVERIFIED = {"status": "unverified", "reason": None}


class _Manifest:
    names = frozenset({"revenue"})


class _Live:
    def __init__(self, mode_rows):
        self.snapshot_rows = mode_rows
        self.viewer_results: dict[str, dict] = {}

    def manifest(self, artifact):
        return _Manifest()

    def snapshot(self, artifact, name, *, viewer=None):
        return self.snapshot_rows

    def viewer_inspection_gate(self, artifact, user, http_request=None):
        return None

    def get_viewer_result(self, artifact, result_id, user, *, http_request=None):
        found = self.viewer_results.get(result_id)
        if found is None:
            raise ArtifactError("result_unavailable", 404, "no such result")
        return found


class _Runs:
    def __init__(self, results):
        self.results = results

    def action_result(self, artifact, result_id, reader, *, disclosed_to):
        return self.results.get(result_id)


def _run(result_id, value):
    return {
        "state": "ready",
        "query": "revenue",
        "columns": ["value"],
        "rows": [[value]],
        "result_id": result_id,
        "verification": UNVERIFIED,
    }


@pytest.fixture
def world(monkeypatch):
    state = {
        "live": _Live({"columns": ["value"], "rows": [[5]], "result_id": "s1", "verification": UNVERIFIED}),
        "runs": _Runs({"r1": _run("r1", 7), "r2": _run("r2", 9)}),
        "audience": None,
    }

    def _audience(artifact, *, reader, status_code=409):
        if state["audience"] is not None:
            raise ArtifactError(state["audience"], status_code, "not open to you")

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: state["live"])
    monkeypatch.setattr("src.artifacts.filtered_runs.filtered_runs", lambda: state["runs"])
    monkeypatch.setattr("src.artifacts.audience.require_audience", _audience)
    return state


def _cell(**over):
    base = {"query": "revenue", "field": "value", "source": "component"}
    base.update(over)
    return CellBinding(**base)


def test_r3_key_matches_only_the_key_column():
    columns = ["customer_id", "revenue"]
    rows = [["7", 42], ["42", 10]]
    keyed = _cell(field="revenue", key_field="customer_id", key="42")
    assert locate(columns, rows, False, keyed) == ("resolved", None, 10)
    assert locate(columns, [[42, 5], [7, 42]], False, _cell(field="revenue", key_field="customer_id", key=42)) == (
        "resolved",
        None,
        5,
    )
    assert locate(["value"], [[5]], False, _cell()) == ("resolved", None, 5)
    assert locate(columns, rows, False, _cell(field="revenue")) == ("ambiguous", "several_rows_without_key", None)
    assert locate(columns, rows, False, _cell(field="revenue", key="42")) == (
        "ambiguous",
        "key_without_key_field",
        None,
    )
    assert locate(columns, [*rows, ["42", 3]], False, keyed)[0] == "ambiguous"
    assert locate(columns, [["7", 42]], True, keyed) == ("incomplete", "result_truncated", None)
    assert locate(columns, [["7", 42]], False, keyed) == ("not_found", "key_not_in_result", None)


def test_r5_only_the_server_value_verifies_what_the_screen_shows():
    assert answer(_cell(text="999"), "resolved", None, 120)["verdict"] == "mismatch"
    assert answer(_cell(text="120"), "resolved", None, 120)["verdict"] == "verified"
    assert answer(_cell(text="12.3%", format="percent"), "resolved", None, 0.1234)["verdict"] == "verified"
    assert answer(_cell(text="1 234,57", format="number"), "resolved", None, 1234.567)["verdict"] == "verified"
    assert answer(_cell(text="€1,234.50", format="currency"), "resolved", None, 1234.5)["verdict"] == "verified"
    assert answer(_cell(text="1,234", format="number"), "resolved", None, 1234)["verdict"] == "verified"
    assert answer(_cell(text="1,235", format="number"), "resolved", None, 1234)["verdict"] == "mismatch"
    assert answer(_cell(text="EU", format="text"), "resolved", None, "EU")["verdict"] == "verified"
    refused = answer(_cell(text="120"), "refused", "withheld")
    assert refused["verdict"] == "unverified" and "value" not in refused


def test_a_browser_descriptor_is_typed_and_capped():
    parsed = parse_binding({"query": "revenue", "field": "value", "key_field": "id", "key": 42, "source": "component"})
    assert (parsed.key, parsed.result, parsed.format) == (42, None, None)
    for bad in (
        {"query": "revenue", "field": "value", "key": float("nan")},
        {"query": "revenue", "field": "value", "value": 5},
        {"query": "revenue", "field": "value", "result": "not an id"},
        {"query": "revenue", "field": "value", "source": "static", "result": "r1"},
        {"query": "revenue", "field": "value", "format": "regex"},
        {"query": "revenue"},
    ):
        with pytest.raises(BindingInvalid):
            parse_binding(bad)


def test_r2_two_cards_of_one_query_resolve_their_own_result(world):
    artifact = {"id": "a1", "data_mode": "shared"}
    answers = resolve(
        artifact,
        [
            _cell(result="r1", text="7"),
            _cell(result="r2", text="9"),
            _cell(result="s1", text="5"),
            _cell(text="5"),
            _cell(result="gone", text="5"),
            _cell(source="static", text="5"),
        ],
        {"id": "u1"},
    )
    assert [(a["state"], a.get("value"), a["verdict"]) for a in answers] == [
        ("resolved", 7, "verified"),
        ("resolved", 9, "verified"),
        ("resolved", 5, "verified"),
        ("resolved", 5, "verified"),
        ("expired", None, "unverified"),
        ("not_found", None, "unverified"),
    ]


def test_r4_revoked_access_after_render_leaves_no_raw_value(world):
    viewer_artifact = {"id": "a1", "data_mode": "viewer"}
    world["live"].viewer_results["v1"] = {**_run("v1", 7)}
    before = resolve(viewer_artifact, [_cell(result="v1", text="7")], {"id": "u1"})[0]
    assert (before["state"], before["value"]) == ("resolved", 7)
    world["live"].viewer_results["v1"] = {"result_id": "v1", "query": "revenue", "state": "withheld", "reason": "x"}
    after = resolve(viewer_artifact, [_cell(result="v1", text="7")], {"id": "u1"})[0]
    assert after["state"] == "refused" and "value" not in after

    world["audience"] = "audience_exceeded"
    shared = resolve({"id": "a1", "data_mode": "shared"}, [_cell(result="r1", text="7")], {"id": "u1"})[0]
    assert (shared["state"], shared["reason"]) == ("refused", "audience_exceeded")
    assert "value" not in shared
