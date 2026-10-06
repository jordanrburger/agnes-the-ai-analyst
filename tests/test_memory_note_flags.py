import pytest

from src.memory_note_flags import note_flags


def _contact(text):
    return [flag["reason"] for flag in note_flags(text) if flag["kind"] == "contact_details"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Call me on +420 777 123 456", ["phone"]),
        ("Call me on 777 123 456", ["phone"]),
        ("Write to jana.novak@example.com", ["email"]),
        ("jana@example.com or 00420 777 123 456", ["email, phone"]),
        ("Order 00123456 shipped", []),
        ("Paid from CZ65 0800 0000 1920 0014 5399", []),
        ("Report volumes in hectolitres", []),
    ],
)
def test_contact_details_are_flagged_only_for_a_real_email_or_dialable_number(text, expected):
    assert _contact(text) == expected
