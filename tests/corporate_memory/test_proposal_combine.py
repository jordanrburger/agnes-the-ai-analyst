from __future__ import annotations

from src.corporate_memory.proposal_combine import combinable, parse_combination

RECIPE = {
    "id": "prop_recipe",
    "target_kind": "memory",
    "status": "unverified",
    "action": "create",
    "payload": {
        "title": "Joining Jira issues to organizations",
        "statement": "Join issues to organizations with LEFT JOIN LATERAL UNNEST(organization_ids).",
        "scope": "all",
        "domain_ids": ["md_data"],
        "statement_kind": "rule",
    },
}
COMBINED = (
    "Join issues to organizations with LEFT JOIN LATERAL UNNEST(organization_ids), because a comma UNNEST drops "
    "issues without an organization. A few organization ids stay unmatched, because deleted organizations are "
    "still referenced."
)
REPLY = {"proposal_id": "[proposal prop_recipe]", "title": "Jira issue organizations", "statement": COMBINED, "reason": "caveat"}


def test_a_combination_names_a_shown_proposal_and_keeps_every_fact_within_the_ceiling():
    combined = parse_combination(REPLY, [RECIPE])
    assert combined is not None
    assert (combined.proposal_id, combined.statement) == ("prop_recipe", COMBINED)
    assert parse_combination({**REPLY, "proposal_id": ""}, [RECIPE]) is None
    assert parse_combination({**REPLY, "proposal_id": "prop_elsewhere"}, [RECIPE]) is None
    assert parse_combination({**REPLY, "statement": ""}, [RECIPE]) is None
    assert parse_combination({**REPLY, "statement": "One. Two. Three. Four."}, [RECIPE]) is None
    assert parse_combination({**REPLY, "statement": " ".join(["word"] * 71)}, [RECIPE]) is None


def test_only_a_waiting_plain_create_of_the_same_domains_and_scope_is_combinable():
    payload = RECIPE["payload"]
    assert combinable(RECIPE, domain_ids=["md_data"], scope="all")
    assert not combinable(RECIPE, domain_ids=["md_sales"], scope="all")
    assert not combinable(RECIPE, domain_ids=["md_data", "md_sales"], scope="all")
    assert not combinable(RECIPE, domain_ids=["md_data"], scope="group:sales")
    assert not combinable(RECIPE, domain_ids=[], scope="all")
    assert not combinable({**RECIPE, "status": "evaluating"}, domain_ids=["md_data"], scope="all")
    assert not combinable({**RECIPE, "status": "rejected"}, domain_ids=["md_data"], scope="all")
    assert not combinable({**RECIPE, "action": "resolve_conflict"}, domain_ids=["md_data"], scope="all")
    for flag in ({"admin_only": True}, {"approved_upstream": True}, {"conflict_item_ids": ["mem_1"]}):
        assert not combinable({**RECIPE, "payload": {**payload, **flag}}, domain_ids=["md_data"], scope="all")
