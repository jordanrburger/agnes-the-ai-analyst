from src.corporate_memory.policy import policy_decision


def test_non_memory_proposals_always_wait_for_review():
    proposal = {
        "target_kind": "semantic_model",
        "action": "create",
        "status": "verified",
        "support_distinct_users": 9,
        "directive_findings": [],
        "payload": {"domain_ids": ["d1"], "conflict_item_ids": []},
    }
    assert policy_decision(proposal, {"approval_policy": "auto", "min_distinct_users": 1}) == "review"


def test_a_memory_proposal_without_a_recorded_kind_is_still_judged_on_its_merits():
    proposal = {
        "action": "create",
        "status": "verified",
        "support_distinct_users": 9,
        "directive_findings": [],
        "payload": {"domain_ids": ["d1"], "conflict_item_ids": []},
    }
    assert policy_decision(proposal, {"approval_policy": "auto", "min_distinct_users": 1}) == "auto"
