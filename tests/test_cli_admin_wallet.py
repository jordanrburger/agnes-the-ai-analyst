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


_FIN = "/api/v1/wallet"
PERSON = {"id": "u1", "name": "User One", "email": "u1@example.com", "deleted": False}
GONE = {"id": "u9", "name": None, "email": None, "deleted": True}
AGENT = {"id": "a1", "name": "Researcher", "deleted": False}
AS_OF = "2026-10-04T10:00:00Z"


def _exposure(scope="wallet", entity="w1", reserved="0.000001", signed="2", count=3):
    return {
        "scope": scope,
        "id": entity,
        "reserved_usd": reserved,
        "signed_usd": signed,
        "count": count,
        "as_of": AS_OF,
    }


def _wallet_state(status, reason=None):
    return {
        "id": "w1",
        "address": ADDR,
        "network": "base-sepolia",
        "status": status,
        "status_changed_by": PERSON if reason else None,
        "status_changed_at": AS_OF if reason else None,
        "status_reason": reason,
        "scan_halted_reason": None,
    }


def _control(before, after, *, current=True):
    return {
        "before": before,
        "after": after,
        "exposure_before": _exposure(reserved="5", signed="1", count=2),
        "exposure": _exposure(),
        "after_is_current": current,
    }


_OVERVIEW = {
    "address": ADDR,
    "network": "base-sepolia",
    "funds": "test",
    "asset": "USDC",
    "chain_id": 84532,
    "status": "frozen",
    "status_changed_by": PERSON,
    "status_changed_at": AS_OF,
    "status_reason": "incident",
    "current": {
        "as_of": AS_OF,
        "ledger_balance_usd": "40.000001",
        "ledger_unknown_reason": None,
        "available_usd": "35",
        "pending_usd": "5.000001",
        "pending_count": 2,
        "signed_pending_usd": "1",
        "signed_count": 1,
    },
    "chain": {"balance_usd": "42", "error": None, "observed_at": "2026-10-04T09:59:00Z"},
    "reconciliation": {
        "status": "delayed",
        "checked_at": "2026-10-04T09:00:00Z",
        "cursor_block": 7,
        "halted_reason": None,
        "checked_through": "2026-10-03T15:00:00Z",
        "failure": "provider_refused_range",
        "failure_detail": "eth_getLogs: HTTP 413",
        "failed_at": "2026-10-03T15:20:00Z",
    },
    "settled_today_usd": "1",
    "settled_month_usd": "3",
    "period_basis": "reservation_date",
    "timezone": "UTC",
    "last_deposit": None,
    "low_balance_threshold_usd": "10",
    "action_truncated": False,
    "activity_truncated": False,
    "can_manage_notices": True,
    "activity_items": [
        {
            "source": "notice",
            "key": "notice:n1",
            "incident_key": "notice:wallet.topup:wallet:w1",
            "notice_id": "n1",
            "kind": "wallet.topup",
            "severity": "info",
            "workflow": "activity",
            "status": "open",
            "title": "Agent Wallet topped up",
            "message": "5 USD arrived in the Agent Wallet.",
            "created_at": "2026-10-04T09:00:00Z",
            "resolved_automatically": False,
        }
    ],
    "action_items": [
        {
            "source": "live",
            "key": "reconciliation_stale:wallet:w1",
            "incident_key": "reconciliation_stale:wallet:w1",
            "kind": "reconciliation_stale",
            "severity": "warning",
            "entity_type": "wallet",
            "entity_id": "w1",
            "title": "Reconciliation is delayed",
            "detail": "Last checked 60 minutes ago",
            "action_label": "Open reconciliation",
            "action_href": "/wallet/reconciliation",
            "since": None,
        }
    ],
    "can_control": True,
}


def test_overview_prints_current_chain_attention_and_reconciliation():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _OVERVIEW)) as get:
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    get.assert_called_once_with(f"{_FIN}/overview")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "frozen by User One <u1@example.com>" in out and "incident" in out
    assert "ledger balance: $40.000001" in out
    assert "available: $35" in out
    assert "pending: $5.000001 (2 purchases; $1 signed in 1)" in out
    assert "chain balance: $42 (observed 2026-10-04T09:59:00Z)" in out
    assert "reconciliation: delayed" in out and "block 7" in out
    assert "payments checked through 2026-10-03T15:00:00Z" in out
    assert "last scan failed since 2026-10-03T15:20:00Z: provider_refused_range (eth_getLogs: HTTP 413)" in out
    assert "needs action:" in out and "Reconciliation is delayed" in out
    assert "recent activity:" in out and "5 USD arrived in the Agent Wallet." in out
    assert out.rstrip().endswith("source: server")


def test_overview_truncation_hint_is_lane_specific():
    body = {**_OVERVIEW, "action_truncated": True, "activity_truncated": True}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    assert result.exit_code == 0, result.output
    assert "`agnes admin wallet notices --status unresolved`" in result.output
    assert "list them with `agnes admin wallet notices`" in result.output


def test_overview_unknown_figures_are_never_zero():
    body = {
        **_OVERVIEW,
        "current": {
            **_OVERVIEW["current"],
            "ledger_balance_usd": None,
            "ledger_unknown_reason": "no_journal_entries",
            "available_usd": None,
        },
        "chain": {"balance_usd": None, "error": "chain_unavailable", "observed_at": None},
    }
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    assert "ledger balance: unknown (no_journal_entries)" in result.output
    assert "available: unknown (no_journal_entries)" in result.output
    assert "chain balance: unknown (chain_unavailable)" in result.output
    assert "$0" not in result.output


def test_overview_json():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _OVERVIEW)):
        result = runner.invoke(app, ["admin", "wallet", "overview", "--json"])
    assert json.loads(result.output)["current"]["pending_usd"] == "5.000001"


