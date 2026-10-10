import json
import re
from datetime import UTC, datetime, timedelta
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
    "expires_at": "2099-10-09T00:00:00Z",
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


def test_create_with_login_token_prints_the_token_remedy():
    refusal = _resp(
        403,
        {"detail": {"code": "stack_surface_credential", "message": "needs a full-surface token"}},
    )
    with (
        patch("cli.commands.wallet.api_post", return_value=refusal),
        patch("cli.config.get_server_url", return_value="https://agnes.example"),
    ):
        result = runner.invoke(app, ["wallet", "mandate", "create", "--agent", "a1", "--amount", "5", "--task", "t"])
    assert result.exit_code == 1
    assert "needs a full-surface token" in result.output
    assert "https://agnes.example/me/profile" in result.output
    assert "agnes auth import-token" in result.output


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


def test_revoke_sends_reason():
    with patch("cli.commands.wallet.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["wallet", "mandate", "revoke", "m1", "--reason", "done early"])
    assert result.exit_code == 0, result.output
    delete.assert_called_once_with(f"{_API}/mandates/m1", params={"reason": "done early"})


def test_revoke_of_someone_elses_mandate_points_at_the_finance_command():
    refused = _resp(403, {"detail": {"code": "finance_revocation_required", "message": "PUT ..."}})
    with patch("cli.commands.wallet.api_delete", return_value=refused):
        result = runner.invoke(app, ["wallet", "mandate", "revoke", "m1"])
    assert result.exit_code == 1
    assert "agnes admin wallet mandate revoke m1 --reason" in result.output


OUTCOME = {
    "paid": True,
    "purchase_id": "p1",
    "amount_usd": "0.25",
    "merchant": {"origin": "https://merchant.example"},
    "status": 200,
    "headers": {"content-type": "application/json"},
    "body_base64": "eyJhbnN3ZXIiOiA0Mn0=",
    "truncated": False,
    "state": "signed",
    "response_available": True,
    "delivered": True,
}


def _buy(*extra):
    return [
        "wallet",
        "buy",
        "https://merchant.example/data",
        "--max-usd",
        "0.5",
        "--purpose",
        "price a dataset",
        "--expect",
        "json rows",
        *extra,
    ]


def test_buy_posts_body_mints_key_and_prints_body():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)) as post:
        result = runner.invoke(app, _buy())
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == f"{_API}/purchases"
    body = post.call_args.kwargs["json"]
    assert body["url"] == "https://merchant.example/data" and body["method"] == "GET"
    assert body["max_amount_usd"] == "0.5" and body["purpose"] == "price a dataset"
    assert body["expected_deliverable"] == "json rows" and body["body_base64"] is None
    key = body["idempotency_key"]
    assert len(key) == 36
    assert result.stdout.endswith('{"answer": 42}')
    assert key in result.stderr and "0.25" in result.stderr and "merchant.example" in result.stderr
    assert "signed" in result.stderr


def test_buy_passes_method_data_headers_and_key():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)) as post:
        result = runner.invoke(
            app,
            _buy(
                "--method",
                "post",
                "--data",
                "q=1",
                "--header",
                "Accept: application/json",
                "--header",
                "x-a:b",
                "--idempotency-key",
                "k1",
            ),
        )
    assert result.exit_code == 0, result.output
    body = post.call_args.kwargs["json"]
    assert body["method"] == "POST" and body["idempotency_key"] == "k1"
    assert body["body_base64"] == "cT0x"
    assert body["headers"] == {"Accept": "application/json", "x-a": "b"}


def test_buy_reads_data_file(tmp_path):
    payload = tmp_path / "body.bin"
    payload.write_bytes(b"\x00\x01")
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)) as post:
        result = runner.invoke(app, _buy("--method", "POST", "--data-file", str(payload)))
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"]["body_base64"] == "AAE="


def test_buy_rejects_data_and_data_file_together(tmp_path):
    payload = tmp_path / "b"
    payload.write_text("x")
    with patch("cli.commands.wallet.api_post") as post:
        result = runner.invoke(app, _buy("--data", "a", "--data-file", str(payload)))
    assert result.exit_code == 1
    post.assert_not_called()


def test_buy_rejects_malformed_header():
    with patch("cli.commands.wallet.api_post") as post:
        result = runner.invoke(app, _buy("--header", "no-colon"))
    assert result.exit_code == 1
    post.assert_not_called()


def test_buy_json_prints_full_outcome():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)):
        result = runner.invoke(app, _buy("--json", "--idempotency-key", "k9"))
    assert result.exit_code == 0, result.output
    out = json.loads(result.stdout)
    assert out["purchase_id"] == "p1" and out["idempotency_key"] == "k9"


def test_buy_refusal_exits_2_with_code_and_detail():
    refusal = {"error": "over_max_amount", "detail": "the merchant asks 0.75 USD"}
    with patch("cli.commands.wallet.api_post", return_value=_resp(402, refusal)):
        result = runner.invoke(app, _buy())
    assert result.exit_code == 2
    assert "refused: over_max_amount — the merchant asks 0.75 USD" in result.stderr
    assert result.stdout == ""


def test_buy_refusal_json_exits_2():
    with patch("cli.commands.wallet.api_post", return_value=_resp(402, {"error": "no_active_mandate"})):
        result = runner.invoke(app, _buy("--json"))
    assert result.exit_code == 2
    assert json.loads(result.stdout)["error"] == "no_active_mandate"


