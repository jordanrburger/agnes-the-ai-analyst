from __future__ import annotations

from decimal import Decimal

from src.brain_score.grading.numbers import find_amounts


def amount(text):
    (only,) = [a for a in find_amounts(text) if not a.is_year]
    return only


def test_amounts_in_czech_and_english_formats():
    found = {
        a.raw: a.value for a in find_amounts("Tržby 1 250 400 Kč, (20 000), −3 400, 4,6 mil., 6,7 % v 2026; Z0003/2026")
    }
    assert found == {
        "1 250 400": Decimal("1250400"),
        "(20 000)": Decimal("-20000"),
        "−3 400": Decimal("-3400"),
        "4,6 mil.": Decimal("4600000.0"),
        "6,7 %": Decimal("6.7"),
        "2026": Decimal("2026"),
    }
    assert find_amounts("Tržby 1 250 400 Kč")[0].currency
    years = [a for a in find_amounts("in 2026 and 202609") if a.money_like]
    assert years == []

    assert (amount("about 9,6 mil. Kč").value, amount("about 9,6 mil. Kč").currency_code) == (Decimal("9600000"), "CZK")
    assert amount("1 397k").value == Decimal("1397000")
    assert (amount("1,397k").value, amount("1,397k").alt_value) == (Decimal("1397000"), Decimal("1397"))
    assert amount("31 496 540 Kč").value == Decimal("31496540")
    assert amount("the rate is 27 percent").percent and amount("27 procent").percent
    assert [a.raw for a in find_amounts("in 2026 and 202609") if a.money_like] == []