def _purchase(pid="p1", amount="1.5", user=PERSON):
    return {
        "id": pid,
        "reserved_at": "2026-10-02T10:00:00Z",
        "resolved_at": None,
        "funding_user": user,
        "agent": AGENT,
        "mandate_id": "m1",
        "merchant": {"id": "mer1", "origin": "https://m.example", "display_name": None},
        "url": "https://m.example/data",
        "purpose": "research",
        "amount_usd": amount,
        "payment_state": "settled",
        "delivery_outcome": "response_received",
        "refusal": None,
        "tx_hash": "0xabc",
        "network": "base-sepolia",
    }


def _page(rows, cursor=None, total=None):
    return {
        "purchases": rows,
        "next_cursor": cursor,
        "last_page": cursor is None,
        "total": len(rows) if total is None else total,
        "applied_filters": {},
        "sort": "reserved_at",
        "order": "desc",
        "timezone": "UTC",
        "as_of": AS_OF,
    }


def test_purchases_passes_filters_and_prints_readable_rows():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _page([_purchase()], "c2", 9))) as get:
        result = runner.invoke(
            app,
            [
                "admin",
                "wallet",
                "purchases",
                "--user",
                "u1",
                "--state",
                "settled",
                "--state",
                "signed",
                "--since",
                "2026-10-01T00:00:00Z",
                "--until",
                "2026-10-02T00:00:00Z",
                "--sort",
                "amount",
                "--order",
                "asc",
                "--cursor",
                "c1",
                "--limit",
                "5",
            ],
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/purchases",
        params={
            "user_id": "u1",
            "state": ["settled", "signed"],
            "since": "2026-10-01T00:00:00Z",
            "until": "2026-10-02T00:00:00Z",
            "sort": "amount",
            "order": "asc",
            "cursor": "c1",
            "limit": 5,
        },
    )
    out = result.output
    assert "p1" in out and "$1.5" in out and "settled" in out and "response_received" in out
    assert "User One <u1@example.com>" in out and "Researcher" in out and "https://m.example" in out
    assert "1 of 9" in out and "--cursor c2" in out
    assert out.rstrip().endswith("source: server")


def test_purchases_deleted_person_keeps_the_id():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _page([_purchase(user=GONE)]))):
        result = runner.invoke(app, ["admin", "wallet", "purchases"])
    assert "deleted user (u9)" in result.output
    assert "last page" in result.output


def test_purchases_all_follows_cursor():
    pages = [_resp(200, _page([_purchase("p1")], "c2", 2)), _resp(200, _page([_purchase("p2")], None, 2))]
    with patch("cli.commands.admin_wallet.api_get", side_effect=pages) as get:
        result = runner.invoke(app, ["admin", "wallet", "purchases", "--all", "--limit", "1", "--json"])
    assert result.exit_code == 0, result.output
    assert [c.kwargs["params"].get("cursor") for c in get.call_args_list] == [None, "c2"]
    body = json.loads(result.output)
    assert [r["id"] for r in body["purchases"]] == ["p1", "p2"]
    assert body["last_page"] is True and body["total"] == 2


def test_purchases_all_discloses_when_the_pages_were_read():
    later = {**_page([_purchase("p2")], None, 2), "as_of": "2026-10-04T10:05:00Z"}
    pages = [_resp(200, _page([_purchase("p1")], "c2", 2)), _resp(200, later)]
    with patch("cli.commands.admin_wallet.api_get", side_effect=pages):
        text = runner.invoke(app, ["admin", "wallet", "purchases", "--all"])
    with patch(
        "cli.commands.admin_wallet.api_get",
        side_effect=[_resp(200, _page([_purchase("p1")], "c2", 2)), _resp(200, later)],
    ):
        as_json = runner.invoke(app, ["admin", "wallet", "purchases", "--all", "--json"])
    assert f"pages read between {AS_OF} and 2026-10-04T10:05:00Z" in text.output
    body = json.loads(as_json.output)
    assert body["first_as_of"] == AS_OF and body["as_of"] == "2026-10-04T10:05:00Z"


@pytest.mark.parametrize("command", ["purchases", "ledger"])
def test_csv_refuses_json(command):
    with patch("cli.commands.admin_wallet.get_client") as client:
        result = runner.invoke(app, ["admin", "wallet", command, "--csv", "--json"])
    assert result.exit_code == 2
    client.assert_not_called()


def test_exposure_not_found_hints_the_lists():
    resp = _resp(404, {"detail": {"code": "exposure_scope_not_found"}})
    with patch("cli.commands.admin_wallet.api_get", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "exposure", "--scope", "user", "--id", "nobody"])
    assert result.exit_code == 1
    assert "agnes admin wallet funding-users" in result.output


def test_allowance_set_not_found_hints_people():
    resp = _resp(404, {"detail": {"code": "user_not_found"}})
    with patch("cli.commands.admin_wallet.api_put", return_value=resp):
        result = runner.invoke(
            app, ["admin", "wallet", "allowance", "set", "x@example.com", "--daily", "1", "--monthly", "2"]
        )
    assert result.exit_code == 1
    assert "agnes admin wallet people" in result.output


def test_untrusted_text_reaches_the_terminal_without_control_characters():
    hostile = "ok\x1b[31mred\x07\x9bend\nnext"
    detail = {
        **_DETAIL,
        "purpose": hostile,
        "refusal": hostile,
        "url": hostile,
        "expected_deliverable": hostile,
        "agent": {**AGENT, "name": hostile},
        "timeline": [{"event": "refused", "at": AS_OF, "detail": hostile}],
    }
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, detail)):
        result = runner.invoke(app, ["admin", "wallet", "purchase", "p1"])
        as_json = runner.invoke(app, ["admin", "wallet", "purchase", "p1", "--json"])
    assert result.exit_code == 0, result.output
    assert "\x1b" not in result.stdout and "\x07" not in result.stdout and "\x9b" not in result.stdout
    assert "ok[31mredend next" in result.stdout
    assert json.loads(as_json.output)["purpose"] == hostile


def test_overview_attention_text_without_control_characters():
    item = {**_OVERVIEW["action_items"][0], "title": "a\x1b]0;x\x07b", "detail": "c\rd"}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, {**_OVERVIEW, "action_items": [item]})):
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    assert "\x1b" not in result.stdout and "\r" not in result.stdout
    assert "a]0;xb: c d" in result.stdout


