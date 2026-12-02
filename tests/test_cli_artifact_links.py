from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    return resp


@pytest.fixture(autouse=True)
def _no_share_lookup(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))


FACETS = {
    "status": {"draft": 2, "final": 1, "trashed": 0},
    "topics": [{"topic": "security", "count": 2}],
    "owners": [{"user_id": "u1", "name": "Alice", "count": 3}],
    "agents": [{"agent_id": "a1", "name": "Alice Bot", "count": 1}],
    "made_by_my_agents": 1,
    "my_labels": [{"tag": "board", "count": 1}],
    "total": 3,
}


def test_facets_table_lists_every_group(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, FACETS))
    result = CliRunner().invoke(app, ["artifact", "facets"])
    assert result.exit_code == 0, result.output
    for needle in ("3 artifacts", "draft", "security", "Alice", "Alice Bot", "board"):
        assert needle in result.output
    assert "source: server" in result.output


LIST_PAGE = {"data": [{"id": "a1", "title": "Plan"}], "total": 7, "limit": 1, "offset": 3, "view": "mine"}


def _capture_list(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    def fake_get(path, **kw):
        seen.append(kw.get("params") or {})
        return _resp(200, LIST_PAGE)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    return seen


def test_list_envelope_carries_paging_and_drops_trashed_on_request(monkeypatch):
    seen = _capture_list(monkeypatch)
    args = ["artifact", "list", "--view", "mine", "--limit", "1", "--offset", "3"]
    result = CliRunner().invoke(app, [*args, "--exclude-trashed", "--envelope", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {**LIST_PAGE, "source": "server"}
    assert seen[0]["include_trashed"] is False


def test_list_json_without_envelope_stays_the_bare_array(monkeypatch):
    seen = _capture_list(monkeypatch)
    result = CliRunner().invoke(app, ["artifact", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == LIST_PAGE["data"]
    assert "include_trashed" not in seen[0]


def test_space_curate_unreadable_file_is_a_clean_error(tmp_path):
    bad = tmp_path / "notjson.txt"
    bad.write_text("not json")
    result = CliRunner().invoke(app, ["artifact", "space", "curate", "abc123", "--file", str(bad)])
    assert result.exit_code == 2
    assert isinstance(result.exception, SystemExit)


def test_facets_forwards_the_space_filters(monkeypatch):
    seen: list[dict] = []

    def fake_get(path, **kw):
        seen.append(kw.get("params") or {})
        return _resp(200, FACETS)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "facets", "--space", "S1", "--spaces"])
    assert result.exit_code == 0, result.output
    assert seen[-1] == {"space": "S1", "is_space": True}


def test_list_shows_search_mode_in_footer_and_envelope(monkeypatch):
    page = {**LIST_PAGE, "search_mode": "semantic", "reranked": True, "partial": False}
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, page))
    table = CliRunner().invoke(app, ["artifact", "list", "plan"])
    assert "search: semantic (re-ranked)" in table.output
    assert table.output.index("search: semantic") < table.output.index("source: server")
    envelope = CliRunner().invoke(app, ["artifact", "list", "plan", "--json", "--envelope"])
    payload = json.loads(envelope.output)
    assert payload["search_mode"] == "semantic" and payload["reranked"] is True and payload["partial"] is False


def test_empty_search_still_shows_search_mode(monkeypatch):
    page = {**LIST_PAGE, "data": [], "total": 0, "search_mode": "semantic", "reranked": False, "partial": False}
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, page))
    result = CliRunner().invoke(app, ["artifact", "list", "nothing matches this"])
    assert result.exit_code == 0, result.output
    assert "search: semantic" in result.output


def test_search_adds_brain_pages_under_their_own_heading(monkeypatch):
    brain = {"data": [{"id": "b1", "title": "Payroll · Finance"}], "total": 1}

    def fake_get(path, **kw):
        params = kw.get("params") or {}
        return _resp(200, brain if params.get("origin") == "brain" else LIST_PAGE)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    table = CliRunner().invoke(app, ["artifact", "list", "payroll"])
    assert table.exit_code == 0, table.output
    assert table.output.index("Brain pages (origin: brain") < table.output.index("b1")
    envelope = json.loads(CliRunner().invoke(app, ["artifact", "list", "payroll", "--json", "--envelope"]).output)
    assert envelope["brain_pages"] == [{"id": "b1", "title": "Payroll · Finance", "origin": "brain"}]
    assert [r["id"] for r in envelope["data"]] == ["a1"]
    filtered = json.loads(CliRunner().invoke(app, ["artifact", "list", "payroll", "--tag", "x", "--json"]).output)
    assert [r["id"] for r in filtered] == ["a1"]
