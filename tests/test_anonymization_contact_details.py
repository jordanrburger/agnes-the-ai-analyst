from src.anonymization import find_contact_details, redact_contact_details


def test_plain_business_knowledge_has_no_contact_details():
    assert find_contact_details("Active customers have an order in the last 90 days.") == []


def test_an_email_address_is_found():
    assert find_contact_details("Ask jane.doe@example.com about the bench flag") == ["email"]


def test_an_international_phone_number_is_found():
    assert "phone" in find_contact_details("call +44 20 7946 0958 for access")


def test_redaction_replaces_email_and_phone_and_keeps_the_rest():
    text = "Ask jane.doe@example.com or call +44 20 7946 0958 about the bench flag"
    assert redact_contact_details(text) == "Ask [email] or call [phone] about the bench flag"


def test_redaction_replaces_a_czech_grouped_number():
    assert redact_contact_details("volejte 602 123 456 kvuli pristupu") == "volejte [phone] kvuli pristupu"


def test_redaction_leaves_plain_business_knowledge_alone():
    text = "Active customers have an order in the last 90 days."
    assert redact_contact_details(text) == text
