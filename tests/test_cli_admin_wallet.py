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


@pytest.mark.parametrize(
    ("network", "funding"),
    [("base-sepolia", "testnet USDC on base-sepolia"), ("base", "real USDC on base (mainnet)")],
)
def test_key_generate_names_what_to_fund_on_the_wallets_network(network, funding):
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, {"address": ADDR, "network": network})):
        result = runner.invoke(app, ["admin", "wallet", "key", "generate"])
    assert result.exit_code == 0, result.output
    assert f"Fund {ADDR} with {funding}." in result.output


def test_rpc_set_hidden_prompt():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(204)) as put:
        result = runner.invoke(app, ["admin", "wallet", "rpc", "set"], input="https://rpc.example.test/k\n")
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/rpc-url", json={"url": "https://rpc.example.test/k"})
    assert "rpc.example.test" not in result.output


def test_rpc_set_network_option():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(204)) as put:
        result = runner.invoke(
            app, ["admin", "wallet", "rpc", "set", "--network", "base"], input="https://rpc.example.test/k\n"
        )
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/rpc-url", json={"url": "https://rpc.example.test/k", "network": "base"})
    assert "base" in result.output


def test_secrets_reports_rpc_presence_per_network():
    body = {"key": True, "rpc_url": True, "rpc_urls": {"base-sepolia": True, "base": False}, "address": ADDR}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "secrets"])
    assert result.exit_code == 0
    assert "rpc_url base-sepolia: set" in result.output
    assert "rpc_url base: unset" in result.output


def test_resume_scan_posts_and_confirms():
    with patch(
        "cli.commands.admin_wallet.api_post",
        return_value=_resp(200, {"id": "w1", "status": "active", "address": ADDR, "network": "base"}),
    ) as post:
        plain = runner.invoke(app, ["admin", "wallet", "resume-scan", "--yes"])
        by_id = runner.invoke(app, ["admin", "wallet", "resume-scan", "--wallet-id", "w0", "--yes"])
    assert plain.exit_code == 0 and by_id.exit_code == 0
    assert post.call_args_list[0].args[0] == f"{_FIN}/resume-scan"
    assert post.call_args_list[0].kwargs.get("json") is None
    assert post.call_args_list[1].kwargs["json"] == {"wallet_id": "w0"}
    assert "Reconciliation of wallet" in plain.output


def test_resume_scan_without_yes_asks_first():
    with patch("cli.commands.admin_wallet.api_post") as post:
        result = runner.invoke(app, ["admin", "wallet", "resume-scan"], input="n\n")
    assert result.exit_code != 0
    post.assert_not_called()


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


ALLOWANCE = {
    "user_id": "u1",
    "email": "u1@example.com",
    "name": "User One",
    "daily_usd": "2", "monthly_usd": "10", "frozen": False, "set_by": "a", "updated_at": "x"}


def test_allowance_set_puts_body():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, ALLOWANCE)) as put:
        result = runner.invoke(app, ["admin", "wallet", "allowance", "set", "u1", "--daily", "2", "--monthly", "10"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(
        "/api/v1/wallet/allowances/u1", json={"daily_usd": "2", "monthly_usd": "10", "frozen": False}
    )
    assert "daily=$2" in result.output


def test_allowance_set_accepts_an_email():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, ALLOWANCE)) as put:
        result = runner.invoke(
            app, ["admin", "wallet", "allowance", "set", "u1@example.com", "--daily", "2", "--monthly", "10"]
        )
    assert result.exit_code == 0, result.output
    assert put.call_args.args[0] == "/api/v1/wallet/allowances/u1@example.com"
    assert "u1@example.com" in result.output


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


_FIN = "/api/v1/wallet"
_OVERVIEW = {
    "address": ADDR,
    "network": "base-sepolia",
    "status": "active",
    "balance_usd": "42",
    "balance_error": None,
    "outstanding_usd": "5",
    "settled_today_usd": "1",
    "settled_month_usd": "3",
    "signed_count": 1,
    "scan_cursor_block": 7,
    "scan_halted_reason": None,
}


def test_overview_prints_figures_and_json():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _OVERVIEW)) as get:
        result = runner.invoke(app, ["admin", "wallet", "overview"])
        as_json = runner.invoke(app, ["admin", "wallet", "overview", "--json"])
    get.assert_called_with(f"{_FIN}/overview")
    assert result.exit_code == 0, result.output
    assert "balance: $42" in result.output and "outstanding: $5" in result.output
    assert json.loads(as_json.output)["settled_month_usd"] == "3"


