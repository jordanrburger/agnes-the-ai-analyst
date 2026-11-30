"""`agnes admin mcp source register-suggested` and `introspect` honour the
upstream's ``readOnlyHint``.

Found by running docs/agent-recipes/autonomous-coding-agent.md step 2
literally: `register-suggested` registered every tool with ``mutating``
unset (so ``False``) — a GitHub/Linear write such as ``save_comment``, which
the name heuristic does not catch, landed as a READ tool — and it silently
skipped ``create_pull_request`` & co., so the guide's follow-up
``tool grant … --allow-mutating`` had no tool to grant. `introspect`'s
MUTATING column read a ``mutating`` key the endpoint never returns and said
``no`` for everything.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = ""
    return r


_PROPOSALS = [
    # a declared read
    {"name": "get_issue", "suggested_mode": "passthrough", "reason": "has required parameters", "read_only": True},
    # a write the name heuristic misses, declared as a write upstream
    {"name": "save_comment", "suggested_mode": "passthrough", "reason": "has required parameters", "read_only": False},
    # an unannotated tool
    {"name": "search", "suggested_mode": "passthrough", "reason": "has required parameters", "read_only": None},
    # a write-named tool the classifier skips
    {
        "name": "create_pull_request",
        "suggested_mode": "skip",
        "reason": "mutating-named or write-described tool; read-only mode default",
        "read_only": False,
    },
]


def _run(args, existing=None, proposals=None, server_requires_name=False):
    posted: list[dict] = []

    def fake_get(path, **kwargs):
        if path == "/api/admin/mcp-sources/src_1":
            return _resp(200, {"id": "src_1", "name": "lin"})
        if path == "/api/admin/mcp-tools":
            # The listing is scoped to the source it was asked about, as the API does.
            sid = (kwargs.get("params") or {}).get("source_id")
            return _resp(200, [r for r in (existing or []) if sid is None or r.get("source_id", sid) == sid])
        if path == "/api/admin/mcp-sources":
            return _resp(200, [{"id": "src_1", "name": "lin"}])
        raise AssertionError(path)

    def fake_post(path, json=None, **kwargs):
        if path.endswith("/classify"):
            return _resp(200, {"proposals": proposals or _PROPOSALS})
        if server_requires_name and "exposed_name" not in json:
            return _resp(422)
        posted.append(json)
        return _resp(201, {"tool_id": json["tool_id"]})

    with (
        patch("cli.commands.admin_mcp.api_get", side_effect=fake_get),
        patch("cli.commands.admin_mcp.api_post", side_effect=fake_post),
    ):
        result = runner.invoke(app, ["admin", "mcp", "source", "register-suggested", "src_1", *args])
    return result, {p["original_name"]: p for p in posted}


def test_mutating_follows_the_upstream_read_only_hint():
    result, posted = _run([])
    assert result.exit_code == 0, result.output
    assert posted["get_issue"]["mutating"] is False
    assert posted["save_comment"]["mutating"] is True
    # unannotated → mutating, the web builder's rule
    assert posted["search"]["mutating"] is True
    # still skipped without the flag
    assert "create_pull_request" not in posted


def test_include_mutating_registers_write_named_tools_as_mutating_passthrough():
    result, posted = _run(["--include-mutating"])
    assert result.exit_code == 0, result.output
    pr = posted["create_pull_request"]
    assert pr["mode"] == "passthrough" and pr["mutating"] is True
    assert "exposed_name" not in pr and pr["tool_id"] == "src_1__create_pull_request"


def test_an_older_server_that_requires_a_name_gets_one_chat_can_call():
    result, posted = _run([], server_requires_name=True)
    assert result.exit_code == 0, result.output
    assert posted["get_issue"]["exposed_name"] == "lin_get_issue"
    assert "get_issue → lin_get_issue" in result.output, result.output


def test_already_registered_tools_are_left_alone():
    result, posted = _run([], existing=[{"tool_id": "src_1__get_issue"}])
    assert result.exit_code == 0, result.output
    assert "get_issue" not in posted and "save_comment" in posted
    assert "already registered get_issue" in result.output


def test_a_tool_registered_under_another_id_is_left_alone():
    """An older CLI registered under `<source>.<exposed name>`; the web builder,
    the source page and this command now use `<source>__<name>`. Comparing ids
    only never saw the first kind, and registered the same upstream tool twice."""
    result, posted = _run([], existing=[{"tool_id": "src_1.lin.get_issue", "original_name": "get_issue"}])
    assert result.exit_code == 0, result.output
    assert "get_issue" not in posted and "save_comment" in posted, list(posted)
    # It names the row that exists, not an id the command would have derived.
    assert "already registered get_issue (src_1.lin.get_issue)" in result.output, result.output


def test_a_registered_tool_without_an_input_schema_gets_the_upstream_one():
    schema = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}
    proposals = [{**_PROPOSALS[0], "input_schema": schema}, {**_PROPOSALS[1], "input_schema": schema}]
    existing = [
        {"tool_id": "src_1.lin.get_issue", "original_name": "get_issue", "input_schema": None},
        {"tool_id": "src_1__save_comment", "original_name": "save_comment", "input_schema": {"type": "object"}},
    ]
    put = MagicMock(return_value=_resp(200, {}))
    with patch("cli.commands.admin_mcp.api_put", put):
        result, posted = _run([], existing=existing, proposals=proposals)
    assert result.exit_code == 0, result.output
    assert not posted
    put.assert_called_once_with("/api/admin/mcp-tools/src_1.lin.get_issue", json={"input_schema": schema})
    assert "already registered save_comment (src_1__save_comment)" in result.output


def test_a_tool_of_another_source_with_the_same_name_does_not_count():
    """The match is by name, so it is only safe because the listing is scoped to
    this source. A tool named get_issue on ANOTHER source must not stop it here."""
    result, posted = _run(
        [],
        existing=[{"tool_id": "src_2__get_issue", "source_id": "src_2", "original_name": "get_issue"}],
    )
    assert result.exit_code == 0, result.output
    assert "get_issue" in posted, "another source's tool suppressed this one"


def test_introspect_mutating_column_reads_read_only():
    rows = [
        {"name": "get_issue", "description": "read", "input_schema": {}, "read_only": True},
        {"name": "save_comment", "description": "write", "input_schema": {}, "read_only": False},
        {"name": "search", "description": "?", "input_schema": {}, "read_only": None},
    ]
    with (
        patch("cli.commands.admin_mcp.api_get", return_value=_resp(200, [{"id": "src_1", "name": "lin"}])),
        patch("cli.commands.admin_mcp.api_post", return_value=_resp(200, {"tools": rows})),
    ):
        result = runner.invoke(app, ["admin", "mcp", "source", "introspect", "src_1"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    lines = {line.split("│")[1].strip(): line for line in result.output.splitlines() if line.count("│") >= 4}
    assert " no " in lines["get_issue"]
    assert " yes " in lines["save_comment"]
    assert " unmarked " in lines["search"]
