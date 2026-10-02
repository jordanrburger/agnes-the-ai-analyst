from src.anonymization import find_contact_details


def test_plain_business_knowledge_has_no_contact_details():
    assert find_contact_details("Active customers have an order in the last 90 days.") == []


def test_an_email_address_is_found():
    assert find_contact_details("Ask jane.doe@example.com about the bench flag") == ["email"]


def test_an_international_phone_number_is_found():
    assert "phone" in find_contact_details("call +44 20 7946 0958 for access")