def test_buy_help_names_the_purchase_released_exception_to_same_key_retries():
    result = runner.invoke(app, ["wallet", "buy", "--help"])
    text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert "SAME --idempotency-key" in text
    assert "The one exception is the refusal `purchase_released`" in text
    assert "released before payment, so rerun with a new key" in text
    assert "Never switch keys after an ambiguous failure (exit 1 or 3)" in text


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (
            402,
            {
                "error": "purchase_released",
                "detail": "this purchase was released before payment (chain_unavailable); retry with a new idempotency key",
            },
            2,
        ),
        (503, {"error": "chain_unavailable"}, 1),
        (503, {"error": "signing_unavailable"}, 1),
    ],
)
def test_buy_chain_failure_and_release_keep_their_exit_codes(status, body, code):
    with patch("cli.commands.wallet.api_post", return_value=_resp(status, body)):
        result = runner.invoke(app, _buy())
    assert result.exit_code == code


def test_buy_other_error_exits_1():
    with patch("cli.commands.wallet.api_post", return_value=_resp(403, {"detail": {"code": "wallet_requires_agent"}})):
        result = runner.invoke(app, _buy())
    assert result.exit_code == 1
    assert "wallet_requires_agent" in result.stderr


def test_buy_by_a_person_prints_how_to_buy_through_an_agent():
    with patch("cli.commands.wallet.api_post", return_value=_resp(403, {"detail": {"code": "wallet_requires_agent"}})):
        result = runner.invoke(app, _buy())
    assert result.exit_code == 1
    assert "Only an agent can buy" in result.stderr
    assert "agent token" in result.stderr and "/agents" in result.stderr


def test_buy_undelivered_exits_1_but_prints_key():
    undelivered = {**OUTCOME, "status": 500, "delivered": False, "body_base64": None}
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, undelivered)) as post:
        result = runner.invoke(app, _buy())
    assert result.exit_code == 1
    assert post.call_args.kwargs["json"]["idempotency_key"] in result.stderr


STATUS = {
    "mandate_id": "m1",
    "task": "buy data",
    "remaining_usd": "0.75",
    "outstanding_usd": "0",
    "recent": [
        {
            "purchase_id": "p1",
            "state": "settled",
            "amount_usd": "0.25",
            "url": "https://merchant.example/data",
            "merchant_id": "mer1",
            "reserved_at": "2026-10-02T00:00:00Z",
            "refusal": None,
        }
    ],
}


def test_status_prints_mandate_and_recent():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, STATUS)) as get:
        result = runner.invoke(app, ["wallet", "status"])
    assert result.exit_code == 0, result.output
    assert get.call_args.args[0] == f"{_API}/status"
    assert "m1" in result.output and "0.75" in result.output and "p1" in result.output


def test_status_json():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, STATUS)):
        result = runner.invoke(app, ["wallet", "status", "--json"])
    assert json.loads(result.output)["remaining_usd"] == "0.75"


MAINNET = {"network": "base", "network_caip2": "eip155:8453", "network_label": "Base mainnet", "funds": "real"}
TESTNET = {
    "network": "base-sepolia",
    "network_caip2": "eip155:84532",
    "network_label": "Base Sepolia testnet",
    "funds": "test",
}


def test_status_says_a_mainnet_wallet_spends_real_money():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **MAINNET})):
        result = runner.invoke(app, ["wallet", "status"])
    assert result.exit_code == 0, result.output
    assert "Network: Base mainnet (eip155:8453), REAL USDC, purchases spend real money" in result.output


def test_status_says_a_testnet_wallet_spends_test_funds():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **TESTNET})):
        result = runner.invoke(app, ["wallet", "status"])
    assert "Network: Base Sepolia testnet (eip155:84532), testnet, test USDC with no monetary value" in result.output


def test_status_json_carries_the_network():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **MAINNET})):
        result = runner.invoke(app, ["wallet", "status", "--json"])
    out = json.loads(result.output)
    assert (out["network_caip2"], out["funds"]) == ("eip155:8453", "real")


def test_status_from_an_older_server_says_the_network_is_unknown():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, STATUS)):
        result = runner.invoke(app, ["wallet", "status"])
    assert "Network: unknown" in result.output


def test_status_error_exits_1():
    with patch("cli.commands.wallet.api_get", return_value=_resp(403, {"detail": {"code": "wallet_system_agent"}})):
        result = runner.invoke(app, ["wallet", "status"])
    assert result.exit_code == 1


def test_buy_help_is_the_desktop_agent_guide():
    result = runner.invoke(app, ["wallet", "buy", "--help"])
    assert result.exit_code == 0
    text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    for needle in ("--quote", "--idempotency-key", "import-token", "refused", "AGNES_CONFIG_DIR"):
        assert needle in text, needle
    assert "x402_probe" not in text and "sandbox=1" not in text


QUOTE = {
    "quoted": True,
    "amount_usd": "0.25",
    "merchant": {"origin": "https://merchant.example"},
    "pay_to": "0xabc",
    "network": "eip155:84532",
    "asset": "0xusdc",
    "resource": "https://merchant.example/data",
}