def test_overview_balance_error_is_shown():
    body = {**_OVERVIEW, "balance_usd": None, "balance_error": "not_configured"}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    assert "balance: unavailable (not_configured)" in result.output


def test_purchases_passes_filters_and_prints_rows():
    row = {
        "id": "p1",
        "reserved_at": "2026-10-02T10:00:00+00:00",
        "funding_user_id": "u1",
        "agent_id": "a1",
        "merchant_origin": "https://m.example",
        "amount_usd": "1.5",
        "state": "settled",
        "purpose": "x",
    }
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, [row])) as get:
        result = runner.invoke(
            app, ["admin", "wallet", "purchases", "--user", "u1", "--state", "settled", "--limit", "5"]
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/purchases", params={"user_id": "u1", "state": "settled", "limit": 5})
    assert "p1" in result.output and "$1.5" in result.output


def test_purchases_passes_until():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, [])) as get:
        result = runner.invoke(
            app, ["admin", "wallet", "purchases", "--since", "2026-10-01", "--until", "2026-10-02", "--limit", "5"]
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/purchases", params={"since": "2026-10-01", "until": "2026-10-02", "limit": 5}
    )


def test_purchases_csv_prints_server_text():
    resp = _resp(200)
    resp.text = "reserved_at,funding_user\n"
    with patch("cli.commands.admin_wallet.api_get", return_value=resp) as get:
        result = runner.invoke(app, ["admin", "wallet", "purchases", "--csv"])
    assert result.exit_code == 0, result.output
    assert get.call_args.kwargs["params"]["format"] == "csv"
    assert result.output.startswith("reserved_at,funding_user")


def test_merchants_lists_rows():
    row = {"id": "m1", "origin": "https://m.example", "status": "blocked", "daily_usd": None, "monthly_usd": None}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, [row])):
        result = runner.invoke(app, ["admin", "wallet", "merchants"])
    assert result.exit_code == 0, result.output
    assert "m1" in result.output and "blocked" in result.output


def test_notices_lists_rows_with_filters():
    row = {
        "id": "n1",
        "kind": "wallet.topup",
        "title": "Agent Wallet topped up",
        "message": "5 USD arrived in the Agent Wallet.",
        "created_at": "2026-10-03T10:00:00+00:00",
        "delivered_at": None,
    }
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, {"notices": [row]})) as get:
        result = runner.invoke(app, ["admin", "wallet", "notices", "--kind", "wallet.topup", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert get.call_args.args[0] == f"{_FIN}/notices"
    assert get.call_args.kwargs["params"] == {"kind": "wallet.topup", "limit": 5}
    assert "Agent Wallet topped up" in result.output and "5 USD arrived" in result.output
    assert "not delivered" in result.output


def test_notices_passes_the_keyset_cursor():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, {"notices": []})) as get:
        runner.invoke(app, ["admin", "wallet", "notices", "--before", "2026-10-03T10:00:00+00:00", "--before-id", "n1"])
    assert get.call_args.kwargs["params"] == {
        "before": "2026-10-03T10:00:00+00:00",
        "before_id": "n1",
        "limit": 50,
    }


def test_notices_empty_and_json():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, {"notices": []})):
        assert "No notices." in runner.invoke(app, ["admin", "wallet", "notices"]).output
        result = runner.invoke(app, ["admin", "wallet", "notices", "--json"])
    assert json.loads(result.output) == {"notices": []}


def test_merchant_block_promote_unblock_send_patch():
    merchant = {"id": "m1", "origin": "https://m.example", "status": "x", "daily_usd": None, "monthly_usd": None}
    with patch("cli.commands.admin_wallet.api_patch", return_value=_resp(200, merchant)) as patch_call:
        runner.invoke(app, ["admin", "wallet", "merchant", "block", "m1", "--reason", "scam"])
        runner.invoke(app, ["admin", "wallet", "merchant", "promote", "m1", "--daily-usd", "2", "--monthly-usd", "9"])
        runner.invoke(app, ["admin", "wallet", "merchant", "unblock", "m1"])
    calls = [c.kwargs["json"] for c in patch_call.call_args_list]
    assert calls == [
        {"status": "blocked", "reason": "scam"},
        {"status": "promoted", "daily_usd": "2", "monthly_usd": "9"},
        {"status": "observed"},
    ]
    assert patch_call.call_args_list[0].args[0] == f"{_FIN}/merchants/m1"


