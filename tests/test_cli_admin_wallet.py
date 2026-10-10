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


_FIN = "/api/v1/wallet"
PERSON = {"id": "u1", "name": "User One", "email": "u1@example.com", "deleted": False}
GONE = {"id": "u9", "name": None, "email": None, "deleted": True}
AGENT = {"id": "a1", "name": "Researcher", "deleted": False}
AS_OF = "2026-10-04T10:00:00Z"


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


def test_overview_truncation_hint_is_lane_specific():
    body = {**_OVERVIEW, "action_truncated": True, "activity_truncated": True}
    with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "wallet", "overview"])
    assert result.exit_code == 0, result.output
    assert "`agnes admin wallet notices --status unresolved`" in result.output
    assert "list them with `agnes admin wallet notices`" in result.output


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


def test_access_narrow_without_share_means_self():
    with patch("cli.commands.admin_wallet.api_put", return_value=_resp(200, _FIN_VIEW)) as put:
        result = runner.invoke(app, ["admin", "wallet", "access", "narrow", "acc1", "--reason", "r"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"sharing": ["self"], "reason": "r"}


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