def test_buy_quote_sends_quote_only_and_prints_terms():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, QUOTE)) as post:
        result = runner.invoke(app, _buy("--quote"))
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"]["quote_only"] is True
    assert "0.25" in result.output and "merchant.example" in result.output and "0xabc" in result.output
    assert "not paid" in result.output


def test_buy_quote_json_prints_terms():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, QUOTE)):
        result = runner.invoke(app, _buy("--quote", "--json"))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["quoted"] is True


def _buy_without_max(*extra):
    return [
        "wallet",
        "buy",
        "https://merchant.example/data",
        "--purpose",
        "price a dataset",
        "--expect",
        "json rows",
        *extra,
    ]


def test_buy_quote_without_max_usd_sends_an_empty_maximum():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, QUOTE)) as post:
        result = runner.invoke(app, _buy_without_max("--quote"))
    assert result.exit_code == 0, result.output
    sent = post.call_args.kwargs["json"]
    assert sent["quote_only"] is True and sent["max_amount_usd"] == ""


def test_buy_without_max_usd_is_refused_before_any_request():
    with patch("cli.commands.wallet.api_post") as post:
        result = runner.invoke(app, _buy_without_max())
    assert result.exit_code == 2
    assert "--max-usd" in result.stderr
    post.assert_not_called()


def test_buy_quote_over_a_cap_exits_2_with_the_purchase_code():
    with patch("cli.commands.wallet.api_post", return_value=_resp(402, {"error": "over_purchase_cap"})):
        result = runner.invoke(app, _buy("--quote"))
    assert result.exit_code == 2
    assert "refused: over_purchase_cap" in result.stderr


def test_buy_intent_rejected_prints_the_reason_and_task():
    detail = 'nothing ties this purchase to the task. Judged against the mandate task: "Hackathon".'
    with patch("cli.commands.wallet.api_post", return_value=_resp(402, {"error": "intent_rejected", "detail": detail})):
        result = runner.invoke(app, _buy())
    assert result.exit_code == 2
    assert f"refused: intent_rejected — {detail}" in result.stderr


def test_buy_without_quote_sends_quote_only_false():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)) as post:
        runner.invoke(app, _buy())
    assert post.call_args.kwargs["json"]["quote_only"] is False


def test_buy_prints_the_key_before_sending_and_exits_3_on_transport_failure():
    from cli.client import AgnesTransportError

    with patch("cli.commands.wallet.api_post", side_effect=AgnesTransportError("connection reset")):
        result = runner.invoke(app, _buy("--idempotency-key", "k-lost"))
    assert result.exit_code == 3, result.output
    assert "idempotency key: k-lost" in result.stderr
    assert "outcome unknown" in result.stderr
    assert "--idempotency-key k-lost" in result.stderr


def test_buy_minted_key_survives_a_transport_failure():
    from cli.client import AgnesTransportError

    with patch("cli.commands.wallet.api_post", side_effect=AgnesTransportError("timed out")) as post:
        result = runner.invoke(app, _buy())
    key = post.call_args.kwargs["json"]["idempotency_key"]
    assert result.exit_code == 3
    assert f"idempotency key: {key}" in result.stderr
    assert f"--idempotency-key {key}" in result.stderr


def test_buy_json_prints_the_key_on_stderr_and_keeps_stdout_json():
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, OUTCOME)):
        result = runner.invoke(app, _buy("--json", "--idempotency-key", "k9"))
    assert result.exit_code == 0, result.output
    assert "idempotency key: k9" in result.stderr
    assert json.loads(result.stdout)["idempotency_key"] == "k9"


def test_buy_reports_a_halted_resend():
    halted = {
        **OUTCOME,
        "status": None,
        "body_base64": None,
        "response_available": False,
        "delivered": False,
        "refusal": "wallet_frozen",
    }
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, halted)):
        result = runner.invoke(app, _buy())
    assert result.exit_code == 1
    assert "not re-sent: wallet_frozen" in result.stderr


DISCOVERED = {
    "network": "eip155:84532",
    "services": [
        {
            "resource": "https://weather.example/now",
            "description": "Weather now",
            "method": "GET",
            "price_usd": "0.002",
            "pay_to": "0xabc",
            "network": "eip155:84532",
            "scheme": "exact",
        }
    ],
}


def test_discover_passes_query_price_and_limit():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, DISCOVERED)) as get:
        result = runner.invoke(app, ["wallet", "discover", "weather now", "--max-usd", "0.05", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert get.call_args.args[0] == f"{_API}/services"
    assert get.call_args.kwargs["params"] == {"query": "weather now", "max_price_usd": "0.05", "limit": 5}
    assert "https://weather.example/now" in result.output and "$0.002" in result.output
    assert "not an endorsement" in result.output
    assert "pay to 0xabc" in result.output


def test_discover_labels_the_server_snapshot_and_its_refresh_time():
    body = {**DISCOVERED, "catalog_synced_at": "2026-10-02T10:00:00+00:00"}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["wallet", "discover", "weather"])
    assert "2026-10-02T10:00:00+00:00" in result.output
    assert "snapshot" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_discover_says_never_when_the_catalog_was_not_synced():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**DISCOVERED, "catalog_synced_at": None})):
        result = runner.invoke(app, ["wallet", "discover", "weather"])
    assert "refreshed never" in result.output