def test_purchases_all_refuses_csv():
    result = runner.invoke(app, ["admin", "wallet", "purchases", "--all", "--csv"])
    assert result.exit_code != 0


class _Stream:
    def __init__(self, status_code=200, chunks=(b"",), headers=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = chunks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield from self._chunks

    def read(self):
        return b"".join(self._chunks)


class _StreamClient:
    def __init__(self, stream):
        self.stream_obj = stream
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return self.stream_obj


def test_purchases_csv_streams_and_reports_filters_and_as_of_on_stderr():
    stream = _Stream(chunks=(b"purchase_id,amount_usd\n", b"p1,0.000001\n"), headers={"X-Export-As-Of": AS_OF})
    client = _StreamClient(stream)
    with patch("cli.commands.admin_wallet.get_client", return_value=client):
        result = runner.invoke(app, ["admin", "wallet", "purchases", "--user", "u1", "--csv"])
    assert result.exit_code == 0, result.output
    method, path, kwargs = client.calls[0]
    assert (method, path) == ("GET", f"{_FIN}/finance/purchases")
    assert kwargs["params"] == {"user_id": "u1", "format": "csv"}
    assert result.stdout == "purchase_id,amount_usd\np1,0.000001\n"
    assert '"user_id": "u1"' in result.stderr and AS_OF in result.stderr


def test_purchases_csv_error_exits_nonzero():
    client = _StreamClient(_Stream(status_code=403, chunks=(b'{"detail": "nope"}',)))
    with patch("cli.commands.admin_wallet.get_client", return_value=client):
        result = runner.invoke(app, ["admin", "wallet", "purchases", "--csv"])
    assert result.exit_code == 1


_DETAIL = {
    **_purchase(),
    "expected_deliverable": "a dataset",
    "mandate": {
        "id": "m1",
        "task": "research",
        "amount_usd": "10",
        "period": "none",
        "expires_at": None,
        "status": "active",
    },
    "timeline": [
        {"event": "reserved", "at": "2026-10-02T10:00:00Z", "detail": None},
        {"event": "signed", "at": None, "detail": None},
    ],
    "settlement": {
        "tx_hash": "0xabc",
        "block_number": 9,
        "block_time": AS_OF,
        "explorer_url": "https://sepolia.basescan.org/tx/0xabc",
    },
    "delivery": {
        "outcome": "response_received",
        "response_status": 200,
        "body_retained": True,
        "body_bytes": 12,
        "truncated": False,
    },
    "technical": {
        "session_id": "s1",
        "turn_id": "t1",
        "method": "GET",
        "request_sha256": "aa",
        "response_sha256": "bb",
        "nonce": "0x1",
        "valid_before": None,
        "send_attempts": 1,
    },
}


def test_purchase_detail_prints_timeline_and_settlement():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _DETAIL)) as get:
        result = runner.invoke(app, ["admin", "wallet", "purchase", "p1"])
    get.assert_called_once_with(f"{_FIN}/finance/purchases/p1")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "signed  time not recorded" in out
    assert "https://sepolia.basescan.org/tx/0xabc" in out
    assert "response_received" in out and "a dataset" in out


def test_purchase_detail_not_found_hints_the_list():
    resp = _resp(404, {"detail": {"code": "purchase_not_found"}})
    with patch("cli.commands.admin_wallet.api_get", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "purchase", "nope"])
    assert result.exit_code == 1
    assert "agnes admin wallet purchases" in result.output


_RECON = {
    "period": {
        "since": "2026-10-01T00:00:00Z",
        "until": "2026-11-01T00:00:00Z",
        "timezone": "UTC",
        "basis": "chain_date",
        "as_of": AS_OF,
        "complete": False,
        "reconciled_through": "2026-10-20T08:00:00Z",
        "opening_usd": None,
        "opening_unknown_reason": "no_journal_entries_before_bound",
        "deposits_usd": "50",
        "deposit_count": 1,
        "settled_outflows_usd": "0.000001",
        "settled_count": 1,
        "unexplained_outflows_usd": "0",
        "unexplained_count": 0,
        "adjustments_usd": "0",
        "closing_ledger_usd": "49.999999",
        "closing_unknown_reason": None,
        "recorded_basis_entries": 2,
        "bridge": {
            "reserved_in_period_settled_usd": "0.000001",
            "settled_in_period_usd": "0.000001",
            "reserved_before_settled_in_usd": "0",
            "reserved_in_settled_after_usd": "0",
            "reserved_in_still_pending_usd": "1",
        },
    },
    "current": {
        "as_of": AS_OF,
        "ledger_balance_usd": "49.999999",
        "ledger_unknown_reason": None,
        "pending_usd": "1",
        "pending_count": 1,
        "signed_pending_usd": "0",
        "signed_count": 0,
        "available_usd": "48.999999",
        "chain_balance_usd": None,
        "chain_observed_at": None,
        "chain_error": "not_configured",
        "unreconciled_difference_usd": None,
        "unreconciled_difference_unknown_reason": "chain_balance_unknown",
        "reconciled_through_block": 7,
        "scan_checked_at": AS_OF,
        "reconciliation_status": "current",
        "halted_reason": None,
        "checked_through": AS_OF,
        "scan_failure": None,
        "scan_failed_at": None,
    },
    "asset": "USDC",
    "network": "base-sepolia",
}


def test_reconciliation_passes_period_and_shows_unknowns():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _RECON)) as get:
        result = runner.invoke(
            app,
            ["admin", "wallet", "reconciliation", "--since", "2026-10-01T00:00:00Z", "--until", "2026-11-01T00:00:00Z"],
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/reconciliation", params={"since": "2026-10-01T00:00:00Z", "until": "2026-11-01T00:00:00Z"}
    )
    out = result.output
    assert "opening: unknown (no_journal_entries_before_bound)" in out
    assert "settled outflows: $0.000001 (1)" in out
    assert "period incomplete; reconciled through 2026-10-20T08:00:00Z" in out
    assert "recorded-time entries: 2" in out
    assert "chain balance: unknown (not_configured)" in out
    assert "unreconciled difference: unknown (chain_balance_unknown)" in out
    assert "unexplained difference" not in out


