from __future__ import annotations

from src.session_sensitivity.contract import CategoryResult
from src.session_sensitivity.events import SessionEvent
from src.session_sensitivity.policy import (
    ERASE,
    NORMAL,
    OFF,
    RECORD,
    RESTRICT,
    decide,
    missing_required,
    missing_rule,
    never_looser,
    rule_categories,
    stored_categories,
    with_provided,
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


def test_decide_record_action_changes_nothing():
    actions = {**ACTIONS, "value": RECORD}
    assert decide({"mnpi": _no(), "value": _yes()}, actions) == NORMAL
    assert decide({"mnpi": _yes(), "value": _yes()}, actions) == RESTRICT


def test_missing_required_flags_a_rating_without_an_acted_on_category():
    full = {"mnpi": _no(), "personal": _no(), "pii_high": _no()}
    assert missing_required(full, ACTIONS) is False
    assert missing_required({"mnpi": _no(), "personal": _no()}, ACTIONS) is True
    assert missing_required(full, {**ACTIONS, "value": RECORD}) is True


def test_never_looser_while_running():
    assert never_looser(RESTRICT, NORMAL, running=True) == RESTRICT
    assert never_looser(RESTRICT, NORMAL, running=False) == NORMAL
    assert never_looser(NORMAL, ERASE, running=True) == ERASE
    assert never_looser(None, NORMAL, running=True) == NORMAL


def _events(*flags: bool) -> list[SessionEvent]:
    return [SessionEvent(f"k{i}", "user", "text", None, "sha", flag) for i, flag in enumerate(flags)]


def test_secrets_rule_marks_yes_when_an_event_holds_a_secret():
    categories = {"mnpi": _no(), "personal": _no(), "pii_high": _no()}
    found = rule_categories(_events(False, True), {**ACTIONS, "secrets": RECORD})
    assert found == {"secrets": CategoryResult(score=100.0, decision="yes")}
    assert rule_categories(_events(False), {**ACTIONS, "secrets": RECORD}) == {"secrets": _no(0.0)}
    assert decide({**categories, **found}, {**ACTIONS, "secrets": RECORD}) == NORMAL
    assert decide({**categories, **found}, {**ACTIONS, "secrets": RESTRICT}) == RESTRICT


def test_a_provider_answer_without_secrets_is_not_missing_a_category():
    full = {"mnpi": _no(), "personal": _no(), "pii_high": _no()}
    assert missing_required(full, {**ACTIONS, "secrets": RECORD}) is False
    assert rule_categories(_events(True), {**ACTIONS, "secrets": OFF}) == {}


def test_stored_categories_set_an_unmarked_secrets_answer_aside():
    raw = {"mnpi": {"score": 1.0, "decision": "no"}, "secrets": {"score": 95, "decision": "yes"}}
    assert stored_categories(raw) == ({"mnpi": _no()}, True)
    assert stored_categories({**raw, "secrets": {"score": 0, "decision": "no"}}) == ({"mnpi": _no()}, False)


def test_stored_categories_keep_a_rule_made_secrets_entry():
    raw = {"mnpi": {"score": 1.0, "decision": "no"}, "secrets": {"score": 100.0, "decision": "yes", "by": "rule"}}
    assert stored_categories(raw) == ({"mnpi": _no(), "secrets": _yes(100.0)}, False)


def test_a_providers_secrets_yes_counts_and_its_no_never_loosens_the_scan():
    assert with_provided({"secrets": _no(0.0)}, {"secrets": _yes(95.0)}) == {"secrets": (_yes(95.0), "provider")}
    assert with_provided({"secrets": _yes(100.0)}, {"secrets": _no()}) == {"secrets": (_yes(100.0), "rule")}
    assert with_provided({"secrets": _yes(100.0)}, {"secrets": _yes(95.0)}) == {"secrets": (_yes(100.0), "both")}
    assert with_provided({"secrets": _no(0.0)}, {}) == {"secrets": (_no(0.0), "rule")}
    assert with_provided({}, {"secrets": _yes()}) == {}
    raw = {"secrets": {"score": 95.0, "decision": "yes", "by": "provider"}}
    assert stored_categories(raw) == ({"secrets": _yes(95.0)}, False)
    floored = {"secrets": {"score": 0.0, "decision": "no", "by": "rule", "floor": True}}
    assert stored_categories(floored) == ({"secrets": _no(0.0)}, True)
    assert stored_categories({"secrets": {"floor": True}}) == ({}, True)


def test_a_missing_secrets_verdict_is_stale_only_when_its_action_acts():
    full = {"mnpi": _no(), "personal": _no(), "pii_high": _no()}
    assert missing_rule(full, {**ACTIONS, "secrets": RESTRICT}) is True
    assert missing_rule(full, {**ACTIONS, "secrets": ERASE}) is True
    assert missing_rule(full, {**ACTIONS, "secrets": RECORD}) is False
    assert missing_rule(full, {**ACTIONS, "secrets": OFF}) is False
    assert missing_rule({**full, "secrets": _no()}, {**ACTIONS, "secrets": RESTRICT}) is False