def test_discover_help_says_server_only():
    result = runner.invoke(app, ["wallet", "discover", "--help"])
    assert "server" in re.sub(r"\s+", " ", result.output).lower()


def test_discover_without_query():
    with patch(
        "cli.commands.wallet.api_get", return_value=_resp(200, {"network": "eip155:84532", "services": []})
    ) as get:
        result = runner.invoke(app, ["wallet", "discover"])
    assert result.exit_code == 0, result.output
    assert get.call_args.kwargs["params"] == {"query": "", "limit": 20}
    assert "No services found" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_discover_json():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, DISCOVERED)):
        result = runner.invoke(app, ["wallet", "discover", "weather", "--json"])
    assert json.loads(result.output)["services"][0]["price_usd"] == "0.002"


def test_discover_error_exits_1():
    with patch("cli.commands.wallet.api_get", return_value=_resp(503, {"error": "discovery_unavailable"})):
        result = runner.invoke(app, ["wallet", "discover", "x"])
    assert result.exit_code == 1


ACCESS = {
    "access_id": "acc1",
    "mcp_source_id": "purchased-acc1",
    "adapter": "apify",
    "status": "active",
    "expires_at": "2026-10-18T00:00:00Z",
    "balance_usd": "0.75",
    "balance_status": "ok",
    "balance_observed_at": None,
    "sharing": {"everyone": False, "group_ids": ["g1"], "locked": False},
    "buying_agent_id": "a1",
    "funding_user_id": "u1",
    "purchase_id": "p1",
    "purchase_state": "settled",
    "tools": ["apify_search_actors"],
    "is_manager": True,
}
USAGE_ROW = {
    "key": "apify_search_actors",
    "total": 3,
    "started": 0,
    "ok": 2,
    "denied": 1,
    "upstream_error": 0,
    "timeout": 0,
    "cancelled": 0,
    "unknown": 0,
}


def test_cli_access_buy_share_usage():
    with patch("cli.commands.wallet.api_post", return_value=_resp(201, ACCESS)) as post:
        bought = runner.invoke(
            app,
            ["wallet", "access", "buy", "--amount", "1", "--purpose", "find actors", "--share", "group:g1"],
        )
    assert bought.exit_code == 0, bought.output
    assert post.call_args.args[0] == f"{_API}/access"
    body = post.call_args.kwargs["json"]
    assert body["adapter"] == "apify" and body["amount_usd"] == "1" and body["sharing"] == ["group:g1"]
    assert body["idempotency_key"] and body["quote_only"] is False and body["renew_access_id"] is None
    assert "acc1" in bought.output and "group:g1" in bought.output
    with patch("cli.commands.wallet.api_put", return_value=_resp(200, ACCESS)) as put:
        shared = runner.invoke(app, ["wallet", "access", "share", "acc1", "--share", "everyone", "--share", "self"])
    assert shared.exit_code == 0, shared.output
    put.assert_called_once_with(f"{_API}/access/acc1/sharing", json={"sharing": ["everyone", "self"]})
    usage = {"access_id": "acc1", "group_by": "tool", "since": None, "rows": [USAGE_ROW]}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, usage)) as get:
        used = runner.invoke(app, ["wallet", "access", "usage", "acc1", "--group-by", "tool", "--since", "2026-10-01"])
    assert used.exit_code == 0, used.output
    assert get.call_args.args[0] == f"{_API}/access/acc1/usage"
    assert get.call_args.kwargs["params"] == {"group_by": "tool", "since": "2026-10-01"}
    assert "apify_search_actors" in used.output and "ok=2" in used.output


def test_cli_access_buy_refusal_exits_2():
    with patch("cli.commands.wallet.api_post", return_value=_resp(402, {"error": "no_active_mandate"})):
        result = runner.invoke(app, ["wallet", "access", "buy", "--amount", "1", "--purpose", "p"])
    assert result.exit_code == 2
    assert "refused: no_active_mandate" in result.output


def test_cli_access_list_and_show():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {"accesses": [ACCESS]})) as get:
        listed = runner.invoke(app, ["wallet", "access", "list", "--adapter", "apify", "--limit", "5"])
    assert listed.exit_code == 0, listed.output
    assert get.call_args.kwargs["params"] == {"adapter": "apify", "limit": 5, "offset": 0}
    assert "acc1" in listed.output and "purchased-acc1" in listed.output and "source: server" in listed.output
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, ACCESS)) as get:
        shown = runner.invoke(app, ["wallet", "access", "show", "acc1", "--json"])
    assert get.call_args.args[0] == f"{_API}/access/acc1"
    assert json.loads(shown.output)["access_id"] == "acc1"
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, ACCESS)):
        plain = runner.invoke(app, ["wallet", "access", "show", "acc1"])
    assert "source: server" in plain.output


def test_cli_access_call_prints_result_and_reports_transport():
    out = {"ok": True, "access_id": "acc1", "usage_id": "u9", "result": {"text": "actor list"}, "truncated": False}
    with patch("cli.commands.wallet.api_post", return_value=_resp(200, out)) as post:
        result = runner.invoke(
            app, ["wallet", "access", "call", "apify_search_actors", "--arguments", '{"keywords": "maps"}']
        )
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == f"{_API}/access/tools/apify_search_actors/call"
    assert post.call_args.kwargs["json"] == {"arguments": {"keywords": "maps"}, "access_id": None}
    assert post.call_args.kwargs["headers"] == {"X-Agnes-Transport": "cli"}
    assert "actor list" in result.output