def test_reconciliation_json_defaults():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _RECON)) as get:
        result = runner.invoke(app, ["admin", "wallet", "reconciliation", "--json"])
    get.assert_called_once_with(f"{_FIN}/finance/reconciliation", params={})
    assert json.loads(result.output)["network"] == "base-sepolia"


def _ledger_page(entries, cursor=None):
    return {
        "entries": entries,
        "next_cursor": cursor,
        "last_page": cursor is None,
        "total": 3,
        "applied_filters": {},
        "timezone": "UTC",
        "as_of": AS_OF,
    }


_ENTRY = {
    "id": "j1",
    "occurred_at": AS_OF,
    "recorded_at": AS_OF,
    "time_basis": "recorded",
    "kind": "purchase",
    "amount_usd": "-0.000001",
    "purchase_id": "p1",
    "tx_hash": "0xabc",
    "explorer_url": None,
}


def test_ledger_passes_filters_and_prints_entries():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _ledger_page([_ENTRY], "c2"))) as get:
        result = runner.invoke(app, ["admin", "wallet", "ledger", "--kind", "purchase", "--limit", "1"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/ledger", params={"kind": "purchase", "limit": 1})
    assert "-0.000001" in result.output and "recorded" in result.output and "--cursor c2" in result.output


def test_ledger_all_follows_cursor():
    pages = [_resp(200, _ledger_page([_ENTRY], "c2")), _resp(200, _ledger_page([{**_ENTRY, "id": "j2"}]))]
    with patch("cli.commands.admin_wallet.api_get", side_effect=pages) as get:
        result = runner.invoke(app, ["admin", "wallet", "ledger", "--all", "--json"])
    assert [c.kwargs["params"].get("cursor") for c in get.call_args_list] == [None, "c2"]
    assert [e["id"] for e in json.loads(result.output)["entries"]] == ["j1", "j2"]


def test_ledger_csv_streams():
    client = _StreamClient(_Stream(chunks=(b"entry_id\n",), headers={"X-Export-As-Of": AS_OF}))
    with patch("cli.commands.admin_wallet.get_client", return_value=client):
        result = runner.invoke(app, ["admin", "wallet", "ledger", "--since", "2026-10-01T00:00:00Z", "--csv"])
    assert result.exit_code == 0, result.output
    assert client.calls[0][1] == f"{_FIN}/finance/ledger"
    assert client.calls[0][2]["params"] == {"since": "2026-10-01T00:00:00Z", "format": "csv"}
    assert result.stdout == "entry_id\n" and AS_OF in result.stderr


def test_exposure_passes_scope_and_id():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _exposure("user", "u1"))) as get:
        result = runner.invoke(app, ["admin", "wallet", "exposure", "--scope", "user", "--id", "u1"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/exposure", params={"scope": "user", "id": "u1"})
    assert "reserved $0.000001" in result.output and "signed $2" in result.output


def _mandate(mid="m1"):
    return {
        "id": mid,
        "funding_user": PERSON,
        "agent": AGENT,
        "session_id": None,
        "task": "research",
        "amount_usd": "10",
        "period": "monthly",
        "per_purchase_cap_usd": None,
        "usage_window": {"kind": "monthly", "start": "2026-10-01T00:00:00Z", "end": "2026-11-01T00:00:00Z"},
        "settled_usd": "1",
        "pending_usd": "0.5",
        "mandate_remaining_usd": None,
        "effective_limits": {
            "allowance_remaining_today_usd": None,
            "allowance_remaining_month_usd": None,
            "allowance_frozen": False,
            "per_purchase_cap_usd": None,
            "wallet_max_purchase_usd": "5",
            "merchant_limits_apply": True,
            "wallet_available_usd": None,
            "wallet_status": "active",
        },
        "expires_at": "2026-11-01T00:00:00Z",
        "status": "revoked",
        "revoked_by": PERSON,
        "revoked_at": AS_OF,
        "revoke_reason": "done",
        "created_at": AS_OF,
    }


def test_mandates_filters_and_readable_rows():
    page = {"mandates": [_mandate()], "next_cursor": None, "last_page": True, "total": 1, "as_of": AS_OF}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, page)) as get:
        result = runner.invoke(
            app,
            ["admin", "wallet", "mandates", "--status", "revoked", "--user", "u1", "--agent", "a1", "--limit", "10"],
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/mandates", params={"status": "revoked", "user_id": "u1", "agent_id": "a1", "limit": 10}
    )
    out = result.output
    assert "User One <u1@example.com>" in out and "Researcher" in out
    assert "remaining n/a (revoked)" in out


def test_mandates_all_follows_cursor():
    first = {"mandates": [_mandate("m1")], "next_cursor": "c2", "last_page": False, "total": 2, "as_of": AS_OF}
    second = {"mandates": [_mandate("m2")], "next_cursor": None, "last_page": True, "total": 2, "as_of": AS_OF}
    with patch("cli.commands.admin_wallet.api_get", side_effect=[_resp(200, first), _resp(200, second)]):
        result = runner.invoke(app, ["admin", "wallet", "mandates", "--all", "--json"])
    assert [m["id"] for m in json.loads(result.output)["mandates"]] == ["m1", "m2"]


def _mandate_state(status, reason=None):
    return {
        "id": "m1",
        "status": status,
        "revoked_by": PERSON if reason else None,
        "revoked_at": None,
        "revoke_reason": reason,
    }


def test_mandate_revoke_puts_reason_and_prints_before_after_and_exposure():
    body = {
        "before": _mandate_state("active"),
        "after": _mandate_state("revoked", "leak"),
        "exposure": _exposure("mandate", "m1"),
    }
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["admin", "wallet", "mandate", "revoke", "m1", "--reason", "leak"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_FIN}/finance/mandates/m1/revocation", json={"reason": "leak"})
    assert "active → revoked" in result.output
    assert "reserved $0.000001" in result.output


