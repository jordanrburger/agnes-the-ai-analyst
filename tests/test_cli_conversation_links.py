from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_SERVER = "https://agnes.example.com/"


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("AGNES_SERVER", _SERVER)


@pytest.fixture(autouse=True)
def _no_agent_discovery():
    with patch("cli.commands.agent._list_accessible_agents", return_value=None):
        yield


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data
    r.text = ""
    return r


_SESSION = {
    "id": "chat_1",
    "title": "Revenue",
    "agent_label": "Default agent",
    "message_count": 3,
    "pinned": False,
    "archived": False,
    "url": "/chat?session=chat_1",
}

_RUN = {
    "id": "run_1",
    "agent_id": "ag_1",
    "trigger_kind": "schedule",
    "status": "completed",
    "needs_attention": False,
    "summary": "done",
    "session_id": "chat_9",
    "started_at": "2026-10-01T12:00:00+00:00",
    "url": "/chat?session=chat_9",
}


class TestChatSessions:
    def test_json_without_flags_is_still_a_bare_array_with_url(self):
        with patch("cli.commands.chat.api_get_json", return_value=[_SESSION]):
            result = runner.invoke(app, ["chat", "sessions", "--json"])
        assert result.exit_code == 0, result.output
        body = json.loads(result.output)
        assert isinstance(body, list)
        assert body[0]["url"] == "/chat?session=chat_1"

    def test_json_with_limit_is_the_paged_envelope(self):
        envelope = {"sessions": [_SESSION], "next_cursor": None}
        with patch("cli.commands.chat.api_get_json", return_value=envelope):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "1", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == envelope

    def test_human_output_shows_the_absolute_link(self):
        with patch("cli.commands.chat.api_get_json", return_value=[_SESSION]):
            result = runner.invoke(app, ["chat", "sessions"])
        assert result.exit_code == 0, result.output
        assert "https://agnes.example.com/chat?session=chat_1" in result.output

    def test_an_old_server_without_url_still_gets_a_link_from_the_id(self):
        row = {k: v for k, v in _SESSION.items() if k != "url"}
        with patch("cli.commands.chat.api_get_json", return_value=[row]):
            result = runner.invoke(app, ["chat", "sessions"])
        assert result.exit_code == 0, result.output
        assert "https://agnes.example.com/chat?session=chat_1" in result.output


class TestAgentRuns:
    def test_json_keeps_the_standard_envelope(self):
        page = {"data": [_RUN], "has_more": False, "next_cursor": None}
        with patch("cli.commands.agent.api_get", return_value=_resp(200, page)):
            result = runner.invoke(app, ["agent", "runs", "research", "--json"])
        assert result.exit_code == 0, result.output
        body = json.loads(result.output)
        assert set(body) == {"data", "has_more", "next_cursor"}
        assert body["data"][0]["url"] == "/chat?session=chat_9"

    def test_human_output_shows_the_absolute_link(self):
        page = {"data": [_RUN], "has_more": False, "next_cursor": None}
        with patch("cli.commands.agent.api_get", return_value=_resp(200, page)):
            result = runner.invoke(app, ["agent", "runs", "research"])
        assert result.exit_code == 0, result.output
        assert "https://agnes.example.com/chat?session=chat_9" in result.output

    def test_a_run_without_a_session_prints_no_link(self):
        row = dict(_RUN, session_id=None, url=None)
        page = {"data": [row], "has_more": False, "next_cursor": None}
        with patch("cli.commands.agent.api_get", return_value=_resp(200, page)):
            result = runner.invoke(app, ["agent", "runs", "research"])
        assert result.exit_code == 0, result.output
        assert "/chat?session=" not in result.output

    def test_an_old_server_without_url_falls_back_to_session_id(self):
        row = {k: v for k, v in _RUN.items() if k != "url"}
        page = {"data": [row], "has_more": False, "next_cursor": None}
        with patch("cli.commands.agent.api_get", return_value=_resp(200, page)):
            result = runner.invoke(app, ["agent", "runs", "research"])
        assert result.exit_code == 0, result.output
        assert "https://agnes.example.com/chat?session=chat_9" in result.output


def test_wallet_mandate_list_json_is_still_an_array():
    rows = [{"id": "m_1", "status": "active"}]
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, rows)):
        result = runner.invoke(app, ["wallet", "mandate", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == rows
