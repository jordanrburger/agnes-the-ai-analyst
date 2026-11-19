from types import SimpleNamespace

import pytest

from src.corporate_memory.conflict_owner import authored_by, signal_author
from src.corporate_memory.policy import policy_decision
from src.corporate_memory.signal_pass import credited_user, sole_author
from src.session_analysis.record import Message

AUTO = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}
TRUSTING_AUTO = {**AUTO, "trust_upstream_approval": True}


def _proposal(**overrides):
    base = {
        "action": "create",
        "status": "verified",
        "support_distinct_users": 2,
        "directive_findings": [],
        "payload": {"domain_ids": ["md_finance"], "conflict_item_ids": []},
    }
    base.update(overrides)
    return base


def test_a_verified_well_supported_single_domain_create_is_auto():
    assert policy_decision(_proposal(), AUTO) == "auto"


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "unverified"},
        {"action": "retire"},
        {"action": "resolve_conflict"},
        {"support_distinct_users": 1},
        {"directive_findings": [{"kind": "slash_command"}]},
        {"payload": {"domain_ids": ["md_finance", "md_data"], "conflict_item_ids": []}},
        {"payload": {"domain_ids": [], "conflict_item_ids": []}},
        {"payload": {"domain_ids": ["md_finance"], "conflict_item_ids": ["mem_2"]}},
    ],
)
def test_anything_short_of_every_condition_waits_for_a_person(overrides):
    assert policy_decision(_proposal(**overrides), AUTO) == "review"


@pytest.mark.parametrize("config", [AUTO, TRUSTING_AUTO])
def test_an_admin_only_proposal_always_waits_for_a_person(config):
    payload = {"domain_ids": ["md_finance"], "conflict_item_ids": [], "admin_only": True, "approved_upstream": True}
    assert policy_decision(_proposal(payload=payload), config) == "review"


@pytest.mark.parametrize("config", [AUTO, TRUSTING_AUTO])
def test_a_proposal_passed_to_the_decision_owners_always_waits_for_a_person(config):
    passed = {"by": "curator", "at": "2026-11-18T00:00:00+00:00", "reason": "A partner decides this"}
    payload = {
        "domain_ids": ["md_finance"],
        "conflict_item_ids": [],
        "approved_upstream": True,
        "passed_to_owners": passed,
    }
    assert policy_decision(_proposal(payload=payload), config) == "review"


@pytest.mark.parametrize("config", [None, {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}])
def test_review_policy_or_no_configuration_never_applies(config):
    assert policy_decision(_proposal(), config) == "review"


@pytest.mark.parametrize("hint", ["team", "engagement", "personal"])
def test_a_lesson_scoped_below_the_organisation_always_waits_for_a_person(hint):
    proposal = _proposal(payload={"domain_ids": ["md_finance"], "conflict_item_ids": [], "audience_hint": hint})
    assert policy_decision(proposal, AUTO) == "review"


@pytest.mark.parametrize("hint", ["org-wide", None])
def test_an_org_wide_or_absent_hint_does_not_block_auto(hint):
    proposal = _proposal(payload={"domain_ids": ["md_finance"], "conflict_item_ids": [], "audience_hint": hint})
    assert policy_decision(proposal, AUTO) == "auto"


TRUSTING = {"enabled": True, "approval_policy": "review", "min_distinct_users": 2, "trust_upstream_approval": True}


def _upstream(**overrides):
    base = _proposal(
        support_distinct_users=0,
        payload={"domain_ids": ["md_finance"], "conflict_item_ids": [], "approved_upstream": True},
    )
    base.update(overrides)
    return base


def test_an_approved_upstream_note_is_auto_without_support_or_the_auto_policy():
    assert policy_decision(_upstream(), TRUSTING) == "auto"


@pytest.mark.parametrize("action", ["create", "update"])
def test_the_trust_path_covers_create_and_update(action):
    assert policy_decision(_upstream(action=action), TRUSTING) == "auto"


def test_the_trust_path_accepts_the_org_wide_audience_hint():
    payload = {
        "domain_ids": ["md_finance"],
        "conflict_item_ids": [],
        "approved_upstream": True,
        "audience_hint": "org-wide",
    }
    assert policy_decision(_upstream(payload=payload), TRUSTING) == "auto"


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "unverified"},
        {"action": "retire"},
        {"action": "resolve_conflict"},
        {"directive_findings": [{"kind": "slash_command"}]},
        {"payload": {"domain_ids": ["md_finance", "md_data"], "conflict_item_ids": [], "approved_upstream": True}},
        {"payload": {"domain_ids": [], "conflict_item_ids": [], "approved_upstream": True}},
        {"payload": {"domain_ids": ["md_finance"], "conflict_item_ids": ["mem_2"], "approved_upstream": True}},
        {"payload": {"domain_ids": ["md_finance"], "conflict_item_ids": []}},
        {
            "payload": {
                "domain_ids": ["md_finance"],
                "conflict_item_ids": [],
                "approved_upstream": True,
                "audience_hint": "finance team",
            }
        },
        {"target_kind": "annotation"},
    ],
)
def test_the_trust_path_still_needs_every_other_condition(overrides):
    assert policy_decision(_upstream(**overrides), TRUSTING) == "review"


