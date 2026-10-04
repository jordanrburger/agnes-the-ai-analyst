import json
import re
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