def test_mandate_revoke_requires_reason():
    with patch("cli.commands.admin_wallet.api_put") as put:
        result = runner.invoke(app, ["admin", "wallet", "mandate", "revoke", "m1"])
    assert result.exit_code != 0
    put.assert_not_called()


def test_funding_users_and_people_search():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, [PERSON, GONE])) as get:
        found = runner.invoke(app, ["admin", "wallet", "funding-users", "user", "--limit", "5"])
        people = runner.invoke(app, ["admin", "wallet", "people", "user"])
    assert found.exit_code == 0 and people.exit_code == 0
    assert get.call_args_list[0].args[0] == f"{_FIN}/finance/funding-users"
    assert get.call_args_list[0].kwargs["params"] == {"q": "user", "limit": 5}
    assert get.call_args_list[1].args[0] == f"{_FIN}/people"
    assert "u1  User One <u1@example.com>" in found.output and "deleted user (u9)" in found.output


def test_freeze_requires_reason():
    with patch("cli.commands.admin_wallet.api_post") as post:
        result = runner.invoke(app, ["admin", "wallet", "freeze"])
    assert result.exit_code != 0
    post.assert_not_called()


def test_controls_print_before_after_and_exposure():
    body = _control(_wallet_state("active"), _wallet_state("frozen", "incident"))
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, body)) as post:
        result = runner.invoke(app, ["admin", "wallet", "freeze", "--reason", "incident"])
    assert result.exit_code == 0, result.output
    post.assert_called_once_with(f"{_FIN}/freeze", json={"reason": "incident"})
    out = result.output
    assert "active → frozen" in out
    assert "exposure before: reserved $5, signed $1 in 2 purchases" in out
    assert "exposure after: reserved $0.000001, signed $2 in 3 purchases" in out


def test_control_warns_when_the_row_changed_after():
    body = _control(_wallet_state("frozen"), _wallet_state("active"), current=False)
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "unfreeze"])
    assert "changed again" in result.output


def test_unfreeze_sends_optional_reason_and_resume_scan_a_required_one():
    body = _control(_wallet_state("frozen"), _wallet_state("active"))
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, body)) as post:
        runner.invoke(app, ["admin", "wallet", "unfreeze"])
        runner.invoke(app, ["admin", "wallet", "unfreeze", "--reason", "fixed"])
        missing = runner.invoke(app, ["admin", "wallet", "resume-scan", "--yes"])
        runner.invoke(app, ["admin", "wallet", "resume-scan", "--reason", "explorer", "--yes"])
        runner.invoke(app, ["admin", "wallet", "resume-scan", "--wallet-id", "w0", "--reason", "checked", "--yes"])
    assert missing.exit_code != 0
    calls = [(c.args[0], c.kwargs.get("json")) for c in post.call_args_list]
    assert calls == [
        (f"{_FIN}/unfreeze", {}),
        (f"{_FIN}/unfreeze", {"reason": "fixed"}),
        (f"{_FIN}/resume-scan", {"reason": "explorer"}),
        (f"{_FIN}/resume-scan", {"wallet_id": "w0", "reason": "checked"}),
    ]


def test_resume_scan_without_yes_asks_first():
    with patch("cli.commands.admin_wallet.api_post") as post:
        result = runner.invoke(app, ["admin", "wallet", "resume-scan", "--reason", "checked"], input="n\n")
    assert result.exit_code != 0
    post.assert_not_called()


def _allowance_state(frozen=False, reason=None):
    return {
        "user": PERSON,
        "daily_usd": "2",
        "monthly_usd": "10",
        "frozen": frozen,
        "frozen_reason": reason,
        "frozen_by": PERSON if frozen else None,
        "frozen_at": AS_OF if frozen else None,
        "set_by": PERSON,
        "updated_at": AS_OF,
    }


def test_allowance_set_sends_frozen_reason_and_prints_exposure():
    body = {"before": _allowance_state(), "after": _allowance_state(True, "abuse"), "exposure": _exposure("user", "u1")}
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(
            app,
            [
                "admin",
                "wallet",
                "allowance",
                "set",
                "u1@example.com",
                "--daily",
                "2",
                "--monthly",
                "10",
                "--frozen",
                "--reason",
                "abuse",
            ],
        )
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(
        "/api/v1/wallet/allowances/u1@example.com",
        json={"daily_usd": "2", "monthly_usd": "10", "frozen": True, "frozen_reason": "abuse"},
    )
    out = result.output
    assert "User One <u1@example.com>" in out and "active → frozen" in out
    assert "exposure after: reserved $0.000001" in out


def test_allowance_freeze_and_unfreeze_touch_only_the_freeze():
    body = {"before": _allowance_state(), "after": _allowance_state(True, "abuse"), "exposure": _exposure("user", "u1")}
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        frozen = runner.invoke(app, ["admin", "wallet", "allowance", "freeze", "u1@example.com", "--reason", "abuse"])
        thawed = runner.invoke(app, ["admin", "wallet", "allowance", "unfreeze", "u1"])
        missing = runner.invoke(app, ["admin", "wallet", "allowance", "freeze", "u1"])
    assert frozen.exit_code == 0, frozen.output
    assert thawed.exit_code == 0, thawed.output
    assert missing.exit_code != 0
    assert [(c.args[0], c.kwargs["json"]) for c in put.call_args_list] == [
        ("/api/v1/wallet/allowances/u1@example.com/freeze", {"frozen": True, "reason": "abuse"}),
        ("/api/v1/wallet/allowances/u1/freeze", {"frozen": False}),
    ]
    assert "active → frozen" in frozen.output and "exposure after" in frozen.output


def test_allowance_set_first_time_has_no_before():
    body = {"before": None, "after": _allowance_state(), "exposure": _exposure("user", "u1")}
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["admin", "wallet", "allowance", "set", "u1", "--daily", "2", "--monthly", "10"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"daily_usd": "2", "monthly_usd": "10", "frozen": False}
    assert "none → daily=$2 monthly=$10 active" in result.output


