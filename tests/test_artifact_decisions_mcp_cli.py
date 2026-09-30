"""MCP tools and CLI commands for artifact decisions — each reaches its REST route.

Server behaviour is covered by ``tests/db_pg/test_artifact_decisions_api_pg.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner
from tests.test_artifacts_mcp import REF, _call, _import_mod, _mock_resp, _run

_TOOLS = (
    "artifact_decisions",
    "artifact_decision_add",
    "artifact_decision_update",
    "artifact_decision_delete",
    "artifact_decision_suggest",
)


def test_decision_tools_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert not [t for t in _TOOLS if t not in FOUNDATION_TOOL_NAMES]


@pytest.mark.parametrize(
    ("tool", "args", "kwargs", "verb", "suffix", "body"),
    [
        ("artifact_decisions", (REF,), {}, "get", "/api/artifacts/P1/decisions", None),
        (
            "artifact_decision_add",
            (REF, "Economy under 6 hours"),
            {"outcome": "rejected", "decided_by_name": "CEO", "source_thread_ids": ["pct_1"]},
            "post",
            "/api/artifacts/P1/decisions",
            {
                "title": "Economy under 6 hours",
                "statement": "",
                "rationale": "",
                "outcome": "rejected",
                "decided_by_name": "CEO",
                "source_thread_ids": ["pct_1"],
            },
        ),
        (
            "artifact_decision_update",
            (REF, "adc_1"),
            {"supersedes_id": "adc_0", "outcome": "accepted"},
            "patch",
            "/api/artifacts/P1/decisions/adc_1",
            {"supersedes_id": "adc_0", "outcome": "accepted"},
        ),
    ],
)
def test_decision_tool_reaches_its_route(tool, args, kwargs, verb, suffix, body):
    _result, client = _call(tool, *args, **kwargs)
    mock = getattr(client, verb)
    assert mock.called, f"{tool} never issued {verb.upper()}"
    assert mock.call_args[0][0].endswith(suffix), mock.call_args[0][0]
    if body is not None:
        assert mock.call_args[1]["json"] == body


def test_decision_delete_tool():
    mod = _import_mod()
    with patch("app.api.mcp_http._current_token") as tv, patch("httpx.AsyncClient") as MC:
        tv.get.return_value = "tok"
        client = MC.return_value.__aenter__.return_value
        client.delete = AsyncMock(return_value=_mock_resp(None, status=204))
        result = _run(mod.artifact_decision_delete(REF, "adc_1"))
    assert client.delete.call_args[0][0].endswith("/api/artifacts/P1/decisions/adc_1")
    assert result["ok"] is True


def test_decision_suggest_tool_defaults_to_the_head_version():
    _result, client = _call(
        "artifact_decision_suggest",
        REF,
        responses={"get": {"head_version": 4}, "post": {"version": 4, "drafts": []}},
    )
    assert client.post.call_args[0][0].endswith("/api/artifacts/P1/versions/4/decision-suggestions")


def _resp(status_code: int, body=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body
    resp.text = ""
    return resp


@pytest.fixture(autouse=True)
def _no_server(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.artifact.api_get", lambda path, **kw: _resp(404, {"detail": {"error": "artifact_not_found"}})
    )


def _decision(**over):
    return {
        "id": "adc_1",
        "title": "Economy under 6 hours",
        "outcome": "accepted",
        "decided_by_name": "CEO",
        "decided_at": "2026-09-01T00:00:00+00:00",
        "version_number": 2,
        "superseded": False,
        "source_threads": [],
        **over,
    }


def test_cli_list_shows_superseded_and_unavailable_sources(monkeypatch):
    body = {
        "data": [
            _decision(superseded=True, statement="Economy.", source_threads=[{"available": False}]),
        ],
        "may_manage": False,
    }
    monkeypatch.setattr("cli.commands.artifact_decision.api_get", lambda path, **kw: _resp(200, body))
    result = CliRunner().invoke(app, ["artifact", "decision", "list", "A1"])
    assert result.exit_code == 0, result.output
    assert "[adc_1] accepted [superseded] — Economy under 6 hours (CEO, 2026-09-01 v2)" in result.output
    assert "source: unavailable" in result.output


def test_cli_add_sends_the_fields(monkeypatch):
    sent: dict = {}

    def post(path, json):
        sent.update(path=path, json=json)
        return _resp(201, _decision())

    monkeypatch.setattr("cli.commands.artifact_decision.api_post", post)
    result = CliRunner().invoke(
        app,
        [
            "artifact",
            "decision",
            "add",
            "A1",
            "Economy under 6 hours",
            "--outcome",
            "rejected",
            "--decided-by",
            "CEO",
            "--version",
            "2",
            "--source-thread",
            "pct_1",
            "--supersedes",
            "adc_0",
        ],
    )
    assert result.exit_code == 0, result.output
    assert sent["path"] == "/api/artifacts/A1/decisions"
    assert sent["json"] == {
        "title": "Economy under 6 hours",
        "statement": "",
        "rationale": "",
        "outcome": "rejected",
        "decided_by_name": "CEO",
        "version_number": 2,
        "source_thread_ids": ["pct_1"],
        "supersedes_id": "adc_0",
    }


def test_cli_update_needs_something_to_change(monkeypatch):
    result = CliRunner().invoke(app, ["artifact", "decision", "update", "A1", "adc_1"])
    assert result.exit_code == 2


def test_cli_update_and_delete(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        "cli.commands.artifact_decision.api_patch",
        lambda path, json: calls.append(("patch", path, json)) or _resp(200, _decision(outcome="deferred")),
    )
    monkeypatch.setattr(
        "cli.commands.artifact_decision.api_delete", lambda path: calls.append(("delete", path)) or _resp(204)
    )
    assert (
        CliRunner().invoke(app, ["artifact", "decision", "update", "A1", "adc_1", "--outcome", "deferred"]).exit_code
        == 0
    )
    assert CliRunner().invoke(app, ["artifact", "decision", "delete", "A1", "adc_1"]).exit_code == 0
    assert calls == [
        ("patch", "/api/artifacts/A1/decisions/adc_1", {"outcome": "deferred"}),
        ("delete", "/api/artifacts/A1/decisions/adc_1"),
    ]


def test_cli_suggest_prints_drafts_and_says_nothing_was_saved(monkeypatch):
    drafts = {
        "version": 2,
        "drafts": [
            {
                "title": "Business class",
                "statement": "Long flights.",
                "rationale": "Review.",
                "outcome": "accepted",
                "source_thread_ids": ["pct_1"],
            }
        ],
    }
    seen: dict = {}

    def post(path, json):
        seen["path"] = path
        return _resp(200, drafts)

    monkeypatch.setattr("cli.commands.artifact_decision.api_post", post)
    result = CliRunner().invoke(app, ["artifact", "decision", "suggest", "A1", "--version", "2"])
    assert result.exit_code == 0, result.output
    assert seen["path"] == "/api/artifacts/A1/versions/2/decision-suggestions"
    assert "accepted — Business class" in result.output and "sources: pct_1" in result.output
    assert "Nothing was saved" in result.output
