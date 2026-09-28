"""The status bars' "which bars apply at time T" rule (design 2026-09-25 §2).

``expires_at`` is the EXCLUSIVE UTC instant; a date-only expiry of the 15th is
stored as 2027-01-15T00:00:00Z, so the last VALID calendar day is the 14th.
The warning window (default 14 calendar days) opens on the 14th day before
that, and covers the last day itself ("Expires today").
"""

from __future__ import annotations

from tests._status_bar_rules_js import badge_label, classify, format_expiry

EXPIRES_AT = "2027-01-15T00:00:00Z"  # last valid day: 2027-01-14


def test_outside_the_warning_window_is_ok():
    # 15 calendar days before the last valid day: still outside a 14-day window.
    result = classify("2026-12-30T12:00:00Z", EXPIRES_AT, 14)
    assert result["phase"] == "ok"
    assert result["daysRemaining"] == 15


def test_the_warning_window_boundary_is_inclusive():
    # Exactly 14 days before the last valid day: the window just opened.
    result = classify("2026-12-31T12:00:00Z", EXPIRES_AT, 14)
    assert result["phase"] == "warn"
    assert result["daysRemaining"] == 14


def test_the_last_valid_day_reads_as_expires_today():
    result = classify("2027-01-14T08:00:00Z", EXPIRES_AT, 14)
    assert result["phase"] == "warn"
    assert result["daysRemaining"] == 0


def test_at_or_past_the_exclusive_deadline_is_expired():
    result = classify("2027-01-15T00:00:00Z", EXPIRES_AT, 14)
    assert result["phase"] == "expired"

    result = classify("2027-02-01T00:00:00Z", EXPIRES_AT, 14)
    assert result["phase"] == "expired"


def test_a_zero_warning_window_disables_the_warning_but_not_the_expired_bar():
    # Last valid day, warning disabled: no warn bar...
    result = classify("2027-01-14T08:00:00Z", EXPIRES_AT, 0)
    assert result["phase"] == "ok"
    # ...but the artifact still reads as expired once the deadline passes.
    result = classify("2027-01-15T00:00:00Z", EXPIRES_AT, 0)
    assert result["phase"] == "expired"


def test_no_expiry_is_none():
    result = classify("2027-01-01T00:00:00Z", "", 14)
    assert result["phase"] == "none"


# --- the collapsed presentation badge (PR #2961 review, round 2) -----------


def test_badge_carries_the_pre_expiry_warning_while_presenting():
    """Presenting collapses the expiry bar into the corner badge; the badge
    used to show only "Expired", so a document in its warning window lost
    the warning entirely while presented."""
    soon = classify("2027-01-10T12:00:00Z", EXPIRES_AT, 14)
    assert badge_label("final", soon) == "Expires soon"
    today = classify("2027-01-14T08:00:00Z", EXPIRES_AT, 14)
    assert badge_label("final", today) == "Expires today"
    assert badge_label("draft", today) == "Draft · Expires today"


def test_badge_is_silent_outside_the_warning_window():
    ok = classify("2026-12-30T12:00:00Z", EXPIRES_AT, 14)
    assert badge_label("final", ok) == ""
    assert badge_label("final", None) == ""
    assert badge_label("draft", None) == "Draft"
    expired = classify("2027-01-15T00:00:00Z", EXPIRES_AT, 14)
    assert badge_label("final", expired) == "Expired"


def test_a_midnight_expiry_reads_as_the_last_valid_day():
    # Devin 4113178410: the same rule the reminder uses — midnight UTC is the
    # date-only form, shown as the day before.
    assert format_expiry(EXPIRES_AT) == "14 January 2027"


def test_a_mid_day_expiry_shows_its_exact_time_in_utc():
    assert format_expiry("2027-01-15T15:00:00Z") == "15 January 2027, 15:00 UTC"
