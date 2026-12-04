from __future__ import annotations

from datetime import UTC, datetime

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
        self.gated_versions: list = []

    def manifest(self, artifact):
        return _Manifest()

    def snapshot(self, artifact, name, *, viewer=None):
        return self.snapshot_rows

    def viewer_inspection_gate(self, artifact, user, http_request=None, rendered_version=None):
        self.gated_versions.append(rendered_version)
        return None

    def get_viewer_result(self, artifact, result_id, user, *, http_request=None, rendered_version=None):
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
    return {"state": "ready", "query": "revenue", "columns": ["value"], "rows": [[value]], "result_id": result_id}


@pytest.fixture
def world(monkeypatch):
    snapshot = {
        "columns": ["value"],
        "rows": [[5]],
        "result_id": "s1",
        "refreshed_at": "2026-12-02T08:00:00+00:00",
        "verification": UNVERIFIED,
    }
    state = {
        "live": _Live(snapshot),
        "runs": _Runs({"r1": _run("r1", 7), "r2": _run("r2", 9)}),
        "audience": None,
    }

    def _audience(artifact, *, reader, status_code=409):
        if state["audience"] is not None:
            raise ArtifactError(state["audience"], status_code, "not open to you")

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: state["live"])
    monkeypatch.setattr("src.artifacts.filtered_runs.filtered_runs", lambda consumer: state["runs"])
    monkeypatch.setattr("src.artifacts.audience.require_audience", _audience)
    return state


def _cell(**over):
    base = {"query": "revenue", "field": "value", "source": "component"}
    base.update(over)
    return CellBinding(**base)


def test_r3_a_typed_key_matches_only_its_own_type_in_the_key_column():
    columns = ["customer_id", "revenue"]
    keyed = _cell(field="revenue", key_field="customer_id", key="42")
    assert locate(columns, [["7", 42], ["42", 10]], False, keyed) == ("resolved", None, 10)
    assert locate(columns, [["42", 1], [42, 2]], False, keyed) == ("resolved", None, 1)
    assert locate(columns, [[42, 2]], False, keyed) == ("not_found", "key_not_in_result", None)
    by_number = _cell(field="revenue", key_field="customer_id", key=42)
    assert locate(columns, [["42", 1], [42, 2]], False, by_number) == ("resolved", None, 2)
    blank = _cell(field="revenue", key_field="customer_id", key="")
    assert locate(columns, [["", 10], [None, 20]], False, blank) == ("resolved", None, 10)
    assert locate(columns, [["", 10], [None, 20]], False, _cell(field="revenue", key_field="customer_id")) == (
        "resolved",
        None,
        20,
    )
    assert locate(["value"], [[5]], False, _cell()) == ("resolved", None, 5)
    assert locate(["value"], [[10], [20]], False, _cell(result="r1", row=1)) == ("resolved", None, 20)
    assert locate(["value"], [[10], [20]], False, _cell(row=1))[0] == "ambiguous"
    assert locate(columns, [["7", 1], ["8", 2]], False, _cell(field="revenue"))[0] == "ambiguous"
    assert locate(columns, [["7", 42]], True, keyed) == ("incomplete", "result_truncated", None)


