from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.repositories.workflow_engine_pg import digest_of
from src.voice import outbound
from src.workflows.actions import phone
from src.workflows.actions.errors import ActionBlocked
from src.workflows.engine.executors import AttemptRef, EffectPlan

INPUT = {
    "to": "+420000000002",
    "agent": "scout",
    "agent_id": "agent-1",
    "agent_name": "Scout",
    "represented_owner": {"id": "owner", "name": "Jana"},
    "questions": ["When do you open?"],
    "brief": "Ask about opening hours.",
    "language": "en",
    "disclosure": "Hello",
    "limits": {"max_call_seconds": 1200, "max_cost_usd": "1.000000"},
}
ATTEMPT = AttemptRef(invocation_id="inv_1", attempt_id="att_1", attempt_no=1, keyed=False)


def make_plan(**over) -> EffectPlan:
    content = {**INPUT, **over}
    return EffectPlan(
        contract_name="phone.call",
        effect="write",
        retry="once",
        payload={"contract": "phone.call", "input": content},
        destination={"to": content["to"]},
    )


def make_ctx():
    return SimpleNamespace(
        root_run_id="root",
        run_id="run1",
        step_run_id="sr1",
        owner_user_id="owner",
        invocation_key="do[0].call#0",
        deadline_at=None,
        budget=SimpleNamespace(
            released=[], unknown=[], release=lambda rid: None, mark_unknown=lambda rid: None, reserve=lambda *a: "r1"
        ),
    )


def approval(plan: EffectPlan, **over) -> dict:
    row = {
        "policy": "person",
        "decided_via": "person",
        "state": "consumed",
        "consumed_by_attempt_id": "att_1",
        "payload_hash": digest_of(plan.payload),
    }
    row.update(over)
    return row


@pytest.fixture
def ready(monkeypatch):
    executor = phone.PhoneCall()
    placed: list[object] = []
    plan = make_plan()
    monkeypatch.setattr(phone, "fresh_plan", lambda ctx: plan)
    monkeypatch.setattr(phone.PhoneCall, "authorize", lambda self, p, ctx: SimpleNamespace(allowed=True))
    monkeypatch.setattr(phone, "reauthorize", lambda p, ctx, decision: "owner")
    monkeypatch.setattr(phone, "remaining_seconds", lambda ctx: 3600)
    monkeypatch.setattr(phone, "affordable_seconds", lambda ctx: None)
    approvals = [approval(plan)]
    monkeypatch.setattr(
        "src.repositories.workflow_approvals_repo",
        lambda: SimpleNamespace(for_invocation=lambda invocation_id: approvals),
    )

    def place(request, budget):
        placed.append(request)
        return {"id": "call-1", "state": "queued"}

    monkeypatch.setattr(outbound, "place", place)
    executor.placed = placed
    executor.approvals = approvals
    executor.plan_under_test = plan
    return executor


def test_a_call_without_a_recorded_person_approval_is_refused_before_dialling(ready):
    ready.approvals.clear()
    result = ready.send(make_ctx(), ready.plan_under_test, ATTEMPT)
    assert result.outcome == "rejected" and "approval" in (result.error or "")
    assert ready.placed == []


@pytest.mark.parametrize(
    "over",
    [
        {"payload_hash": "sha256:other"},
        {"policy": "agent"},
        {"decided_via": "agent"},
        {"state": "approved"},
        {"consumed_by_attempt_id": "att_other"},
    ],
)
def test_an_approval_for_another_payload_attempt_or_approver_does_not_count(ready, over):
    ready.approvals[:] = [approval(ready.plan_under_test, **over)]
    result = ready.send(make_ctx(), ready.plan_under_test, ATTEMPT)
    assert result.outcome == "rejected" and ready.placed == []


def test_a_number_changed_after_approval_blocks_the_dial(ready, monkeypatch):
    monkeypatch.setattr(phone, "fresh_plan", lambda ctx: make_plan(to="+420000000007"))
    with pytest.raises(ActionBlocked) as raised:
        ready.send(make_ctx(), ready.plan_under_test, ATTEMPT)
    assert raised.value.code == "plan_changed" and ready.placed == []


def test_an_approved_call_is_placed_once_with_the_approved_content(ready):
    result = ready.send(make_ctx(), ready.plan_under_test, ATTEMPT)
    assert result.outcome == "accepted" and result.output == {"call_id": "call-1", "state": "queued"}
    (request,) = ready.placed
    assert request.to_e164 == INPUT["to"] and request.questions == INPUT["questions"]
    assert request.payload_digest == digest_of(ready.plan_under_test.payload)


