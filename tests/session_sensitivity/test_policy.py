from __future__ import annotations

from src.session_sensitivity.contract import CategoryResult
from src.session_sensitivity.policy import (
    ERASE,
    NORMAL,
    RESTRICT,
    decide,
    missing_required,
    never_looser,
)

ACTIONS = {"personal": ERASE, "pii_high": ERASE, "mnpi": RESTRICT}


def _yes(score: float = 90.0) -> CategoryResult:
    return CategoryResult(score=score, decision="yes")


def _no(score: float = 1.0) -> CategoryResult:
    return CategoryResult(score=score, decision="no")


def test_decide_erase_wins_over_restrict():
    assert decide({"mnpi": _no(), "personal": _no(), "pii_high": _no()}, ACTIONS) == NORMAL
    assert decide({"mnpi": _yes(), "personal": _no(), "pii_high": _no()}, ACTIONS) == RESTRICT
    assert decide({"mnpi": _yes(), "personal": _yes(), "pii_high": _no()}, ACTIONS) == ERASE


def test_decide_unknown_yes_restricts():
    assert decide({"mnpi": _no(), "legal": _yes()}, ACTIONS) == RESTRICT
    assert decide({"legal": _no()}, ACTIONS) == NORMAL


def test_missing_required_flags_a_rating_without_an_acted_on_category():
    full = {"mnpi": _no(), "personal": _no(), "pii_high": _no()}
    assert missing_required(full, ACTIONS) is False
    assert missing_required({"mnpi": _no(), "personal": _no()}, ACTIONS) is True


def test_never_looser_while_running():
    assert never_looser(RESTRICT, NORMAL, running=True) == RESTRICT
    assert never_looser(RESTRICT, NORMAL, running=False) == NORMAL
    assert never_looser(NORMAL, ERASE, running=True) == ERASE
    assert never_looser(None, NORMAL, running=True) == NORMAL