@pytest.mark.parametrize("flag", [False, None])
def test_trust_off_means_review(flag):
    config = {**TRUSTING, "trust_upstream_approval": flag}
    assert policy_decision(_upstream(), config) == "review"


def test_a_missing_key_means_review():
    assert policy_decision(_upstream(), {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}) == "review"


@pytest.mark.parametrize(
    ("proposal", "config", "expected"),
    [
        (_proposal(action="update", created_by="improvement-agent"), AUTO, "review"),
        (_upstream(action="update", created_by="improvement-agent"), TRUSTING, "review"),
        (
            _proposal(
                action="update",
                created_by="improvement-agent",
                payload={"domain_ids": ["md_finance"], "conflict_item_ids": [], "conflict_aware": True},
            ),
            AUTO,
            "auto",
        ),
        (_proposal(action="update", created_by="memory-check-runner"), AUTO, "auto"),
    ],
)
def test_an_agent_update_from_before_conflicts_were_separated_waits_for_a_person(proposal, config, expected):
    assert policy_decision(proposal, config) == expected


def _conflict(**overrides):
    return _proposal(**{"action": "resolve_conflict", "support_distinct_users": 1, **overrides})


def test_a_contradiction_its_owner_taught_is_auto():
    assert policy_decision(_conflict(), AUTO, owner="u_owner") == "auto"


@pytest.mark.parametrize(
    ("owner", "config"),
    [(None, AUTO), ("u_owner", {**AUTO, "approval_policy": "review"})],
)
def test_a_contradiction_waits_for_a_person_without_its_owner_or_the_auto_policy(owner, config):
    assert policy_decision(_conflict(), config, owner=owner) == "review"


_TURNS = (
    Message("user", "Book economy class on flights under 6 hours."),
    Message("assistant", "The travel policy document says business class on any flight."),
    Message("user", "Our CFO decided economy from now on.", by_other_person=True, author_user_id="u_other"),
    Message("user", "Agreed.", by_other_person=True, author_user_id=None),
)


def _session_signal(turn_ids, **overrides):
    record = SimpleNamespace(user_id="u_owner", messages=_TURNS)
    return {
        "origin": "session_analysis",
        "user_id": credited_user(record, turn_ids),
        "author_user_id": sole_author(record, turn_ids),
        "confirmed_by_user": True,
        **overrides,
    }


@pytest.mark.parametrize(
    ("turn_ids", "expected"),
    [
        ([0], "u_owner"),
        ([0, 2], None),
        ([1], None),
        ([2], None),
        ([3], None),
    ],
    ids=["own-turn", "several-authors", "assistant-turn", "another-person", "unresolved-author"],
)
def test_only_a_statement_its_owner_typed_names_an_author(turn_ids, expected):
    assert signal_author(_session_signal(turn_ids)) == expected


def test_a_withdrawn_or_unconfirmed_statement_names_no_author():
    assert signal_author(_session_signal([0], withdrawn_at="2026-10-20")) is None
    assert signal_author(_session_signal([0], confirmed_by_user=False)) is None
    assert signal_author(_session_signal([0], confirmed_by_user=None)) is None


def test_the_author_is_kept_only_for_the_words_they_typed():
    typed = _session_signal([0], statement="Book economy class on flights under 6 hours.")

    assert authored_by(typed, "book  economy class on flights under 6 hours.")["user_id"] == "u_owner"
    assert authored_by(typed, "Book economy class on every flight.") is None


@pytest.mark.parametrize(
    ("config", "baseline", "candidate", "closes"),
    [
        ({**AUTO, "settle_unproven": True}, 1.0, 1.0, True),
        ({**AUTO, "settle_unproven": True}, 2 / 3, 2 / 3, False),
        ({**AUTO, "settle_unproven": False}, 1.0, 1.0, False),
        ({**AUTO, "approval_policy": "review", "settle_unproven": True}, 1.0, 1.0, False),
    ],
)
def test_only_a_create_every_baseline_answer_passes_closes_as_already_known(config, baseline, candidate, closes):
    from src.corporate_memory.policy import already_known

    evaluation = {"status": "unverified", "reason": "no_lift", "baseline_rate": baseline, "candidate_rate": candidate}
    assert already_known(_proposal(status="unverified"), config, evaluation) is closes
