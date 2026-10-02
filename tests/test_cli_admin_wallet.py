import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()
_API = "/api/admin/wallet"
ADDR = "0x" + "ab" * 20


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


def test_key_set_uses_hidden_prompt_and_never_echoes():
    with patch(
        "cli.commands.admin_wallet.api_put", return_value=_resp(200, {"address": ADDR, "network": "base-sepolia"})
    ) as put:
        result = runner.invoke(app, ["admin", "wallet", "key", "set"], input="0x" + "11" * 32 + "\n")
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/key", json={"private_key": "0x" + "11" * 32})
    assert "11" * 32 not in result.output
    assert ADDR in result.output


def test_key_set_has_no_value_option():
    assert runner.invoke(app, ["admin", "wallet", "key", "set", "--private-key", "x"]).exit_code != 0


def test_key_generate_prints_once_and_uploads():
    with patch(
        "cli.commands.admin_wallet.api_put", return_value=_resp(200, {"address": ADDR, "network": "base-sepolia"})
    ) as put:
        result = runner.invoke(app, ["admin", "wallet", "key", "generate"])
    assert result.exit_code == 0, result.output
    uploaded = put.call_args.kwargs["json"]["private_key"]
    assert uploaded.startswith("0x") and len(uploaded) == 66
    assert uploaded in result.output
    assert "Back this key up" in result.output


def test_rpc_set_hidden_prompt():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(204)) as put:
        result = runner.invoke(app, ["admin", "wallet", "rpc", "set"], input="https://rpc.example.test/k\n")
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/rpc-url", json={"url": "https://rpc.example.test/k"})
    assert "rpc.example.test" not in result.output


def test_secrets_reports_presence():
    body = {"key": True, "rpc_url": False, "address": ADDR}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "secrets"])
    assert result.exit_code == 0, result.output
    assert "key: set" in result.output and "rpc_url: unset" in result.output and ADDR in result.output


def test_key_delete_yes():
    with patch("cli.commands.admin_wallet.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["admin", "wallet", "key", "delete", "--yes"])
    assert result.exit_code == 0, result.output
    delete.assert_called_once_with(f"{_API}/key")


def test_server_refusal_exits_nonzero():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(403, {"detail": "nope"})):
        result = runner.invoke(app, ["admin", "wallet", "secrets"])
    assert result.exit_code == 1


ALLOWANCE = {"user_id": "u1", "daily_usd": "2", "monthly_usd": "10", "frozen": False, "set_by": "a", "updated_at": "x"}


def test_allowance_set_puts_body():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, ALLOWANCE)) as put:
        result = runner.invoke(app, ["admin", "wallet", "allowance", "set", "u1", "--daily", "2", "--monthly", "10"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(
        "/api/v1/wallet/allowances/u1", json={"daily_usd": "2", "monthly_usd": "10", "frozen": False}
    )
    assert "daily=$2" in result.output


def test_allowance_set_frozen_flag():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, {**ALLOWANCE, "frozen": True})) as put:
        result = runner.invoke(
            app, ["admin", "wallet", "allowance", "set", "u1", "--daily", "0", "--monthly", "0", "--frozen"]
        )
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"]["frozen"] is True


def test_allowance_list_limit_and_json():
    rows = [ALLOWANCE, {**ALLOWANCE, "user_id": "u2"}]
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, rows)):
        result = runner.invoke(app, ["admin", "wallet", "allowance", "list", "--limit", "1", "--json"])
    assert [r["user_id"] for r in json.loads(result.output)] == ["u1"]