def test_a_transient_refusal_blocks_and_a_permanent_one_rejects(ready, monkeypatch):
    def refuse(transient):
        def place(request, budget):
            raise outbound.OutboundRefusal("daily_cap", "held back", transient=transient)

        return place

    monkeypatch.setattr(outbound, "place", refuse(True))
    with pytest.raises(ActionBlocked):
        ready.send(make_ctx(), ready.plan_under_test, ATTEMPT)
    monkeypatch.setattr(outbound, "place", refuse(False))
    assert ready.send(make_ctx(), ready.plan_under_test, ATTEMPT).outcome == "rejected"


def test_a_planned_call_is_replayed_from_its_record_when_the_switch_is_off(monkeypatch):
    stored = make_plan()
    row = {
        "plan": {
            "contract": "phone.call",
            "payload": stored.payload,
            "destination": stored.destination,
            "evidence": {"e": 1},
            "policy": {"p": 1},
        }
    }
    monkeypatch.setattr(phone, "_repo", lambda: SimpleNamespace(get_by_key=lambda root, key: row))
    monkeypatch.setattr(phone, "fresh_plan", lambda ctx: pytest.fail("a placed call is never re-planned"))
    replayed = phone.PhoneCall().plan(make_ctx())
    assert digest_of(replayed.payload) == digest_of(stored.payload) and replayed.retry == "once"
    monkeypatch.setattr("src.workflows.rights.user_is_active", lambda user_id: True)
    verdict = phone.PhoneCall().authorize(replayed, make_ctx())
    assert verdict.allowed and verdict.credential_subject_user_id == "owner"


def test_cancel_keeps_a_placed_calls_cost_unknown_and_frees_an_unplaced_calls_reservation(monkeypatch):
    released: list[str] = []
    unknown: list[str] = []
    ctx = make_ctx()
    ctx.budget = SimpleNamespace(release=released.append, mark_unknown=unknown.append)
    marked: list[str] = []
    rows = {
        "placed": {"id": "c1", "state": "cancelled", "reservation_id": "r1", "submitted_at": "t"},
        "unplaced": {"id": "c2", "state": "cancelled", "reservation_id": "r2", "submitted_at": None},
    }
    current = {"row": rows["placed"]}
    repo = SimpleNamespace(
        get_by_key=lambda root, key: current["row"],
        get=lambda call_id: current["row"],
        mark_cost_settled=lambda call_id, now: marked.append(call_id),
    )
    monkeypatch.setattr(phone, "_repo", lambda: repo)
    monkeypatch.setattr(outbound, "request_cancel", lambda row: True)
    assert phone.PhoneCall().cancel(ctx) is True
    current["row"] = rows["unplaced"]
    assert phone.PhoneCall().cancel(ctx) is True
    assert unknown == ["r1"] and released == ["r2"] and marked == ["c2"]


def test_observation_reports_the_published_result_pending_and_cancelled(monkeypatch):
    rows = {
        "done": {"id": "c", "state": "done", "result": {"outcome": "answered"}},
        "open": {"id": "c", "state": "in_progress", "result": None},
        "cancelled": {"id": "c", "state": "cancelled", "result": None},
    }
    current = {"row": rows["done"]}
    monkeypatch.setattr(phone, "_repo", lambda: SimpleNamespace(get_by_key=lambda root, key: current["row"]))
    monkeypatch.setattr(outbound, "observe", lambda row: row)
    executor = phone.PhoneCall()
    assert executor.observe(make_ctx(), make_plan()).output == {"outcome": "answered"}
    current["row"] = rows["open"]
    pending = executor.observe(make_ctx(), make_plan())
    assert pending.status == "pending" and pending.resume_at is not None
    current["row"] = rows["cancelled"]
    assert executor.observe(make_ctx(), make_plan()).status == "failed"


def _definition_with_a_read() -> dict:
    return {
        "workflow": "branch-call",
        "version": 1,
        "owner": "owner@example.com",
        "goal": "Ask the branch head about what Linear says",
        "trigger": {"schedule": "every 3h"},
        "bindings": {
            "approver": {"person": "ann@example.com"},
            "branch_head": {"phone": "+420000000002"},
            "caller": {"agent": "scout"},
            "project": {"linear_project": "Desk"},
        },
        "do": [
            {"read": {"call": "linear.read_comments", "input": {"project": "$bindings.project"}}},
            {
                "ring": {
                    "action": "phone.call",
                    "input": {
                        "to": "$bindings.branch_head",
                        "agent": "$bindings.caller",
                        "questions": ["Did you see the comments?"],
                        "brief": "Ask.",
                        "language": "en",
                    },
                    "approval": "person($bindings.approver)",
                }
            },
        ],
    }