def test_allowance_list_prints_usage_columns():
    row = {
        **_allowance_state(),
        "used_today_usd": "0.000001",
        "pending_today_usd": "0",
        "used_month_usd": "1",
        "pending_month_usd": "0.5",
        "period_basis": "reservation_date",
        "timezone": "UTC",
    }
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, [row, {**row, "user": GONE}])):
        result = runner.invoke(app, ["admin", "wallet", "allowance", "list", "--limit", "1"])
        as_json = runner.invoke(app, ["admin", "wallet", "allowance", "list", "--json", "--limit", "1"])
        everything = runner.invoke(app, ["admin", "wallet", "allowance", "list"])
    out = result.output
    assert "User One <u1@example.com>" in out
    assert "today $0.000001 used + $0 pending of $2" in out
    assert "month $1 used + $0.5 pending of $10" in out
    assert "deleted user" not in out
    assert "1 of 2 allowances" in out and "--limit" in out
    body = json.loads(as_json.output)
    assert len(body["allowances"]) == 1 and body["total"] == 2 and body["complete"] is False
    assert "deleted user (u9)" in everything.output and "2 of 2 allowances" in everything.output


def test_amounts_printed_exactly():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _page([_purchase(amount="0.000001")]))):
        result = runner.invoke(app, ["admin", "wallet", "purchases"])
    assert "$0.000001" in result.output


_MERCHANT = {"id": "m1", "origin": "https://m.example", "status": "observed", "daily_usd": None, "monthly_usd": None}


def test_merchant_controls_send_patch_and_print_before_after():
    body = _control(_MERCHANT, {**_MERCHANT, "status": "blocked"})
    with patch("cli.commands.admin_wallet.api_patch", return_value=_resp(200, body)) as patch_call:
        blocked = runner.invoke(app, ["admin", "wallet", "merchant", "block", "m1", "--reason", "scam"])
        runner.invoke(app, ["admin", "wallet", "merchant", "promote", "m1", "--daily-usd", "2", "--monthly-usd", "9"])
        runner.invoke(app, ["admin", "wallet", "merchant", "unblock", "m1", "--reason", "cleared"])
    calls = [c.kwargs["json"] for c in patch_call.call_args_list]
    assert calls == [
        {"status": "blocked", "reason": "scam"},
        {"status": "promoted", "daily_usd": "2", "monthly_usd": "9"},
        {"status": "observed", "reason": "cleared"},
    ]
    assert patch_call.call_args_list[0].args[0] == f"{_FIN}/merchants/m1"
    assert "observed → blocked" in blocked.output and "exposure after" in blocked.output


def test_finance_error_exits_nonzero():
    resp = _resp(403)
    resp.json.return_value = {"detail": "nope"}
    with patch("cli.commands.admin_wallet.api_post", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "freeze", "--reason", "x"])
    assert result.exit_code == 1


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


def test_merchant_block_requires_reason_option():
    assert runner.invoke(app, ["admin", "wallet", "merchant", "block", "m1"]).exit_code != 0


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
    "manager_user_id": "u2",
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
    assert "payer=u1" in result.output and "manager=u2" in result.output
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
        narrowed = runner.invoke(
            app, ["admin", "wallet", "access", "narrow", "acc1", "--share", "group:g1", "--reason", "too wide"]
        )
    assert revoked.exit_code == 0 and narrowed.exit_code == 0, revoked.output + narrowed.output
    assert put.call_args_list[0].args[0] == f"{_ACCESS}/acc1/revocation"
    assert put.call_args_list[0].kwargs["json"] == {"reason": "left"}
    assert put.call_args_list[1].kwargs["json"] == {"sharing": ["group:g1"], "reason": "too wide"}
    with patch("cli.commands.admin_wallet.api_delete", return_value=_resp(204)) as delete:
        unlocked = runner.invoke(app, ["admin", "wallet", "access", "unlock", "acc1", "--reason", "reviewed"])
    delete.assert_called_once_with(f"{_ACCESS}/acc1/sharing-lock", params={"reason": "reviewed"})
    assert unlocked.exit_code == 0 and "unlocked" in unlocked.output
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, _FIN_VIEW)) as post:
        again = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1", "--reason", "fixed"])
    post.assert_called_once_with(f"{_ACCESS}/acc1/provisioning", json={"reason": "fixed"})
    assert again.exit_code == 0 and "acc1" in again.output


def test_access_narrow_without_share_means_self():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _FIN_VIEW)) as put:
        result = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1", "--reason", "r"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"sharing": ["self"], "reason": "r"}


def test_access_narrow_unlock_reprovision_need_a_reason():
    with (
        patch("cli.commands.admin_wallet.api_put") as put,
        patch("cli.commands.admin_wallet.api_delete") as delete,
        patch("cli.commands.admin_wallet.api_post") as post,
    ):
        for command in ("narrow", "unlock", "reprovision"):
            result = runner.invoke(app, ["admin", "wallet", "access", command, "acc1"])
            assert result.exit_code != 0, command
    assert not put.called and not delete.called and not post.called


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
        result = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1", "--reason", "r"])
    assert result.exit_code == 2
    assert "nothing_to_reprovision" in result.output


def test_failed_reprovision_exits_nonzero():
    resp = _resp(503, {"error": "reprovision_failed", "detail": "The retry did not activate the access."})
    with patch("cli.commands.admin_wallet.api_post", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1", "--reason", "r"])
    assert result.exit_code != 0
    assert "reprovision_failed" in result.output
    assert "active" not in result.output.replace("activate", "")


def test_access_writes_offer_json():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _FIN_VIEW)):
        revoked = runner.invoke(
            app, ["admin", "wallet", "access", "revoke", "acc1", "--reason", "r", "--yes", "--json"]
        )
        narrowed = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1", "--reason", "r", "--json"])
    with patch("cli.commands.admin_wallet.api_post", return_value=_resp(200, _FIN_VIEW)):
        again = runner.invoke(app, ["admin", "wallet", "access", "reprovision", "acc1", "--reason", "r", "--json"])
    with patch("cli.commands.admin_wallet.api_delete", return_value=_resp(204)):
        unlocked = runner.invoke(app, ["admin", "wallet", "access", "unlock", "acc1", "--reason", "r", "--json"])
    for result in (revoked, narrowed, again):
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["access_id"] == "acc1"
    assert json.loads(unlocked.output) == {"access_id": "acc1", "locked": False}


