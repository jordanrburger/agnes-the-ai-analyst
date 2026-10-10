from src.wallet.notices import render


def test_new_merchant_notice_text_names_merchant_payee_and_agent():
    title, message = render(
        "merchant.new",
        {"origin": "https://shop.example", "pay_to": "0xabc", "agent_id": "ag1", "agent_name": "Researcher"},
    )
    assert title == "New Merchant paid"
    assert message == (
        "Agent Researcher made the first Wallet Purchase from https://shop.example (payee 0xabc)."
        " Block the Merchant if it should not be paid."
    )


def test_new_merchant_notice_falls_back_to_the_agent_id():
    _, message = render("merchant.new", {"origin": "https://shop.example", "pay_to": "0xabc", "agent_id": "ag1"})
    assert "Agent ag1 made" in message


def test_rpc_mismatch_notice_names_the_network_and_the_chain():
    title, message = render("wallet.rpc_mismatch", {"network": "base", "chain_id": 84532, "expected_chain_id": 8453})
    assert title == "Agent Wallet RPC points at the wrong chain"
    assert "RPC for base points at chain 84532" in message
    assert "agnes admin wallet rpc set --network base" in message


def test_halted_notice_says_how_to_resume():
    _, message = render("wallet.scan_halted", {"reason": "block 7 no longer has the recorded hash"})
    assert "block 7 no longer has the recorded hash" in message
    assert "agnes admin wallet resume-scan" in message


ACCESS_PAYLOAD = {
    "access_id": "acc-1",
    "adapter": "apify",
    "amount_atomic": 5_000_000,
    "balance_atomic": 250_000,
    "threshold_atomic": 500_000,
    "expires_at": "2026-10-18T10:00:00+00:00",
    "token": "apify_api_SECRETSECRET",
    "credential": "apify_api_SECRETSECRET",
}


def test_access_notice_texts_never_contain_token():
    from src.wallet.notices import ACCESS_NOTICE_KINDS

    assert ACCESS_NOTICE_KINDS == (
        "access.delivery_unrecoverable",
        "access.provisioning_failed",
        "access.expiring",
        "access.expired",
        "access.low_balance",
        "access.delivery_recovered",
    )
    titles = set()
    for kind in ACCESS_NOTICE_KINDS:
        title, message = render(kind, ACCESS_PAYLOAD)
        assert title != "Agent Wallet notice"
        assert "SECRET" not in title + message
        assert "acc-1" in message
        assert "Apify" in message
        titles.add(title)
    assert len(titles) == len(ACCESS_NOTICE_KINDS)


def test_access_notice_amounts_render_in_usd():
    _, failed = render("access.provisioning_failed", ACCESS_PAYLOAD)
    assert "5 USD" in failed
    _, low = render("access.low_balance", ACCESS_PAYLOAD)
    assert "0.25 USD" in low and "0.5 USD" in low
    _, expiring = render("access.expiring", ACCESS_PAYLOAD)
    assert "2026-10-18T10:00:00+00:00" in expiring
    _, raw_expiry = render("access.expiring", {**ACCESS_PAYLOAD, "expires_at": "apify_api_SECRETSECRET"})
    assert "SECRET" not in raw_expiry and "an unknown time" in raw_expiry
    _, unknown_adapter = render("access.expired", {"access_id": "acc-2", "adapter": "nope"})
    assert "acc-2" in unknown_adapter and "nope" in unknown_adapter


def test_balance_shortfall_notice_states_the_gap_and_the_figures_without_claiming_theft():
    title, message = render(
        "wallet.balance_shortfall",
        {
            "shortfall_atomic": 12_500_000,
            "ledger_atomic": 122_500_000,
            "signed_atomic": 1_500_000,
            "chain_balance_atomic": 108_500_000,
            "block_number": 77,
        },
    )
    assert title == "Balance Shortfall"
    assert message.startswith("12.5 USDC below the amount Agnes can account for.")
    assert "Ledger 122.5 USDC" in message
    assert "signed Wallet Purchases 1.5 USDC" in message
    assert "observed chain balance 108.5 USDC at block 77" in message
    assert "lower bound" in message
    assert "theft" not in message.lower() and "stolen" not in message.lower()
