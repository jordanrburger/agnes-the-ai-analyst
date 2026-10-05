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


SWAP_BASE = "Managers may approve up to 5000 EUR; analysts may not approve up to 5000 EUR."


def test_moved_negation_between_subjects_is_flagged():
    swapped = "Managers may not approve up to 5000 EUR; analysts may approve up to 5000 EUR."
    assert _is_duplicate_content(_norm(swapped), _norm(SWAP_BASE))
    assert "negation" in _contradiction_reasons(swapped, SWAP_BASE)


def test_moved_negation_across_a_conjunction_is_flagged():
    first = "Managers may approve invoices and analysts may not approve invoices without a second signature."
    swapped = "Managers may not approve invoices and analysts may approve invoices without a second signature."
    assert _is_duplicate_content(_norm(swapped), _norm(first))
    assert _contradiction_reasons(swapped, first) == ["negation"]


def test_moved_amount_between_subjects_is_flagged():
    first = "Managers may approve up to 5000 EUR; analysts may approve up to 500 EUR."
    swapped = "Managers may approve up to 500 EUR; analysts may approve up to 5000 EUR."
    assert _is_duplicate_content(_norm(swapped), _norm(first))
    assert "numeric_change" in _contradiction_reasons(swapped, first)


@pytest.mark.parametrize(
    "candidate, existing",
    [
        (BASE.replace("may approve", "may not approve"), BASE.replace("may approve", "cannot approve")),
        (BASE.replace("may approve", "can not approve"), BASE.replace("may approve", "cannot approve")),
        (BASE.replace("may approve", "can't approve"), BASE.replace("may approve", "cannot approve")),
        (BASE.replace("may approve", "can\u2019t approve"), BASE.replace("may approve", "can not approve")),
        (
            "The gate isn't open before nine in the morning for visitors.",
            "The gate is not open before nine in the morning for visitors.",
        ),
        (
            "Refunds won't be issued after thirty days from the purchase.",
            "Refunds will not be issued after thirty days from the purchase.",
        ),
        (
            "Staff mustn't share the badge with anybody else on site.",
            "Staff must not share the badge with anybody else on site.",
        ),
    ],
)
def test_equivalent_negation_forms_are_not_a_change(candidate, existing):
    assert _contradiction_reasons(candidate, existing) == []