def test_cli_access_call_prints_error_code_and_exits_nonzero():
    with patch("cli.commands.wallet.api_post", return_value=_resp(404, {"error": "no_purchased_access"})):
        refused = runner.invoke(app, ["wallet", "access", "call", "apify_search_actors"])
    assert refused.exit_code == 2
    assert "error: no_purchased_access" in refused.output
    with patch("cli.commands.wallet.api_post", return_value=_resp(502, {"error": "upstream_error", "detail": "bad"})):
        failed = runner.invoke(app, ["wallet", "access", "call", "apify_search_actors"])
    assert failed.exit_code == 1
    assert "error: upstream_error — bad" in failed.output
    bad = runner.invoke(app, ["wallet", "access", "call", "apify_search_actors", "--arguments", "[1]"])
    assert bad.exit_code == 1


def test_cli_access_list_points_at_the_next_page():
    page = {"accesses": [ACCESS], "next_offset": 1}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, page)):
        listed = runner.invoke(app, ["wallet", "access", "list", "--limit", "1"])
    assert "--offset 1" in listed.output


def test_cli_access_paths_are_quoted():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, ACCESS)) as get:
        runner.invoke(app, ["wallet", "access", "show", "../finance/purchases"])
    assert get.call_args.args[0] == f"{_API}/access/..%2Ffinance%2Fpurchases"
    usage = {"access_id": "a", "group_by": "user", "since": None, "rows": []}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, usage)) as get:
        used = runner.invoke(app, ["wallet", "access", "usage", "a/b"])
    assert get.call_args.args[0] == f"{_API}/access/a%2Fb/usage"
    assert "source: server" in used.output
    with patch("cli.commands.wallet.api_put", return_value=_resp(200, ACCESS)) as put:
        runner.invoke(app, ["wallet", "access", "share", "a/b", "--share", "self"])
    assert put.call_args.args[0] == f"{_API}/access/a%2Fb/sharing"
    with patch("cli.commands.wallet.api_post", return_value=_resp(404, {"error": "access_tool_unknown"})) as post:
        runner.invoke(app, ["wallet", "access", "call", "x/../y"])
    assert post.call_args.args[0] == f"{_API}/access/tools/x%2F..%2Fy/call"


@pytest.mark.parametrize(
    "code,hint",
    [
        ("access_not_found", "agnes wallet access list"),
        ("no_purchased_access", "agnes wallet access buy"),
        ("access_tool_unknown", "agnes wallet access show"),
    ],
)
def test_cli_access_not_found_hints_the_next_step(code, hint):
    with patch("cli.commands.wallet.api_post", return_value=_resp(404, {"error": code})):
        result = runner.invoke(app, ["wallet", "access", "call", "apify_search_actors"])
    assert result.exit_code == 2
    assert hint in result.output


def test_cli_access_usage_rejects_unknown_group_by_and_renders_validation_errors():
    rejected = runner.invoke(app, ["wallet", "access", "usage", "acc1", "--group-by", "bogus"])
    assert rejected.exit_code == 2
    invalid = {"detail": [{"loc": ["query", "since"], "msg": "Input should be a valid datetime"}]}
    with patch("cli.commands.wallet.api_get", return_value=_resp(422, invalid)):
        result = runner.invoke(app, ["wallet", "access", "usage", "acc1", "--since", "yesterday"])
    assert result.exit_code == 2
    assert "Input should be a valid datetime" in result.output
    assert "[{" not in result.output


def test_cli_access_call_help_names_the_lost_connection_exit():
    result = runner.invoke(app, ["wallet", "access", "call", "--help"])
    assert "exit 3" in result.output


PURCHASES_PAGE = {
    "scope": {"kind": "person", "agent_id": None},
    "purchases": [
        {
            "purchase_id": "p1",
            "reserved_at": "2026-10-05T10:00:00Z",
            "resolved_at": None,
            "agent": {"id": "ag1", "name": "A", "deleted": False},
            "mandate_id": "m1",
            "merchant": {"id": "mer1", "display_name": "Weather Co", "origin": "https://w.example", "untrusted": True},
            "resource_url": "https://w.example/data",
            "purpose": "forecast",
            "amount_usd": "0.050000",
            "payment_state": "settled",
            "delivery_outcome": "response_received",
            "refusal": None,
            "kind": "fetch",
        }
    ],
    "totals": {"purchases": 1, "settled_usd": "0.050000", "outstanding_usd": "0.000000", "outstanding_purchases": 0},
    "next_cursor": None,
    "last_page": True,
    "applied_filters": {},
    "untrusted_fields": [],
    "as_of": "2026-10-06T00:00:00Z",
}


def test_purchases_sends_filters_and_prints_scope_totals_and_delivery():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, PURCHASES_PAGE)) as get:
        result = runner.invoke(
            app,
            ["wallet", "purchases", "--agent", "ag1", "--since", "2026-10-01T00:00:00Z", "--status", "settled", "--limit", "5"],
        )
    assert result.exit_code == 0, result.output
    assert get.call_args.args[0] == f"{_API}/my/purchases"
    assert get.call_args.kwargs["params"] == {
        "limit": 5,
        "agent": "ag1",
        "since": "2026-10-01T00:00:00Z",
        "status": "settled",
    }
    assert "everything you funded" in result.output
    assert "settled $0.050000" in result.output
    assert "delivery=response_received" in result.output
    assert "Weather Co" in result.output


