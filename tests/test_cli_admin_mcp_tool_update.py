from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

SCHEMA = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


def _update(args, detail=None):
    sent: list[tuple[str, dict]] = []
    detail = {"tool_id": "src_1.docs", "admin_read_only": False} if detail is None else detail

    def fake_put(path, json=None, **kwargs):
        sent.append((path, json))
        return _resp(200, {"tool_id": "src_1.docs"})

    with (
        patch("cli.commands.admin_mcp.api_put", side_effect=fake_put),
        patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, detail)),
    ):
        result = runner.invoke(app, ["admin", "mcp", "tool", "update", "src_1.docs", *args])
    return result, sent


def test_no_mutating_sends_exactly_the_one_field():
    result, sent = _update(["--no-mutating"])
    assert result.exit_code == 0, result.output
    assert sent == [("/api/admin/mcp-tools/src_1.docs", {"mutating": False})]


def test_mutating_sends_true():
    result, sent = _update(["--mutating"])
    assert result.exit_code == 0, result.output
    assert sent[0][1] == {"mutating": True}


def test_description_and_schema_are_sent_together(tmp_path):
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(SCHEMA), encoding="utf-8")
    result, sent = _update(["--description", "Search docs", "--input-schema", f"@{path}"])
    assert result.exit_code == 0, result.output
    assert sent[0][1] == {"description": "Search docs", "input_schema": SCHEMA}


def test_description_file_is_read(tmp_path):
    path = tmp_path / "desc.txt"
    path.write_text("From a file", encoding="utf-8")
    result, sent = _update(["--description-file", str(path)])
    assert result.exit_code == 0, result.output
    assert sent[0][1] == {"description": "From a file"}


def test_both_description_sources_are_refused(tmp_path):
    path = tmp_path / "desc.txt"
    path.write_text("x", encoding="utf-8")
    result, sent = _update(["--description", "a", "--description-file", str(path)])
    assert result.exit_code == 2
    assert sent == []


def test_malformed_schema_is_refused_before_any_request():
    result, sent = _update(["--input-schema", '{"required": 5}'])
    assert result.exit_code == 2
    assert sent == []


def test_nothing_to_update_is_refused():
    result, sent = _update([])
    assert result.exit_code == 2
    assert sent == []


def test_api_error_exits_nonzero():
    with patch("cli.commands.admin_mcp.api_put", return_value=_resp(404, {"detail": "mcp_tool_not_found"}, "nope")):
        result = runner.invoke(app, ["admin", "mcp", "tool", "update", "missing", "--no-mutating"])
    assert result.exit_code != 0


def test_enabled_sends_true():
    result, sent = _update(["--enabled"])
    assert result.exit_code == 0, result.output
    assert sent[0][1] == {"enabled": True}


def test_disabled_sends_false():
    result, sent = _update(["--disabled"])
    assert result.exit_code == 0, result.output
    assert sent[0][1] == {"enabled": False}


def test_enabled_is_omitted_when_not_given():
    result, sent = _update(["--no-mutating"])
    assert result.exit_code == 0, result.output
    assert "enabled" not in sent[0][1]


@pytest.mark.parametrize("flag,mark", [("--read-only", True), ("--no-read-only", False)])
def test_read_only_flag_pair_sends_only_the_mark(flag, mark):
    result, sent = _update([flag])
    assert result.exit_code == 0, result.output
    assert sent == [("/api/admin/mcp-tools/src_1.docs", {"admin_read_only": mark})]


@pytest.mark.parametrize("args", [["--no-read-only"], ["--read-only", "--no-mutating"]])
def test_read_only_flags_change_nothing_on_a_server_without_the_mark(args):
    result, sent = _update(args, detail={"tool_id": "src_1.docs", "mutating": False})
    assert result.exit_code == 1
    assert sent == []
    assert "does not support --read-only/--no-read-only" in result.output


def test_tool_list_shows_the_read_only_mark():
    rows = [
        {"tool_id": "src_1.search", "source_id": "src_1", "enabled": False, "admin_read_only": True},
        {"tool_id": "src_1.write", "source_id": "src_1", "enabled": True, "admin_read_only": False},
    ]
    with patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, rows)):
        table = runner.invoke(app, ["admin", "mcp", "tool", "list"], env={"COLUMNS": "200"})
        raw = runner.invoke(app, ["admin", "mcp", "tool", "list", "--json"])
    assert table.exit_code == 0, table.output
    lines = {line.split("│")[1].strip(): line for line in table.output.splitlines() if line.count("│") >= 4}
    assert lines["src_1.search"].rstrip(" │").endswith("yes")
    assert lines["src_1.write"].rstrip(" │").endswith("no")
    assert [r["admin_read_only"] for r in json.loads(raw.output)] == [True, False]