def test_merchant_block_requires_reason_option():
    assert runner.invoke(app, ["admin", "wallet", "merchant", "block", "m1"]).exit_code != 0


def test_freeze_and_unfreeze_post():
    with patch(
        "cli.commands.admin_wallet.api_post", return_value=_resp(200, {"status": "frozen", "address": ADDR})
    ) as post:
        frozen = runner.invoke(app, ["admin", "wallet", "freeze"])
        unfrozen = runner.invoke(app, ["admin", "wallet", "unfreeze"])
    assert [c.args[0] for c in post.call_args_list] == [f"{_FIN}/freeze", f"{_FIN}/unfreeze"]
    assert frozen.exit_code == 0 and unfrozen.exit_code == 0


def test_finance_error_exits_nonzero():
    resp = _resp(403)
    resp.json.return_value = {"detail": "nope"}
    with patch("cli.commands.admin_wallet.api_post", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "freeze"])
    assert result.exit_code == 1


def test_cli_imports_and_runs_without_the_eth_libraries():
    import subprocess
    import sys
    from pathlib import Path

    script = (
        "import sys\n"
        "for name in ('eth_account', 'eth_abi', 'eth_utils', 'eth_keys', 'eth_typing'):\n"
        "    sys.modules[name] = None\n"
        "from typer.testing import CliRunner\n"
        "from cli.main import app\n"
        "result = CliRunner().invoke(app, ['--help'])\n"
        "assert result.exit_code == 0, result.output\n"
        "result = CliRunner().invoke(app, ['admin', 'wallet', 'key', '--help'])\n"
        "assert result.exit_code == 0, result.output\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr


def test_key_generate_draws_a_valid_secp256k1_scalar_and_redraws_out_of_range(monkeypatch):
    from cli.commands import admin_wallet

    order = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
    draws = iter([b"\x00" * 32, order.to_bytes(32, "big"), b"\xff" * 32, (5).to_bytes(32, "big")])
    monkeypatch.setattr(admin_wallet, "token_bytes", lambda n: next(draws))
    with patch(
        "cli.commands.admin_wallet.api_put", return_value=_resp(200, {"address": ADDR, "network": "base-sepolia"})
    ) as put:
        result = runner.invoke(app, ["admin", "wallet", "key", "generate"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"]["private_key"] == "0x" + "00" * 31 + "05"
    assert ADDR in result.output


_ACCESS = "/api/v1/wallet/finance/access"
_USAGE_ROW = {
    "key": "acc1",
    "total": 3,
    "started": 0,
    "ok": 2,
    "denied": 1,
    "upstream_error": 0,
    "timeout": 0,
    "cancelled": 0,
    "unknown": 0,
}
_FIN_VIEW = {
    "access_id": "acc1",
    "mcp_source_id": "src1",
    "adapter": "apify",
    "status": "active",
    "expires_at": "2026-10-14T00:00:00+00:00",
    "balance_usd": None,
    "balance_status": "unknown",
    "balance_observed_at": None,
    "sharing": {"everyone": False, "group_ids": ["g1"], "locked": True},
    "buying_agent_id": "ag1",
    "funding_user_id": "u1",
    "is_manager": False,
    "revoked_reason": None,
    "usage": _USAGE_ROW,
    "generations": [
        {"generation": 1, "status": "active", "outcome": "active", "failure_reason": None, "paid": True},
        {
            "generation": 2,
            "status": "failed",
            "outcome": "paid_lost_activation",
            "failure_reason": "operation_lost",
            "paid": True,
        },
    ],
    "reprovisionable": True,
}


def test_access_list_passes_filters_and_labels_rows():
    body = {"accesses": [_FIN_VIEW], "next_offset": 1}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(
            app, ["admin", "wallet", "access", "list", "--status", "active", "--user", "u1", "--limit", "1"]
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(_ACCESS, params={"status": "active", "funding_user_id": "u1", "limit": 1, "offset": 0})
    assert "acc1" in result.output and "balance=unknown" in result.output
    assert "locked by finance" in result.output and "calls: 3 (ok 2, denied 1" in result.output
    assert "generation 2: failed, paid but a newer generation became active first" in result.output
    assert "reprovision available" in result.output and "--offset 1" in result.output


def test_access_usage_csv_and_group_note():
    resp = _resp(200)
    resp.text = "note,overlap\nkey,total\n"
    with patch("cli.commands.admin_wallet.api_get", return_value=resp) as get:
        result = runner.invoke(app, ["admin", "wallet", "access", "usage", "--group-by", "group", "--csv"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_ACCESS}/usage", params={"group_by": "group", "format": "csv"})
    assert result.output.startswith("note,overlap")
    rows = {"group_by": "group", "note": "group totals overlap", "rows": [{**_USAGE_ROW, "key": "g1"}]}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, rows)):
        printed = runner.invoke(
            app, ["admin", "wallet", "access", "usage", "--group-by", "group", "--since", "2026-10-01"]
        )
    assert "g1" in printed.output and "group totals overlap" in printed.output


def test_access_revoke_narrow_unlock_reprovision():
    view = {**_FIN_VIEW, "status": "revoked"}
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, view)) as put:
        revoked = runner.invoke(app, ["admin", "wallet", "access", "revoke", "acc1", "--reason", "left", "--yes"])
        narrowed = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1", "--share", "group:g1"])
    assert revoked.exit_code == 0 and narrowed.exit_code == 0, revoked.output + narrowed.output
    assert put.call_args_list[0].args[0] == f"{_ACCESS}/acc1/revocation"
    assert put.call_args_list[0].kwargs["json"] == {"reason": "left"}
    assert put.call_args_list[1].kwargs["json"] == {"sharing": ["group:g1"]}
    with patch("cli.commands.admin_wallet.api_delete", return_value=_resp(204)) as delete:
        unlocked = runner.invoke(app, ["admin", "wallet", "access", "unlock", "acc1"])
    delete.assert_called_once_with(f"{_ACCESS}/acc1/sharing-lock")
    assert unlocked.exit_code == 0 and "unlocked" in unlocked.output
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, _FIN_VIEW)) as post:
        again = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1"])
    post.assert_called_once_with(f"{_ACCESS}/acc1/provisioning")
    assert again.exit_code == 0 and "acc1" in again.output