def test_purchases_json_and_agent_scope_label():
    page = {**PURCHASES_PAGE, "scope": {"kind": "agent", "agent_id": "ag1"}}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, page)):
        text = runner.invoke(app, ["wallet", "purchases"])
        raw = runner.invoke(app, ["wallet", "purchases", "--json"])
    assert "only agent ag1" in text.output
    assert json.loads(raw.output)["scope"]["kind"] == "agent"


def _page(n, next_cursor=None):
    row = dict(PURCHASES_PAGE["purchases"][0], purchase_id=f"p{n}")
    return {**PURCHASES_PAGE, "purchases": [row], "next_cursor": next_cursor, "last_page": next_cursor is None}


def test_purchases_cursor_is_sent_and_next_page_command_is_printed():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, _page(1, "CUR2"))) as get:
        result = runner.invoke(
            app, ["wallet", "purchases", "--cursor", "CUR1", "--status", "settled", "--agent", "ag1", "--limit", "5"]
        )
    assert get.call_args.kwargs["params"]["cursor"] == "CUR1"
    assert "next_cursor: CUR2" in result.output
    assert "agnes wallet purchases --cursor CUR2" in result.output
    assert "--status settled" in result.output and "--agent ag1" in result.output and "--limit 5" in result.output


def test_purchases_json_includes_next_cursor():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, _page(1, "CUR2"))):
        raw = runner.invoke(app, ["wallet", "purchases", "--json"])
    assert json.loads(raw.output)["next_cursor"] == "CUR2"


def test_purchases_all_pages_with_filters_preserved_and_merges_rows():
    pages = [_resp(200, _page(1, "C2")), _resp(200, _page(2, "C3")), _resp(200, _page(3))]
    with patch("cli.commands.wallet.api_get", side_effect=pages) as get:
        result = runner.invoke(app, ["wallet", "purchases", "--all", "--status", "settled", "--json"])
    assert result.exit_code == 0, result.output
    calls = [c.kwargs["params"] for c in get.call_args_list]
    assert [c.get("cursor") for c in calls] == [None, "C2", "C3"]
    assert all(c["status"] == "settled" for c in calls)
    body = json.loads(result.output)
    assert [p["purchase_id"] for p in body["purchases"]] == ["p1", "p2", "p3"]
    assert body["next_cursor"] is None and body["last_page"] is True


def test_purchases_all_is_capped_and_hands_back_the_cursor():
    pages = [_resp(200, _page(i, f"C{i + 1}")) for i in range(1, 40)]
    with patch("cli.commands.wallet.api_get", side_effect=pages) as get:
        result = runner.invoke(app, ["wallet", "purchases", "--all", "--max-total", "3", "--json"])
    assert get.call_count == 3
    body = json.loads(result.output)
    assert len(body["purchases"]) == 3 and body["next_cursor"] == "C4" and body["last_page"] is False


def test_purchases_max_total_is_a_strict_cap():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, _page(1, "C2"))) as get:
        result = runner.invoke(app, ["wallet", "purchases", "--all", "--max-total", "1", "--json"])
    assert result.exit_code == 0, result.output
    assert get.call_count == 1
    assert get.call_args.kwargs["params"]["limit"] == 1


def test_purchases_error_exits_nonzero():
    resp = _resp(404, {"detail": {"kind": "wallet_disabled"}})
    with patch("cli.commands.wallet.api_get", return_value=resp):
        result = runner.invoke(app, ["wallet", "purchases"])
    assert result.exit_code == 1


def _update(*args, current=None, patched=None):
    listing = _resp(200, [dict(MANDATE, revision=4)] if current is None else current)
    with (
        patch("cli.commands.wallet.api_get", return_value=listing) as get,
        patch("cli.commands.wallet.api_patch", return_value=patched or _resp(200, dict(MANDATE, revision=5))) as patch_,
    ):
        result = runner.invoke(app, ["wallet", "mandate", "update", "m1", *args])
    return result, get, patch_


def test_update_fetches_the_revision_and_patches_only_what_changed():
    result, _get, patch_ = _update("--task", "Buy hourly weather data", "--amount", "8")
    assert result.exit_code == 0, result.output
    assert patch_.call_args.args[0] == f"{_API}/mandates/m1"
    assert patch_.call_args.kwargs["json"] == {
        "task": "Buy hourly weather data",
        "amount_usd": "8",
        "expected_revision": 4,
    }
    assert "revision 5" in result.output


def test_update_no_cap_sends_an_explicit_null():
    result, _get, patch_ = _update("--no-cap")
    assert result.exit_code == 0, result.output
    assert patch_.call_args.kwargs["json"] == {"per_purchase_cap_usd": None, "expected_revision": 4}


def test_update_explicit_revision_skips_the_lookup():
    result, get, patch_ = _update("--cap", "2", "--expected-revision", "9", "--expires-in-days", "30")
    assert result.exit_code == 0, result.output
    get.assert_not_called()
    assert patch_.call_args.kwargs["json"] == {
        "per_purchase_cap_usd": "2",
        "expires_in_days": 30,
        "expected_revision": 9,
    }


