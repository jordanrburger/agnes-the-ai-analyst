import pytest

from src.corporate_memory.policy import policy_decision

AUTO = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}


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