def test_access_narrow_without_share_means_self():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _FIN_VIEW)) as put:
        result = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"sharing": ["self"]}


def test_access_revoke_asks_first():
    with patch("cli.commands.admin_wallet.api_put") as put:
        result = runner.invoke(app, ["admin", "wallet", "access", "revoke", "acc1", "--reason", "r"], input="n\n")
    assert result.exit_code != 0 and not put.called


def test_access_test_call_sends_arguments_and_prints_result():
    out = {
        "ok": True,
        "access_id": "acc1",
        "usage_id": "u9",
        "result": {"text": "found 3 actors", "data": None},
        "truncated": False,
    }
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, out)) as post:
        result = runner.invoke(
            app, ["admin", "wallet", "access", "test", "acc1", "apify_search_actors", "--args", '{"keywords": "maps"}']
        )
    assert result.exit_code == 0, result.output
    post.assert_called_once_with(
        f"{_ACCESS}/acc1/test-calls", json={"tool": "apify_search_actors", "arguments": {"keywords": "maps"}}
    )
    assert "found 3 actors" in result.output and "u9" in result.output


def test_access_test_call_rejects_non_object_arguments():
    with patch("cli.commands.admin_wallet.api_post") as post:
        result = runner.invoke(app, ["admin", "wallet", "access", "test", "acc1", "t", "--args", "[1]"])
    assert result.exit_code == 2 and not post.called


def test_access_refusal_prints_code_and_exits_nonzero():
    resp = _resp(409, {"error": "nothing_to_reprovision"})
    with patch("cli.commands.admin_wallet.api_post", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1"])
    assert result.exit_code == 2
    assert "nothing_to_reprovision" in result.output


def test_failed_reprovision_exits_nonzero():
    resp = _resp(503, {"error": "reprovision_failed", "detail": "The retry did not activate the access."})
    with patch("cli.commands.admin_wallet.api_post", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1"])
    assert result.exit_code != 0
    assert "reprovision_failed" in result.output
    assert "active" not in result.output.replace("activate", "")


def test_access_writes_offer_json():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _FIN_VIEW)):
        revoked = runner.invoke(
            app, ["admin", "wallet", "access", "revoke", "acc1", "--reason", "r", "--yes", "--json"]
        )
        narrowed = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1", "--json"])
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, _FIN_VIEW)):
        again = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1", "--json"])
    with patch("cli.commands.admin_wallet.api_delete", return_value=_resp(204)):
        unlocked = runner.invoke(app, ["admin", "wallet", "access", "unlock", "acc1", "--json"])
    for result in (revoked, narrowed, again):
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["access_id"] == "acc1"
    assert json.loads(unlocked.output) == {"access_id": "acc1", "locked": False}