def test_update_rejects_cap_with_no_cap_and_empty_edits():
    both, _g, patch_ = _update("--cap", "1", "--no-cap")
    assert both.exit_code == 1 and "either --cap or --no-cap" in both.output
    empty, _g, _p = _update()
    assert empty.exit_code == 1 and "nothing to change" in empty.output
    patch_.assert_not_called()


def test_update_unknown_mandate_in_my_list_fails():
    result, _get, patch_ = _update("--amount", "8", current=[])
    assert result.exit_code == 1
    patch_.assert_not_called()


CONFLICT = _resp(409, {"detail": {"code": "mandate_revision_conflict", "message": "reload it"}})


def _conflict(*args, current):
    result, get, patch_ = _update("--expected-revision", "4", *args, current=[current], patched=CONFLICT)
    return result, get, patch_


def test_update_conflict_whose_values_already_match_is_reported_as_applied():
    applied = dict(MANDATE, revision=5, amount_usd="8.00", task="Buy hourly weather data", per_purchase_cap_usd="2")
    result, get, patch_ = _conflict(
        "--amount", "8", "--task", "  Buy hourly weather data ", "--cap", "2", current=applied
    )
    assert result.exit_code == 0, result.output
    assert "Already applied (revision 5)" in result.output
    get.assert_called_once()
    patch_.assert_called_once()


def test_update_conflict_json_prints_the_current_mandate():
    applied = dict(MANDATE, revision=5, amount_usd="8")
    result, _get, _p = _conflict("--amount", "8", "--json", current=applied)
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["revision"] == 5


def test_update_conflict_with_no_cap_matches_a_removed_cap():
    applied = dict(MANDATE, revision=6, per_purchase_cap_usd=None)
    result, _get, _p = _conflict("--no-cap", current=applied)
    assert result.exit_code == 0, result.output
    assert "Already applied (revision 6)" in result.output


def test_update_conflict_with_different_values_shows_the_current_ones_and_fails():
    other = dict(MANDATE, revision=5, amount_usd="9", task="somebody else's task")
    result, _get, _p = _conflict("--amount", "8", current=other)
    assert result.exit_code == 1
    assert "revision 5" in result.output and "somebody else's task" in result.output
    assert "Re-run" in result.output
    assert "Already applied" not in result.output


def test_update_conflict_on_expiry_matches_within_an_hour_only():
    soon = (datetime.now(UTC) + timedelta(days=30, minutes=-10)).isoformat()
    later = (datetime.now(UTC) + timedelta(days=20)).isoformat()
    matched, _g, _p = _conflict("--expires-in-days", "30", current=dict(MANDATE, revision=5, expires_at=soon))
    assert matched.exit_code == 0 and "Already applied" in matched.output
    missed, _g, _p = _conflict("--expires-in-days", "30", current=dict(MANDATE, revision=5, expires_at=later))
    assert missed.exit_code == 1


def test_update_looks_the_mandate_up_by_id_not_by_scanning_the_list():
    _result, get, _p = _update("--amount", "8")
    assert get.call_args.kwargs["params"] == {"mandate_id": "m1", "limit": 1}


def test_update_lookup_ignores_rows_of_other_mandates():
    result, _get, patch_ = _update("--amount", "8", current=[dict(MANDATE, id="m2", revision=3)])
    assert result.exit_code == 1
    patch_.assert_not_called()


def test_update_conflict_uses_the_mandate_the_server_embedded_without_a_lookup():
    applied = dict(MANDATE, revision=5, amount_usd="8")
    body = _resp(409, {"detail": {"code": "mandate_revision_conflict", "mandate": applied}})
    result, get, _p = _update("--expected-revision", "4", "--amount", "8", patched=body)
    assert result.exit_code == 0, result.output
    assert "Already applied (revision 5)" in result.output
    get.assert_not_called()


@pytest.mark.parametrize(
    "current",
    [
        dict(MANDATE, revision=5, amount_usd="8", status="revoked"),
        dict(MANDATE, revision=5, amount_usd="8", expires_at="2020-01-01T00:00:00Z"),
    ],
)
def test_update_conflict_on_an_inactive_mandate_is_not_reported_as_applied(current):
    result, _get, _p = _conflict("--amount", "8", current=current)
    assert result.exit_code == 1
    assert "no longer active" in result.output
    assert "Already applied" not in result.output


def test_update_conflict_when_the_mandate_vanished_fails():
    result, _get, _p = _update("--expected-revision", "4", "--amount", "8", current=[], patched=CONFLICT)
    assert result.exit_code == 1


def test_update_other_errors_still_print_the_server_message():
    refused = _resp(409, {"detail": {"code": "purchase_in_flight", "message": "retry in a moment"}})
    result, _get, _p = _update("--expected-revision", "4", "--amount", "8", patched=refused)
    assert result.exit_code == 1
    assert "retry in a moment" in result.output


WINDOW = {"authorization_ceiling_seconds": 900, "authorization_ceiling_error": None}
BROKEN_WINDOW = {
    "authorization_ceiling_seconds": None,
    "authorization_ceiling_error": "wallet.authorization_validity_seconds must be a whole number of seconds above 0",
}