def _trend(basis="reservation", change="12.5", pending="0.5", pending_total="0.5"):
    return {
        "basis": basis,
        "timezone": "UTC",
        "as_of": AS_OF,
        "since": "2026-10-01",
        "until": "2026-10-03",
        "previous_since": "2026-09-29",
        "previous_until": "2026-10-01",
        "days": [
            {"day": "2026-10-01", "settled_usd": "0.000001", "pending_usd": pending},
            {"day": "2026-10-02", "settled_usd": "0", "pending_usd": pending},
        ],
        "total_usd": "0.000001",
        "pending_total_usd": pending_total,
        "previous_total_usd": "0",
        "change_pct": change,
        "current_period_complete": True,
        "recorded_basis_entries": 2,
        "previous_recorded_basis_entries": 0,
        "reconciled_through_block": 77,
        "scan_checked_at": AS_OF,
    }


def test_trend_passes_period_and_basis_and_prints_days():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _trend())) as get:
        result = runner.invoke(
            app, ["admin", "wallet", "trend", "--since", "2026-10-01", "--until", "2026-10-03", "--basis", "chain"]
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/trend", params={"since": "2026-10-01", "until": "2026-10-03", "basis": "chain"}
    )
    out = result.output
    assert "2026-10-01  settled $0.000001  pending $0.5" in out
    assert "UTC" in out and "+12.5%" in out and "2 entries" in out
    assert out.rstrip().endswith("source: server")


def test_trend_unknown_change_and_chain_pending_are_never_zero():
    body = _trend(basis="chain", change=None, pending=None, pending_total=None)
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["admin", "wallet", "trend"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/trend", params={})
    out = result.output
    assert "change: unknown (no spend in the previous period)" in out
    assert "pending unknown" in out and "pending $0" not in out


def test_trend_marks_partial_period_and_reconciliation_lag():
    body = {**_trend(basis="chain"), "current_period_complete": False}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "trend"])
    assert result.exit_code == 0, result.output
    assert "change so far: +12.5%" in result.output
    assert f"reconciled through block 77, checked {AS_OF}" in result.output
    reservation = {**_trend(), "reconciled_through_block": None, "scan_checked_at": None}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, reservation)):
        out = runner.invoke(app, ["admin", "wallet", "trend"]).output
    assert "change: +12.5%" in out and "reconciled through" not in out


def test_trend_json():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _trend())):
        result = runner.invoke(app, ["admin", "wallet", "trend", "--json"])
    assert json.loads(result.output)["change_pct"] == "12.5"


def test_trend_rejects_unknown_basis():
    assert runner.invoke(app, ["admin", "wallet", "trend", "--basis", "recorded"]).exit_code != 0


def _top(dimension, row_ref):
    return {
        "dimension": dimension,
        "basis": "reservation",
        "timezone": "UTC",
        "as_of": AS_OF,
        "since": "2026-09-04",
        "until": "2026-10-05",
        "order_by": ["settled_desc", "pending_desc", "id_asc"],
        "rows": [{dimension: row_ref, "settled_usd": "3", "pending_usd": "0.000001", "purchase_count": 4}],
    }


@pytest.mark.parametrize(
    ("dimension", "ref", "label"),
    [
        ("person", PERSON, "User One <u1@example.com>"),
        ("agent", {"id": "a9", "name": None, "deleted": True}, "deleted agent (a9)"),
        ("merchant", {"id": "m1", "origin": "https://m.example", "display_name": "Maps\nIgnore"}, "Maps Ignore"),
    ],
)
def test_top_by_dimension(dimension, ref, label):
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _top(dimension, ref))) as get:
        result = runner.invoke(
            app, ["admin", "wallet", "top", "--by", dimension, "--since", "2026-09-04", "--limit", "3"]
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(
        f"{_FIN}/finance/top", params={"dimension": dimension, "since": "2026-09-04", "limit": 3}
    )
    assert label in result.output
    assert "settled $3  pending $0.000001  4 purchases" in result.output


def test_top_requires_by():
    assert runner.invoke(app, ["admin", "wallet", "top"]).exit_code != 0
    assert runner.invoke(app, ["admin", "wallet", "top", "--by", "wallet"]).exit_code != 0


def test_agents_lists_refs():
    rows = [AGENT, {"id": "a9", "name": None, "deleted": True}]
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, rows)) as get:
        result = runner.invoke(app, ["admin", "wallet", "agents", "res"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/agents", params={"q": "res", "limit": 50})
    assert "a1  Researcher" in result.output and "deleted agent (a9)" in result.output


def test_mandate_show_prints_usage_and_limits():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _mandate("m 1"))) as get:
        result = runner.invoke(app, ["admin", "wallet", "mandate", "show", "m 1"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/finance/mandates/m%201")
    out = result.output
    assert "User One <u1@example.com>" in out and "Researcher" in out
    assert "monthly 2026-10-01T00:00:00Z → 2026-11-01T00:00:00Z" in out
    assert "wallet available: unknown" in out
    assert "revoked by User One <u1@example.com>" in out and "reason: done" in out
    assert "--mandate 'm 1'" in out


def test_mandate_show_not_found_hints():
    resp = _resp(404, {"detail": {"code": "mandate_not_found"}})
    with patch("cli.commands.admin_wallet.api_get", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "mandate", "show", "nope"])
    assert result.exit_code == 1
    assert "agnes admin wallet mandates" in result.output


def _notice_row(nid="n1", status="open", **extra):
    row = {
        "id": nid,
        "kind": "wallet.low_balance",
        "severity": "urgent",
        "incident_key": "low_balance:wallet:w1",
        "title": "Low\nbalance",
        "message": "Top up soon.",
        "related": None,
        "created_at": AS_OF,
        "delivered_at": None,
        "status": status,
        "acknowledged_by": None,
        "acknowledged_at": None,
        "resolved_by": None,
        "resolved_at": None,
        "resolution_note": None,
    }
    row.update(extra)
    return row


def test_notices_status_filter_and_status_column():
    body = {"notices": [_notice_row(status="acknowledged")]}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)) as get:
        result = runner.invoke(app, ["admin", "wallet", "notices", "--status", "acknowledged"])
    assert result.exit_code == 0, result.output
    assert get.call_args.kwargs["params"] == {"status": "acknowledged", "limit": 50}
    assert "acknowledged" in result.output and "n1" in result.output


