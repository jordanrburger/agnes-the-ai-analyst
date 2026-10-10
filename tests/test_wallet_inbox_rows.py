from __future__ import annotations

import pytest

from src.wallet.notices import ACCESS_NOTICE_KINDS, render_inbox_row, render_notice

USD = 1_000_000

ACCESS = {
    "adapter": "apify",
    "access_id": "acc_1",
    "amount_atomic": 5 * USD,
    "shortfall_atomic": 5 * USD,
    "balance_atomic": 2 * USD,
    "threshold_atomic": 3 * USD,
    "purchase_id": "pur_1",
    "tx_hash": "0xabc",
    "expires_at": "2026-10-09T00:00:00+00:00",
}
GENERIC = {
    "amount_atomic": USD,
    "balance_atomic": USD,
    "threshold_atomic": 2 * USD,
    "merchant_origin": "https://shop.example",
    "network": "base",
    "chain_id": 1,
    "expected_chain_id": 8453,
    "reason": "rpc https://node.internal.example:8545 returned 502",
    "window": "this month",
    "agent_name": "Close Checker",
    "origin": "https://shop.example",
    "pay_to": "0xpayee",
}

EXPECTED = {
    "access.delivery_unrecoverable": ("Apify", "Paid, not delivered · 5 USD · #acc_1"),
    "access.delivery_recovered": ("Apify", "Delivered after all · #acc_1"),
    "access.provisioning_failed": ("Apify", "Paid, setup failed · 5 USD · #acc_1"),
    "access.expiring": ("Apify", "Expires soon · Oct 9 · #acc_1"),
    "access.expired": ("Apify", "Expired · #acc_1"),
    "access.low_balance": ("Apify", "Balance low · 2 USD left · #acc_1"),
    "purchase.unresolved": ("https://shop.example", "Purchase unresolved · 5 USD"),
    "purchase.canceled": ("https://shop.example", "Payment canceled · 5 USD"),
    "wallet.topup": ("Agent Wallet", "Topped up · 5 USD"),
    "wallet.outflow_unexplained": ("Agent Wallet", "Unexplained outflow · 5 USD"),
    "wallet.low_balance": ("Agent Wallet", "Balance low · 2 of 3 USD"),
    "wallet.balance_shortfall": ("Agent Wallet", "Balance shortfall · 5 USD"),
    "wallet.scan_halted": ("Agent Wallet", "Reconciliation halted"),
    "wallet.rpc_mismatch": ("Agent Wallet", "RPC on the wrong chain · base"),
    "allowance.80": ("Spending Allowance", "80% used · this month"),
    "allowance.100": ("Spending Allowance", "Fully used · this month"),
    "merchant.new": ("https://shop.example", "New Merchant paid · Close Checker"),
    "wallet.legacy_alert": ("Agent Wallet", "Needs attention"),
}


@pytest.mark.parametrize("kind", sorted(EXPECTED))
def test_every_notice_kind_reads_as_a_thing_and_a_short_event(kind):
    assert render_inbox_row(kind, {**GENERIC, **ACCESS}) == EXPECTED[kind]


def test_every_access_kind_is_covered():
    assert set(ACCESS_NOTICE_KINDS) <= set(EXPECTED)


@pytest.mark.parametrize("kind", sorted(EXPECTED))
def test_a_row_has_no_instruction_no_upstream_reason_and_no_sentence(kind):
    title, body = render_inbox_row(kind, {**GENERIC, **ACCESS})
    text = f"{title} {body}"
    assert "node.internal" not in text and "502" not in text
    assert "wallet resume-scan" not in text and "Block the Merchant" not in text
    assert not body.endswith(".")


def test_the_email_wording_is_unchanged():
    payload = {**GENERIC, **ACCESS}
    assert render_notice("wallet.topup", payload) == ("Agent Wallet topped up", "5 USD arrived in the Agent Wallet.")
    assert render_notice("merchant.new", payload) == (
        "New Merchant paid",
        (
            "Agent Close Checker made the first Wallet Purchase from https://shop.example (payee 0xpayee)."
            " Block the Merchant if it should not be paid."
        ),
    )
    assert render_notice("wallet.scan_halted", payload)[0] == "Agent Wallet reconciliation halted"
    assert "agnes admin wallet resume-scan" in render_notice("wallet.scan_halted", payload)[1]
    assert render_notice("access.expired", payload)[0] == "Purchased Access expired"
