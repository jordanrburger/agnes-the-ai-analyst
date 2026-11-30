from connectors.llm.exceptions import LLMFormatError
from src.corporate_memory.ai_judge import judge
from src.corporate_memory.autopilot import HELD_CONFLICT, HELD_DEFINED_TERMS, HELD_WIDENS, held_for_people
from src.corporate_memory.improvement_decision import decide_signal
from src.corporate_memory.improvement_prompt import DEFAULT_POLICY, system_prompt
from src.corporate_memory.retrieval import Candidate

SIGNAL = {
    "source": "chat",
    "thread_id": "c1",
    "signal_ordinal": 0,
    "signal_kind": "user_corrected",
    "subject": "ARR",
    "statement": "ARR excludes one-off implementation fees.",
    "evidence_quote": "No, ARR doesn't include one-off implementation fees.",
    "entities": ["ARR"],
}
PROPOSAL = {
    "id": "prop_1",
    "action": "create",
    "target_kind": "memory",
    "payload": {"title": "ARR", "statement": "ARR excludes one-off implementation fees.", "scope": "all"},
    "evidence": [{"evidence_quote": SIGNAL["evidence_quote"], "statement": SIGNAL["statement"]}],
}


class Fake:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls.append({"prompt": prompt, "system": system, "schema": json_schema})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_proposing_without_domains_drops_domain_rules_and_field():
    reply = {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": "ARR",
        "statement": SIGNAL["statement"],
        "statement_kind": "rule",
        "reason": "new",
    }
    fake = Fake(reply)
    decision = decide_signal(SIGNAL, [], [], fake, with_domains=False)
    call = fake.calls[0]
    assert decision.action == "create" and decision.domain_ids == ()
    assert "domain_ids" not in call["schema"]["properties"]
    assert "Memory domains" not in call["prompt"] and "Memory domains" not in call["system"]
    assert system_prompt(DEFAULT_POLICY, with_domains=False) == system_prompt(None, with_domains=False)


def test_conflicts_defined_terms_and_widening_stay_with_people():
    assert held_for_people(PROPOSAL) is None
    conflict = {**PROPOSAL, "payload": {**PROPOSAL["payload"], "conflict_item_ids": ["mem_1"]}}
    assert held_for_people(conflict) == HELD_CONFLICT
    terms = {**PROPOSAL, "payload": {**PROPOSAL["payload"], "defined_terms": ["ARR"]}}
    assert held_for_people(terms) == HELD_DEFINED_TERMS
    widening = {**PROPOSAL, "action": "update", "target_id": "mem_1"}
    assert held_for_people(widening, target_scope="group:g1") == HELD_WIDENS


def test_judge_returns_the_verdict_and_none_on_a_model_error():
    near = [Candidate("item", "mem_2", "ARR", "ARR is annual recurring revenue.", ())]
    fake = Fake({"approve": True, "reason": "A person corrects how ARR is counted, in their own words."})
    verdict = judge(fake, PROPOSAL, neighbours=near, defined_terms=["ARR"])
    assert verdict is not None and verdict.approve and "own words" in verdict.reason
    assert SIGNAL["evidence_quote"] in fake.calls[0]["prompt"] and "ARR is annual" in fake.calls[0]["prompt"]
    assert judge(Fake(LLMFormatError("bad")), PROPOSAL) is None
    assert judge(Fake({"approve": "yes", "reason": "x"}), PROPOSAL) is None


def test_an_organization_note_needs_no_card_only_under_autopilot(monkeypatch):
    from app.chat import approval_policy
    from src.corporate_memory import autopilot

    org = {"scope": "organization", "content": "ARR excludes one-off fees."}
    monkeypatch.setattr(autopilot, "autopilot_on", lambda: True)
    assert approval_policy.autopilot_remember("remember", org)
    assert not approval_policy.autopilot_remember("remember", {**org, "scope": "personal"})
    assert not approval_policy.autopilot_remember("artifact_create", org)
    monkeypatch.setattr(autopilot, "autopilot_on", lambda: False)
    assert not approval_policy.autopilot_remember("remember", org)


def test_a_no_beyond_the_persons_words_is_flagged_and_trimmed():
    from src.corporate_memory.ai_judge import parse_verdict, trim

    assert parse_verdict({"approve": False, "reason": "adds a grain", "beyond_words": True}).beyond_words
    assert not parse_verdict({"approve": True, "reason": "ok", "beyond_words": True}).beyond_words
    assert trim(Fake({"statement": "ARR excludes one-off fees."}), PROPOSAL) == "ARR excludes one-off fees."
    assert trim(Fake({"statement": ""}), PROPOSAL) is None


def test_an_update_that_drops_the_stored_fact_is_flagged_and_repaired():
    from src.corporate_memory.ai_judge import parse_verdict, repair

    assert parse_verdict(
        {"approve": False, "reason": "drops a column", "beyond_words": False, "drops_stored": True}
    ).drops_stored
    update = {**PROPOSAL, "action": "update", "target_id": "mem_1"}
    stored = {"title": "ARR", "statement": "ARR is annual recurring revenue."}
    kept = "ARR is annual recurring revenue and excludes one-off implementation fees."
    assert repair(Fake({"statement": kept}), update, target=stored) == kept
    assert repair(Fake({"statement": kept}), update) is None