@pytest.fixture
def phone_switches(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name in {"workflow_phone_calls", "voice_calls"})


def test_a_phone_is_a_disclosure_destination_that_needs_an_acknowledgement(phone_switches, monkeypatch):
    from src.workflows.actions import disclosure
    from src.workflows.validator import validate_definition

    raw = _definition_with_a_read()
    result = validate_definition(raw)
    assert result.valid, [i.public() for i in result.errors]
    assert result.disclosure["blocked"] == []
    (pair,) = result.disclosure["acknowledgements_required"]
    assert pair["source"]["kind"] == "linear_project" and pair["destination"]["kind"] == "phone"

    from src.workflows import contracts
    from src.workflows.actions.common import Destination

    contract = contracts.REGISTRY["phone.call"]
    ctx = SimpleNamespace(owner_user_id="owner", artifact_id="art")
    destinations = [Destination("to", "+420000000002", "branch_head", "phone")]
    monkeypatch.setattr(disclosure, "validate_definition", lambda definition, ctx: result)
    monkeypatch.setattr(disclosure, "pinned_definition", lambda c: (result.normalized, []))
    with pytest.raises(ActionBlocked) as raised:
        disclosure.enforce(ctx, contract, destinations)
    assert raised.value.code == "disclosure_not_acknowledged"
    acknowledged = [
        {
            "source": {"kind": "linear_project", "value": "Desk"},
            "destination": {"kind": "phone", "value": "+420000000002"},
        }
    ]
    monkeypatch.setattr(disclosure, "pinned_definition", lambda c: (result.normalized, acknowledged))
    disclosure.enforce(ctx, contract, destinations)


def test_the_voice_pinned_at_planning_decides_gender_and_disclosure_whatever_the_settings_become_later():
    pins = {"owner_name": "Jana", "agent_name": "Scout", "limits": {}, "voice_name": "Kore"}
    content = phone.voice_content(pins, "cs", "Scout", "Jana")
    assert content["voice_gender"] == "female" and "asistentka" in content["disclosure"]
    assert content["disclosure"].endswith("Hodí se vám teď krátce mluvit?")
    male = phone.voice_content({**pins, "voice_name": "Puck"}, "cs", "Scout", "Jana")
    assert male["voice_gender"] == "male" and digest_of(male) != digest_of(content)
    assert phone.voice_content({"owner_name": "Jana"}, "cs", "Scout", "Jana") == {}


def test_a_plan_approved_under_the_old_template_keeps_its_disclosure_after_the_wording_changes(monkeypatch):
    legacy_pins = {"owner_name": "Jana", "agent_name": "Scout", "limits": {}, "voice_name": "Kore"}
    cs = phone.voice_content(legacy_pins, "cs", "Scout", "Jana")["disclosure"]
    assert "Z tohoto hovoru se pořizuje písemný přepis a ten se uchovává. Hodí se vám teď krátce mluvit?" in cs
    en = phone.pinned_disclosures({**legacy_pins, "voice_name": None}, "en", "Scout", "Jana")["plain"]
    assert "This call is transcribed in writing and the written transcript is kept. I have a few questions" in en

    fresh = phone.render_disclosures(legacy_pins, "cs", "Scout", "Jana")
    assert "přepis" not in fresh["check"] and "přepis" not in fresh["plain"]
    pinned_now = {**legacy_pins, "disclosure_texts": fresh}
    monkeypatch.setattr(
        "src.voice.outbound_prompt.CHECK_DISCLOSURE",
        {"cs": {"female": "Zcela jiný text. {agent} {owner}"}, "en": {"any": "x"}},
    )
    assert phone.voice_content(pinned_now, "cs", "Scout", "Jana")["disclosure"] == fresh["check"]


def test_pins_stored_at_the_first_plan_win_over_a_changed_voice_setting(monkeypatch):
    stored = {"owner_name": "Jana", "voice_name": "Kore"}
    repo = SimpleNamespace(get_step=lambda step_run_id: {"decision": {"phone_pins": stored}})
    monkeypatch.setattr("src.repositories.workflow_engine_repo", lambda: repo)

    def changed():
        raise AssertionError("the live voice must not be read again")

    assert phone.pinned(make_ctx(), changed) == stored