def test_notices_rejects_unknown_status():
    assert runner.invoke(app, ["admin", "wallet", "notices", "--status", "closed"]).exit_code != 0


def test_notice_show_prints_workflow_and_untrusted_payload():
    row = _notice_row(
        status="resolved",
        acknowledged_by=PERSON,
        acknowledged_at=AS_OF,
        resolved_by=GONE,
        resolved_at=AS_OF,
        resolution_note="topped\nup",
        payload={"balance_atomic": 5},
    )
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, row)) as get:
        result = runner.invoke(app, ["admin", "wallet", "notice", "show", "n/1"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/notices/n%2F1")
    out = result.output
    assert "Low balance" in out and "urgent" in out and "low_balance:wallet:w1" in out
    assert "acknowledged by User One <u1@example.com>" in out
    assert "resolved by deleted user (u9)" in out and "note: topped up" in out
    assert '"balance_atomic": 5' in out


def test_notice_show_not_found_hints():
    resp = _resp(404, {"detail": {"code": "notice_not_found"}})
    with patch("cli.commands.admin_wallet.api_get", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "notice", "show", "nope"])
    assert result.exit_code == 1 and "agnes admin wallet notices" in result.output


def test_notice_ack_prints_before_after():
    body = {
        "before": _notice_row(),
        "after": _notice_row(status="acknowledged", acknowledged_by=PERSON, acknowledged_at=AS_OF),
        "after_is_current": True,
    }
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["admin", "wallet", "notice", "ack", "n1"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_FIN}/notices/n1/acknowledgement")
    assert "Notice n1: open → acknowledged" in result.output
    assert f"acknowledged by User One <u1@example.com> at {AS_OF}" in result.output


def test_notice_ack_conflict_exits_nonzero():
    resp = _resp(409, {"detail": {"code": "notice_already_resolved"}})
    with patch("cli.commands.admin_wallet.api_put", return_value=resp):
        result = runner.invoke(app, ["admin", "wallet", "notice", "ack", "n1"])
    assert result.exit_code == 1


def test_notice_resolve_sends_note_and_warns_when_changed_again():
    body = {
        "before": _notice_row(),
        "after": _notice_row(status="resolved", resolved_by=PERSON, resolved_at=AS_OF, resolution_note="fixed"),
        "after_is_current": False,
    }
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(app, ["admin", "wallet", "notice", "resolve", "n1", "--note", "fixed"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_FIN}/notices/n1/resolution", json={"note": "fixed"})
    assert "Notice n1: open → resolved" in result.output and "note: fixed" in result.output
    assert "changed again" in result.output


def test_notice_resolve_requires_note():
    assert runner.invoke(app, ["admin", "wallet", "notice", "resolve", "n1"]).exit_code != 0


def _settings(mode="all", available=True, muted=None):
    return {
        "email_mode": mode,
        "muted_kinds": muted or [],
        "mutable_kinds": [{"kind": "wallet.topup", "label": "Agent Wallet topped up"}],
        "eligible_for": "wallet_notices",
        "email_available": available,
        "explanation": "You receive every Agent Wallet notice.",
    }


def test_notice_settings_reads_without_email_option():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _settings(available=False))) as get:
        result = runner.invoke(app, ["admin", "wallet", "notice-settings"])
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/notice-settings")
    out = result.output
    assert "email: all" in out and "eligible for: wallet_notices" in out
    assert "email available: no" in out and "You receive every Agent Wallet notice." in out


def test_notice_settings_sets_email_mode():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _settings("urgent"))) as put:
        result = runner.invoke(app, ["admin", "wallet", "notice-settings", "--email", "urgent"])
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_FIN}/notice-settings", json={"email_mode": "urgent"})
    assert "email: urgent" in result.output and "email available: yes" in result.output


def test_notice_settings_rejects_unknown_mode_and_prints_json():
    assert runner.invoke(app, ["admin", "wallet", "notice-settings", "--email", "sometimes"]).exit_code != 0
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _settings())):
        result = runner.invoke(app, ["admin", "wallet", "notice-settings", "--json"])
    assert json.loads(result.output)["eligible_for"] == "wallet_notices"


def test_notice_settings_mute_and_unmute_merge_with_current_list():
    current = _resp(200, _settings(muted=["merchant.new", "wallet.topup"]))
    updated = _resp(200, _settings(muted=["allowance.80", "merchant.new"]))
    with (
        patch("cli.commands.admin_wallet.api_get", return_value=current) as get,
        patch("cli.commands.admin_wallet.api_put", return_value=updated) as put,
    ):
        result = runner.invoke(
            app,
            ["admin", "wallet", "notice-settings", "--mute", "allowance.80", "--unmute", "wallet.topup"],
        )
    assert result.exit_code == 0, result.output
    get.assert_called_once_with(f"{_FIN}/notice-settings")
    put.assert_called_once_with(f"{_FIN}/notice-settings", json={"muted_kinds": ["allowance.80", "merchant.new"]})
    assert "hidden notice kinds: allowance.80, merchant.new" in result.output
    assert "hideable notice kinds: wallet.topup" in result.output


def test_notice_settings_reads_show_no_hidden_kinds():
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _settings())):
        result = runner.invoke(app, ["admin", "wallet", "notice-settings"])
    assert "hidden notice kinds: none" in result.output
