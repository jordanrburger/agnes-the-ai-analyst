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


def _big_page() -> str:
    rows = "".join(f"<p>Paragraph {i} says the region grew {i % 17}% this quarter.</p>" for i in range(1700))
    return f"<html><body>{rows}<p>EMEA grew 8%.</p>{rows}</body></html>"


def test_undoing_an_earlier_change_on_a_200_kb_page_is_fast_and_exact():
    import time

    before = _big_page()
    after = before.replace("EMEA grew 8%", "EMEA grew 9%")
    current = after.replace("Paragraph 3 says", "Paragraph 3 now says").replace(
        "Paragraph 1650 says", "Paragraph 1650 now says"
    )
    assert len(before) > 190_000
    started = time.perf_counter()
    reverted = revert_step(before, after, current)
    overlapping = revert_step(before, after, current.replace("EMEA grew 9%", "EMEA grew 11%"))
    assert time.perf_counter() - started < 1
    assert reverted == current.replace("EMEA grew 9%", "EMEA grew 8%")
    assert overlapping is None


def test_a_later_change_a_few_words_away_still_lets_the_earlier_one_go():
    before = "<p>EMEA grew 8% on renewals in Germany and the Nordics.</p>"
    after = before.replace("8%", "9%")
    current = after.replace("the Nordics", "the Baltics")
    assert revert_step(before, after, current) == current.replace("9%", "8%")