def _long_fact(limits):
    filler = " ".join(f"policy{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(430))
    return f"{filler} limits {limits}"


LONG_LIMITS = "managers 5000 EUR analysts 500 EUR"
LONG_SWAPPED = "managers 500 EUR analysts 5000 EUR"


def test_long_fact_with_swapped_limits_in_one_clause_is_flagged():
    first, swapped = _long_fact(LONG_LIMITS), _long_fact(LONG_SWAPPED)
    assert len(_norm(first).split()) > 400
    assert _is_duplicate_content(_norm(swapped), _norm(first))
    assert _contradiction_reasons(swapped, first) == ["numeric_change"]


def test_long_fact_with_a_moved_negation_is_flagged():
    first = _long_fact("managers may approve analysts may not approve")
    swapped = _long_fact("managers may not approve analysts may approve")
    assert _contradiction_reasons(swapped, first) == ["negation"]


def test_long_identical_fact_has_no_reasons():
    first = _long_fact(LONG_LIMITS)
    assert _contradiction_reasons(first.upper(), first) == []


def test_long_reworded_fact_with_signals_is_kept_as_a_candidate():
    first = _long_fact(LONG_LIMITS)
    reworded = first.replace("limits", "caps")
    assert _contradiction_reasons(reworded, first) == ["numeric_change"]


def test_long_reworded_fact_without_signals_has_no_reasons():
    first = _long_fact("managers may approve")
    assert _contradiction_reasons(first.replace("limits", "caps"), first) == []


def _long_policy(limit_sentence):
    sentences = [
        f"Rule {chr(97 + i % 26)}{chr(97 + i // 26)} keeps the archive tidy for every regional team" for i in range(40)
    ]
    return ". ".join(sentences[:20] + [limit_sentence] + sentences[20:]) + "."


def test_long_paraphrase_of_one_sentence_keeps_unchanged_numbers_quiet():
    first = _long_policy("Managers may approve up to 5000 EUR in invoice limits")
    reworded = first.replace("invoice limits", "invoice caps")
    assert len(_norm(first).split()) > 400
    assert _contradiction_reasons(reworded, first) == []


def test_long_policy_with_swapped_limits_in_one_sentence_is_flagged():
    first = _long_policy("Managers 5000 EUR analysts 500 EUR")
    swapped = _long_policy("Managers 500 EUR analysts 5000 EUR")
    assert _contradiction_reasons(swapped, first) == ["numeric_change"]


def test_long_policy_with_a_changed_limit_is_flagged():
    first = _long_policy("Managers may approve up to 5000 EUR in invoice limits")
    changed = first.replace("5000", "50000")
    assert _contradiction_reasons(changed, first) == ["numeric_change"]


def test_pure_clause_reorder_is_not_a_change():
    first = "Managers may approve up to 5000 EUR; analysts may approve up to 500 EUR."
    reordered = "Analysts may approve up to 500 EUR; managers may approve up to 5000 EUR."
    assert _is_duplicate_content(_norm(reordered), _norm(first))
    assert _contradiction_reasons(reordered, first) == []


@pytest.mark.parametrize(
    "candidate, existing",
    [
        (
            "Limit is 5.000 EUR per invoice for every regional manager.",
            "Limit is 5000 EUR per invoice for every regional manager.",
        ),
        (
            "Limit is 5,000 EUR per invoice for every regional manager.",
            "Limit is 5.000 EUR per invoice for every regional manager.",
        ),
        (
            "Budget is 1.250.000 EUR for the whole region this fiscal year.",
            "Budget is 1250000 EUR for the whole region this fiscal year.",
        ),
        (
            "Budget is 1,250,000 EUR for the whole region this fiscal year.",
            "Budget is 1.250.000 EUR for the whole region this fiscal year.",
        ),
        (
            "The approval rate threshold is 5,5 percent of all invoices.",
            "The approval rate threshold is 5.5 percent of all invoices.",
        ),
        (
            "The approval rate threshold is 5.50 percent of all invoices.",
            "The approval rate threshold is 5.5 percent of all invoices.",
        ),
        (
            "The approved invoice limit is 1.000,00 EUR per manager.",
            "The approved invoice limit is 1,000.00 EUR per manager.",
        ),
        (
            "The approved invoice limit is 1.000,00 EUR per manager.",
            "The approved invoice limit is 1000 EUR per manager.",
        ),
    ],
)
def test_equivalent_number_spellings_are_not_a_change(candidate, existing):
    assert _contradiction_reasons(candidate, existing) == []


@pytest.mark.parametrize(
    "candidate, existing",
    [
        (
            "The approval rate threshold is 5.5 percent of all invoices.",
            "The approval rate threshold is 55 percent of all invoices.",
        ),
        (
            "Limit is 5.000 EUR per invoice for every regional manager.",
            "Limit is 500 EUR per invoice for every regional manager.",
        ),
        (
            "The approval rate threshold is 5.5 percent of all invoices.",
            "The approval rate threshold is 5.6 percent of all invoices.",
        ),
        (
            "The approved invoice limit is 1.000,00 EUR per manager.",
            "The approved invoice limit is 1 EUR per manager.",
        ),
        (
            "The approved invoice limit is 1,000.00 EUR per manager.",
            "The approved invoice limit is 1 EUR per manager.",
        ),
    ],
)
def test_different_numbers_are_a_change(candidate, existing):
    assert _contradiction_reasons(candidate, existing) == ["numeric_change"]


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