@pytest.mark.parametrize(("seconds", "shown"), [(900, "window<=15m"), (90, "window<=90s"), (7200, "window<=2h")])
def test_mandate_list_shows_the_payment_window_for_new_payments(seconds, shown):
    row = {**MANDATE, **WINDOW, "authorization_ceiling_seconds": seconds}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [row])):
        result = runner.invoke(app, ["wallet", "mandate", "list"])
    assert result.exit_code == 0, result.output
    assert f"{shown} (new payments)" in result.output


def test_mandate_list_says_when_the_payment_window_is_misconfigured():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [{**MANDATE, **BROKEN_WINDOW}])):
        result = runner.invoke(app, ["wallet", "mandate", "list"])
    assert "window misconfigured" in result.output


def test_mandate_list_json_carries_the_raw_window():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [{**MANDATE, **WINDOW}])):
        result = runner.invoke(app, ["wallet", "mandate", "list", "--json"])
    assert json.loads(result.output)[0]["authorization_ceiling_seconds"] == 900


def test_status_prints_the_payment_window_for_new_payments():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **WINDOW})):
        result = runner.invoke(app, ["wallet", "status"])
    assert "Payment window for new payments: up to 15m" in result.output


def test_status_prints_the_window_error():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **BROKEN_WINDOW})):
        result = runner.invoke(app, ["wallet", "status"])
    assert "Payment window for new payments: unavailable" in result.output
    assert "wallet.authorization_validity_seconds" in result.output


def test_status_json_carries_the_raw_window():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {**STATUS, **WINDOW})):
        result = runner.invoke(app, ["wallet", "status", "--json"])
    assert json.loads(result.output)["authorization_ceiling_seconds"] == 900


def test_status_from_an_older_server_prints_no_window():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, STATUS)):
        result = runner.invoke(app, ["wallet", "status"])
    assert "Payment window" not in result.output


def test_create_sends_the_spenders():
    with patch("cli.commands.wallet.api_post", return_value=_resp(201, MANDATE)) as post:
        result = runner.invoke(
            app,
            [
                "wallet", "mandate", "create", "--agent", "a1", "--amount", "5", "--task", "buy data",
                "--spender", "user:ada@example.com", "--spender", "group:g1",
            ],
        )
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"]["spenders"] == [
        {"type": "user", "id": "ada@example.com"},
        {"type": "group", "id": "g1"},
    ]


def test_update_replaces_the_spenders_and_no_spenders_empties_them():
    result, _get, patch_ = _update("--spender", "user:ada@example.com")
    assert result.exit_code == 0, result.output
    assert patch_.call_args.kwargs["json"] == {
        "spenders": [{"type": "user", "id": "ada@example.com"}],
        "expected_revision": 4,
    }
    emptied, _g, patch_ = _update("--no-spenders")
    assert emptied.exit_code == 0, emptied.output
    assert patch_.call_args.kwargs["json"] == {"spenders": [], "expected_revision": 4}


def test_update_rejects_a_malformed_spender_and_spender_with_no_spenders():
    bad, _g, patch_ = _update("--spender", "ada@example.com")
    assert bad.exit_code == 1 and "user:<email or id> or group:<id>" in bad.output
    both, _g, _p = _update("--spender", "group:g1", "--no-spenders")
    assert both.exit_code == 1 and "either --spender or --no-spenders" in both.output
    patch_.assert_not_called()


def test_list_shows_the_spenders():
    row = dict(MANDATE, revision=1, spenders=[{"type": "user", "id": "u2", "name": "Ada"}])
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, [row])):
        result = runner.invoke(app, ["wallet", "mandate", "list"])
    assert result.exit_code == 0 and "spenders=[user:Ada]" in result.output


def test_funding_prints_who_pays_and_the_switch_notice():
    body = {"source": "shared", "payer_name": "Grace", "mandate_id": None, "notice": "paid from Grace's budget"}
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["wallet", "funding", "--agent", "a1"])
    assert result.exit_code == 0, result.output
    assert get.call_args.args[0] == f"{_API}/funding" and get.call_args.kwargs["params"] == {"agent_id": "a1"}
    assert "Grace's shared budget pays" in result.output and "paid from Grace's budget" in result.output


def test_funding_none_says_what_to_do():
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, {"source": "none"})):
        result = runner.invoke(app, ["wallet", "funding", "--agent", "a1"])
    assert "ask the agent owner to share" in result.output


def test_status_for_a_shared_budget_shows_no_balance():
    status = {
        "funding": {"source": "shared", "payer_name": "Grace"},
        "mandate_id": None,
        "task": "research",
        "remaining_usd": None,
        "outstanding_usd": None,
        "recent": [],
    }
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, status)):
        result = runner.invoke(app, ["wallet", "status"])
    assert result.exit_code == 0, result.output
    assert "Grace's shared budget" in result.output and "Remaining" not in result.output


def test_already_applied_recognises_an_email_spender_by_the_canonical_id():
    from cli.commands.wallet import _already_applied

    current = dict(MANDATE, spenders=[{"type": "user", "id": "u2", "name": "Bea", "email": "bea@example.com"}])
    body = {"spenders": [{"type": "user", "id": "Bea@Example.com"}]}
    assert _already_applied(body, current) is True
    assert _already_applied({"spenders": [{"type": "user", "id": "other@example.com"}]}, current) is False
