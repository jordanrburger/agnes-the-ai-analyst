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