@pytest.mark.parametrize(
    ("text", "raw", "fmt", "separators", "verdict"),
    [
        ("120", 120, "number", ",.", "verified"),
        ("1,234.57", 1234.567, "number", ",.", "verified"),
        ("12.3%", 0.1234, "percent", ",.", "verified"),
        ("-€1,234.50", -1234.5, "currency", ",.", "verified"),
        ("1 234,57", 1234.567, "number", " ,", "verified"),
        ("1,234 kg", 1234, "number", ",.", "verified"),
        ("(empty)", None, "number", ",.", "verified"),
        ("12,500", 12.5, "number", ",.", "mismatch"),
        ("1,235", 1.2345, "number", ",.", "mismatch"),
        ("120e9", 120, "number", ",.", "mismatch"),
        ("120 or 999", 120, "number", ",.", "mismatch"),
        ("12.3", 0.1234, "percent", ",.", "mismatch"),
        ("(120)", -120, "currency", ",.", "verified"),
        ("(120)", 120, "currency", ",.", "mismatch"),
        ("(120", -120, "number", ",.", "mismatch"),
        ("1,000,000,001", 1000000000, "number", ",.", "mismatch"),
        ("120 kg CO2e", 120, "number", ",.", "verified"),
        ("CO2e 120", 120, "number", ",.", "verified"),
        ("121 kg CO2e", 120, "number", ",.", "mismatch"),
        ("USD120.50", "120.50", "currency", ",.", "verified"),
        ("USD120.50", "0.50", "currency", ",.", "mismatch"),
        ("USD120", 120, "currency", ",.", "verified"),
        ("120 x2", 120, "number", ",.", "mismatch"),
        ("CO2e", 2, "number", ",.", "mismatch"),
        ("1.00", "1.005", "number", ",.", "mismatch"),
        ("-1,234,567,890,123,456,789,012,345,678.90", "-1234567890123456789012345679.00", "number", ",.", "mismatch"),
        ("-1,234,567,890,123,456,789,012,345,678.90", "-1234567890123456789012345678.90", "number", ",.", "verified"),
        ("1,000,000,000,000,000,000,000,000,000,000", 1e30, "number", ",.", "verified"),
        ("9,007,199,254,740,992", "9007199254740993", "number", ",.", "mismatch"),
        ("1,234,567,890,123,456,789,012,345,678.90", "1234567890123456789012345678.90", "number", ",.", "verified"),
        (".5", 0.5, "number", ",.", "verified"),
        (".5", 5, "number", ",.", "mismatch"),
        ("\u0661\u066c\u0662\u0660\u0660", 1200, "number", "\u066c\u066b", "verified"),
        ("120 (kg)", 120, "number", ",.", "verified"),
        ("(USD) 120", 120, "currency", ",.", "verified"),
        ("($120.00)", -120, "currency", ",.", "verified"),
        ("1,200", "1200", "number", ",.", "verified"),
        ("12.3%", "0.123", "percent", ",.", "verified"),
        ("120%", 120, "number", ",.", "mismatch"),
    ],
)
def test_number_text_must_parse_completely_in_the_page_locale(text, raw, fmt, separators, verdict):
    assert answer(_cell(text=text, format=fmt, separators=separators), "resolved", None, raw)["verdict"] == verdict


def test_a_browser_descriptor_is_typed_and_capped():
    parsed = parse_binding({"query": "revenue", "field": "value", "key_field": "id", "key": "", "source": "component"})
    assert (parsed.key, parsed.result, parsed.separators) == ("", None, ",.")
    for bad in (
        {"query": "revenue", "field": "value", "key": float("nan")},
        {"query": "revenue", "field": "value", "value": 5},
        {"query": "revenue", "field": "value", "result": "not an id"},
        {"query": "revenue", "field": "value", "source": "static", "result": "r1"},
        {"query": "revenue", "field": "value", "source": []},
        {"query": "revenue", "field": "value", "format": []},
        {"query": "revenue", "field": "value", "separators": ".."},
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


def test_a_binding_without_a_result_is_expired_once_the_snapshot_was_refreshed_after_the_render(world):
    before = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
    after = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    artifact = {"id": "a1", "data_mode": "shared"}
    assert resolve(artifact, [_cell(text="5")], {"id": "u1"}, observed_at=before)[0]["state"] == "expired"
    assert resolve(artifact, [_cell(text="5")], {"id": "u1"}, observed_at=after)[0]["state"] == "resolved"


def test_r4_revoked_access_after_render_leaves_no_raw_value(world):
    viewer_artifact = {"id": "a1", "data_mode": "viewer"}
    world["live"].viewer_results["v1"] = _run("v1", 7)
    before = resolve(viewer_artifact, [_cell(result="v1", text="7")], {"id": "u1"}, version=3)[0]
    assert (before["state"], before["value"]) == ("resolved", 7)
    assert world["live"].gated_versions == [3]
    world["live"].viewer_results["v1"] = {"result_id": "v1", "query": "revenue", "state": "withheld", "reason": "x"}
    after = resolve(viewer_artifact, [_cell(result="v1", text="7")], {"id": "u1"})[0]
    assert after["state"] == "refused" and "value" not in after

    world["audience"] = "audience_exceeded"
    shared = resolve({"id": "a1", "data_mode": "shared"}, [_cell(result="r1", text="7")], {"id": "u1"})[0]
    assert (shared["state"], shared["reason"]) == ("refused", "audience_exceeded")
    assert "value" not in shared


def test_an_unverifiable_cell_keeps_its_value_but_is_never_verified():
    styled = answer(_cell(text="120", format="number", unverifiable="styled_content"), "resolved", None, 120)
    assert (styled["value"], styled["verdict"], styled["reason"]) == (120, "unverified", "styled_content")
