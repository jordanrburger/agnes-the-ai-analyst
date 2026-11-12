from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
AGENT = "0b4f9a52-8d9e-4f7c-9a5e-3d2c1b0a9f88"
BASE = f"/api/v1/agents/{AGENT}/runs/run_1"


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = json.dumps(json_data or {})
    return r


def _page(messages, *, next_cursor=None, purchases=(), **extra):
    return {
        "run_id": "run_1",
        "status": "succeeded",
        "session_id": "sess_1",
        "turn_id": "t1",
        "complete": True,
        "scope": "turn",
        "history": "exact",
        "messages": messages,
        "messages_truncated": False,
        "next_cursor": next_cursor,
        "purchases": list(purchases),
        "purchases_truncated": False,
        "unattributed_purchases": 0,
        **extra,
    }


_USER = {
    "id": "m1",
    "role": "user",
    "created_at": "2026-10-08T10:00:00+00:00",
    "parts": [{"type": "text", "text": "Buy the dataset."}],
}
_ASSISTANT = {
    "id": "m2",
    "role": "assistant",
    "created_at": "2026-10-08T10:00:05+00:00",
    "parts": [
        {"type": "text", "text": "Buying it now."},
        {
            "type": "tool",
            "tool_use_id": "tu1",
            "tool": "mcp__agnes__wallet_purchase",
            "state": "output-error",
            "is_error": True,
            "args": {"url": "https://m.example/data"},
            "result": "x" * 10,
            "result_truncated": True,
            "original_chars": 9000,
        },
    ],
}
_PURCHASE = {
    "id": "pur_1",
    "state": "refused",
    "amount_atomic": 1500000,
    "amount_usd": "1.5",
    "network": "base-sepolia",
    "merchant_origin": "https://m.example",
    "reserved_at": "2026-10-08T10:00:04+00:00",
    "resolved_at": "2026-10-08T10:00:05+00:00",
    "refusal": "over_cap",
}


def _router(pages):
    calls = []

    def fake(path, **kwargs):
        calls.append((path, kwargs.get("params") or {}))
        assert path == f"{BASE}/transcript", path
        cursor = (kwargs.get("params") or {}).get("cursor")
        return _resp(200, pages[cursor])

    return fake, calls


def test_transcript_pages_through_the_transcript_route_only():
    fake, calls = _router(
        {
            None: _page([_USER], next_cursor="c2", purchases=[_PURCHASE], unattributed_purchases=2),
            "c2": _page([_ASSISTANT]),
        }
    )
    with patch("cli.commands.agent.api_get", side_effect=fake):
        result = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1", "--transcript"])
    assert result.exit_code == 0, result.output
    assert [c[0] for c in calls] == [f"{BASE}/transcript", f"{BASE}/transcript"]
    assert calls[1][1]["cursor"] == "c2"
    out = result.output
    assert "Buy the dataset." in out
    assert "Buying it now." in out
    assert "(mcp__agnes__wallet_purchase) [error]" in out
    assert "truncated (9000 chars)" in out
    assert "pur_1" in out and "$1.5" in out and "over_cap" in out
    assert "unattributed purchases: 2" in out


def test_transcript_json_concatenates_pages_and_keeps_markers():
    fake, _ = _router({None: _page([_USER], next_cursor="c2", purchases=[_PURCHASE]), "c2": _page([_ASSISTANT])})
    with patch("cli.commands.agent.api_get", side_effect=fake):
        result = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1", "--transcript", "--json"])
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert [m["id"] for m in body["messages"]] == ["m1", "m2"]
    assert body["purchases"] == [_PURCHASE]
    assert body["messages"][1]["parts"][1]["result_truncated"] is True
    assert body["scope"] == "turn" and body["complete"] is True
    assert "next_cursor" not in body


def test_a_non_exact_history_is_said_out_loud():
    fake, _ = _router({None: _page([], scope="unavailable", history="ambiguous")})
    with patch("cli.commands.agent.api_get", side_effect=fake):
        result = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1", "--transcript"])
    assert result.exit_code == 0, result.output
    assert "scope: unavailable" in result.output
    assert "history: ambiguous" in result.output


def test_a_refused_transcript_explains_who_may_read_it():
    body = {"detail": {"code": "run_transcript_forbidden", "message": "x"}}
    with patch("cli.commands.agent.api_get", return_value=_resp(403, body)):
        result = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1", "--transcript"])
    assert result.exit_code == 1
    assert (
        "Only the agent owner (for runs under the owner's own permissions), the person who started the run, "
        "or an Admin can read its transcript." in result.output
    )


def test_a_withheld_run_says_withheld_instead_of_zero_usage():
    body = {
        "id": "run_1",
        "status": "succeeded",
        "trigger_kind": "manual",
        "started_at": "2026-10-08T10:00:00+00:00",
        "usage": {"input": None, "output": None, "cache_read": None, "cache_creation": None},
        "cost_usd": None,
        "content_withheld": True,
    }
    with patch("cli.commands.agent.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1"])
        as_json = runner.invoke(app, ["agent", "run", "show", AGENT, "run_1", "--json"])
    assert result.exit_code == 0, result.output
    assert "tokens:      withheld" in result.output
    assert "in 0" not in result.output
    assert json.loads(as_json.output)["usage"]["input"] is None
