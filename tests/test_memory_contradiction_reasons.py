import time

import pytest

from services.corporate_memory.collector import (
    _contradiction_reasons,
    _find_duplicate_or_contradictions,
    _is_duplicate_content,
    _normalize_dedup_text,
)

BASE = "In finance, regional managers may approve invoices up to 5000 EUR without a second signature."


def _norm(text):
    return _normalize_dedup_text(text)


@pytest.mark.parametrize(
    "candidate, expected",
    [
        (BASE.replace("may approve", "may NOT approve"), ["negation"]),
        (BASE.replace("may approve", "may never approve"), ["negation"]),
        (BASE.replace("may approve", "cannot approve"), ["negation"]),
        (BASE.replace("may approve", "mustn't approve"), ["negation"]),
        (BASE.replace("5000", "50000"), ["numeric_change"]),
        (BASE.replace("5000", "7"), ["numeric_change"]),
        (BASE.replace("5000", "50000").replace("may approve", "may not approve"), ["negation", "numeric_change"]),
    ],
)
def test_reasons_flag_negation_and_numeric_change(candidate, expected):
    assert _is_duplicate_content(_norm(candidate), _norm(BASE))
    assert _contradiction_reasons(candidate, BASE) == expected


def test_retention_days_change_is_numeric():
    assert _contradiction_reasons(
        "Log retention is 7 days for all production services.",
        "Log retention is 42 days for all production services.",
    ) == ["numeric_change"]


@pytest.mark.parametrize(
    "candidate",
    [
        BASE,
        BASE.replace("regional managers", "the regional managers"),
        BASE.upper(),
        BASE.replace("5000", "5,000"),
        BASE.rstrip(".") + "!",
    ],
)
def test_paraphrase_has_no_reasons(candidate):
    assert _contradiction_reasons(candidate, BASE) == []


def test_negation_present_in_both_is_not_a_flip():
    both = "Interns may not approve invoices over 100 EUR without a second signature."
    assert _contradiction_reasons(both + " ", both) == []


def test_empty_inputs_have_no_reasons():
    assert _contradiction_reasons("", BASE) == []
    assert _contradiction_reasons(BASE, "") == []


def test_reason_check_is_linear_time():
    hostile = "1" + ",1" * 50000 + " " + "n't " * 50000 + "x" * 50000
    started = time.perf_counter()
    _contradiction_reasons(hostile, hostile + " not")
    assert time.perf_counter() - started < 2.0


class TestFindDuplicateOrContradictions:
    def _catalog(self, **contents):
        return {k: {"id": k, "category": "finance", "content": v} for k, v in contents.items()}

    def test_negating_statement_is_a_contradiction_not_a_duplicate(self):
        catalog = self._catalog(a=BASE)
        dup, contradictions = _find_duplicate_or_contradictions(
            BASE.replace("may approve", "may not approve"), "finance", catalog
        )
        assert dup is None
        assert contradictions == [("a", ["negation"])]

    def test_paraphrase_is_a_duplicate(self):
        catalog = self._catalog(a=BASE)
        dup, contradictions = _find_duplicate_or_contradictions(BASE.upper(), "finance", catalog)
        assert dup == "a"
        assert contradictions == []

    def test_a_true_duplicate_wins_over_a_contradicting_neighbour(self):
        negated = BASE.replace("may approve", "may not approve")
        catalog = self._catalog(a=BASE, b=negated)
        dup, contradictions = _find_duplicate_or_contradictions(negated, "finance", catalog)
        assert dup == "b"
        assert contradictions == []

    def test_other_category_is_ignored(self):
        catalog = {"a": {"id": "a", "category": "ops", "content": BASE}}
        assert _find_duplicate_or_contradictions(BASE.replace("5000", "7"), "finance", catalog) == (None, [])
