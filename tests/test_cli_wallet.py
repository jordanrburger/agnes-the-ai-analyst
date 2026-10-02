import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
_API = "/api/v1/wallet"
MANDATE = {
    "id": "m1",
    "funding_user_id": "u1",
    "agent_id": "a1",
    "session_id": None,
    "task": "buy data",
    "amount_usd": "5",
    "period": "none",
    "per_purchase_cap_usd": None,
    "expires_at": "2026-10-09T00:00:00Z",
    "status": "active",
    "revoked_by": None,
    "created_at": "2026-10-02T00:00:00Z",
}


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = ""
    return r


def test_create_posts_body_and_prints_mandate():
    with patch("cli.commands.wallet.api_post", return_value=_resp(201, MANDATE)) as post:
        result = runner.invoke(
            app, ["wallet", "mandate", "create", "--agent", "a1", "--amount", "5", "--task", "buy data", "--cap", "1"]
        )
    assert result.exit_code == 0, result.output
    path = post.call_args.args[0]
    body = post.call_args.kwargs["json"]
    assert path == f"{_API}/mandates"
    assert body["agent_id"] == "a1" and body["amount_usd"] == "5" and body["per_purchase_cap_usd"] == "1"
    assert body["period"] == "none" and body["session_id"] is None and "expires_at" in body
    assert "m1" in result.output


def test_create_json_output():
    with patch("cli.commands.wallet.api_post", return_value=_resp(201, MANDATE)):
        result = runner.invoke(
            app, ["wallet", "mandate", "create", "--agent", "a1", "--amount", "5", "--task", "t", "--json"]
        )
    assert json.loads(result.output)["id"] == "m1"


def test_create_refusal_exits_nonzero():
    with patch("cli.commands.wallet.api_post", return_value=_resp(403, {"detail": {"code": "allowance_missing"}})):
        result = runner.invoke(app, ["wallet", "mandate", "create", "--agent", "a1", "--amount", "5", "--task", "t"])
    assert result.exit_code == 1


def test_list_passes_filters_and_limit():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [MANDATE])) as get:
        result = runner.invoke(app, ["wallet", "mandate", "list", "--all", "--agent", "a1", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert get.call_args.kwargs["params"] == {"limit": 5, "all": "true", "agent_id": "a1"}
    assert "m1" in result.output


def test_list_json():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [MANDATE])):
        result = runner.invoke(app, ["wallet", "mandate", "list", "--json"])
    assert json.loads(result.output)[0]["id"] == "m1"


def test_revoke_calls_delete():
    with patch("cli.commands.wallet.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["wallet", "mandate", "revoke", "m1"])
    assert result.exit_code == 0, result.output
    delete.assert_called_once_with(f"{_API}/mandates/m1")
