from __future__ import annotations

from src.artifacts.html_working_copies import revert_step

BEFORE = "<p>EMEA grew 8%.</p><p>Next steps follow.</p>"
AFTER = "<p>EMEA grew 9%.</p><p>Next steps follow.</p>"


def test_the_latest_change_goes_straight_back():
    assert revert_step(BEFORE, AFTER, AFTER) == BEFORE


def test_an_earlier_change_is_undone_and_a_later_one_elsewhere_stays():
    later = "<p>EMEA grew 9%.</p><p>Next steps follow. Thanks all.</p>"
    assert revert_step(BEFORE, AFTER, later) == "<p>EMEA grew 8%.</p><p>Next steps follow. Thanks all.</p>"


def test_an_earlier_change_whose_text_a_later_one_rewrote_is_refused():
    later = "<p>EMEA grew 11%.</p><p>Next steps follow.</p>"
    assert revert_step(BEFORE, AFTER, later) is None
