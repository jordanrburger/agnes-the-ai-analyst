from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.notification_wording import humanise_local_part, person_name, row_body, short_date


@pytest.mark.parametrize(
    ("user", "expected"),
    [
        ({"name": "Jana Nováková", "email": "jana@example.com"}, "Jana Nováková"),
        ({"name": None, "email": "marek.svoboda@example.com"}, "Marek Svoboda"),
        ({"name": "", "email": "petr_novak-2@example.com"}, "Petr Novak 2"),
        ({"name": "jana@example.com", "email": "jana.k@example.com"}, "Jana K"),
        ({"name": None, "email": None}, "Someone"),
        (None, "Someone"),
    ],
)
def test_a_person_is_a_name_never_an_email(user, expected):
    assert person_name(user) == expected


def test_fallback_is_used_when_nothing_is_known():
    assert person_name(None, "An admin") == "An admin"


def test_humanised_local_part_drops_the_domain():
    assert humanise_local_part("marek.svoboda@example.com") == "Marek Svoboda"


def test_body_joins_event_and_details_with_a_middle_dot_and_skips_blanks():
    assert row_body("Shared with you", "Jana", "", None, "Editor") == "Shared with you · Jana · Editor"
    assert row_body("Expired") == "Expired"


def test_short_date_has_no_zero_padding():
    assert short_date(datetime(2026, 10, 9, tzinfo=UTC)) == "Oct 9"
