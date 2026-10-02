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
