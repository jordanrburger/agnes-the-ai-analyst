from __future__ import annotations

import json

from typer.testing import CliRunner

from cli.commands import artifact_sheet

_STATE = {
    "revision": 4,
    "generation": 2,
    "base_version": 1,
    "engine_version": "0.9.1",
    "tabs": [{"name": "Budget", "rows": 7, "cols": 4}, {"name": "Notes", "rows": 1, "cols": 1}],
    "cell_count": 20,
    "latest_version": 1,
    "published_revision": None,
}


class _Response:
    def __init__(self, body: dict, status_code: int = 200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


def _fake(monkeypatch, *, post_status: int = 200, post_body: dict | None = None):
    calls: list[tuple[str, str, dict]] = []

    def get(url, **kwargs):
        calls.append(("GET", url, kwargs))
        if url.endswith("/sheet/range"):
            return _Response(
                {
                    "sheet": kwargs["params"]["sheet"],
                    "range": kwargs["params"]["range"],
                    "rows": [
                        [{"value": 10, "formatted": "10", "formula": None}, {"value": "x", "formatted": "x"}],
                        [{"value": 30, "formatted": "30.00", "formula": "=B2*3"}, None],
                    ],
                    "revision": 4,
                    "generation": 2,
                }
            )
        return _Response(_STATE)

    def post(url, **kwargs):
        calls.append(("POST", url, kwargs))
        body = post_body or {
            "revision": 5,
            "generation": 2,
            "changed": [{"sheet": "Budget", "cell": "B7", "value": 60, "formula": "=SUM(B2:B6)"}],
            "changed_truncated": False,
        }
        return _Response(body, post_status)

    monkeypatch.setattr("cli.commands.artifact._resolve_ref", lambda ctx, value: value)
    monkeypatch.setattr(artifact_sheet, "api_get", get)
    monkeypatch.setattr(artifact_sheet, "api_post", post)
    return calls


def _posts(calls):
    return [kwargs["json"] for method, _, kwargs in calls if method == "POST"]


def test_read_resolves_a_tab_position_and_prints_an_aligned_table(monkeypatch):
    calls = _fake(monkeypatch)
    result = CliRunner().invoke(artifact_sheet.sheet_app, ["read", "art1", "--range", "B2:C3", "--sheet", "1"])
    assert result.exit_code == 0, result.output
    range_call = next(kwargs for method, url, kwargs in calls if url.endswith("/sheet/range"))
    assert range_call["params"] == {"sheet": "Budget", "range": "B2:C3"}
    lines = result.output.splitlines()
    assert ["B", "C"] in [line.split() for line in lines]
    assert any(line.split() == ["2", "10", "x"] for line in lines)
    assert any(line.split() == ["3", "30.00"] for line in lines)
    assert "source: server" in result.output

    formulas = CliRunner().invoke(artifact_sheet.sheet_app, ["read", "art1", "--range", "B2:C3", "--formulas"])
    assert any(line.split() == ["3", "=B2*3"] for line in formulas.output.splitlines()), formulas.output


def test_write_sends_one_mutation_against_the_current_revision(monkeypatch):
    calls = _fake(monkeypatch)
    result = CliRunner().invoke(
        artifact_sheet.sheet_app, ["write", "art1", "--cell", "B7==SUM(B2:B6)", "--cell", "Notes!A1=done"]
    )
    assert result.exit_code == 0, result.output
    sent = _posts(calls)
    assert len(sent) == 1
    body = sent[0]
    assert set(body) == {"base_revision", "generation", "mutation_id", "cells"}
    assert (body["base_revision"], body["generation"]) == (4, 2)
    assert body["cells"] == [
        {"sheet": "Budget", "cell": "B7", "input": "=SUM(B2:B6)"},
        {"sheet": "Notes", "cell": "A1", "input": "done"},
    ]
    assert body["mutation_id"] and f"idempotency key: {body['mutation_id']}" in result.output
    assert "Saved revision 5." in result.output
    assert "Budget!B7  60  =SUM(B2:B6)" in result.output

    retried = _fake(monkeypatch)
    again = CliRunner().invoke(
        artifact_sheet.sheet_app,
        [
            "write",
            "art1",
            "--cell",
            "B7=1",
            "--base-revision",
            "3",
            "--generation",
            "1",
            "--idempotency-key",
            body["mutation_id"],
        ],
    )
    assert again.exit_code == 0, again.output
    assert _posts(retried)[0]["mutation_id"] == body["mutation_id"]
    assert (_posts(retried)[0]["base_revision"], _posts(retried)[0]["generation"]) == (3, 1)

    unkeyed = _fake(monkeypatch)
    refused = CliRunner().invoke(
        artifact_sheet.sheet_app, ["write", "art1", "--cell", "B7=1", "--idempotency-key", "k1"]
    )
    assert refused.exit_code != 0 and _posts(unkeyed) == []


def test_a_stale_write_is_refused_with_the_current_revision_and_a_non_zero_exit(monkeypatch):
    calls = _fake(
        monkeypatch,
        post_status=409,
        post_body={"detail": {"error": "stale_revision", "message": "stale", "revision": 9, "generation": 2}},
    )
    result = CliRunner().invoke(artifact_sheet.sheet_app, ["write", "art1", "--cell", "B7=1", "--base-revision", "4"])
    assert result.exit_code == 1
    assert "revision 9" in result.output
    assert "agnes artifact sheet read art1" in result.output
    assert len(_posts(calls)) == 1


def test_write_reads_cells_from_stdin_and_refuses_an_empty_or_mixed_input(monkeypatch):
    calls = _fake(monkeypatch)
    cells = [{"sheet": "Notes", "cell": "A1", "input": "=1+1"}, {"cell": "B2", "input": ""}]
    result = CliRunner().invoke(
        artifact_sheet.sheet_app, ["write", "art1", "--from-json", "-"], input=json.dumps(cells)
    )
    assert result.exit_code == 0, result.output
    assert _posts(calls)[0]["cells"] == [
        {"sheet": "Notes", "cell": "A1", "input": "=1+1"},
        {"sheet": "Budget", "cell": "B2", "input": ""},
    ]

    refused = _fake(monkeypatch)
    empty = CliRunner().invoke(artifact_sheet.sheet_app, ["write", "art1", "--from-json", "-"], input="[]")
    assert empty.exit_code != 0
    both = CliRunner().invoke(
        artifact_sheet.sheet_app, ["write", "art1", "--from-json", "-", "--cell", "A1=1"], input=json.dumps(cells)
    )
    assert both.exit_code != 0
    assert _posts(refused) == []


def test_publish_refused_for_a_newer_version_points_at_rebase(monkeypatch):
    _fake(
        monkeypatch,
        post_status=409,
        post_body={"detail": {"error": "base_not_head", "message": "newer", "latest_version": 3}},
    )
    result = CliRunner().invoke(artifact_sheet.sheet_app, ["publish", "art1"])
    assert result.exit_code == 1
    assert "v3" in result.output and "agnes artifact sheet rebase art1" in result.output


def test_a_tab_named_like_a_number_is_matched_by_its_name_first(monkeypatch):
    monkeypatch.setitem(
        _STATE, "tabs", [{"name": "Data", "rows": 1, "cols": 1}, {"name": "2024"}, {"name": "1", "rows": 1, "cols": 1}]
    )
    calls = _fake(monkeypatch)
    for given, sent in (("1", "1"), ("2", "2024"), ("2024", "2024"), ("Data", "Data")):
        result = CliRunner().invoke(artifact_sheet.sheet_app, ["read", "art1", "--range", "A1", "--sheet", given])
        assert result.exit_code == 0, result.output
        assert [kwargs["params"]["sheet"] for _, url, kwargs in calls if url.endswith("/sheet/range")][-1] == sent


def test_publish_sends_and_prints_the_revision_and_generation_a_retry_reuses(monkeypatch):
    calls = _fake(monkeypatch, post_body={"version": 3, "reader_visible": True})
    result = CliRunner().invoke(artifact_sheet.sheet_app, ["publish", "art1", "--revision", "3", "--generation", "1"])
    assert result.exit_code == 0, result.output
    assert _posts(calls) == [{"expected_revision": 3, "generation": 1}]
    assert [method for method, _, _ in calls] == ["POST"]
    assert "--revision 3 --generation 1" in result.output
    assert "Published version 3 from revision 3, generation 1." in result.output
