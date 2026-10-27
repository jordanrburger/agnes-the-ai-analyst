from __future__ import annotations

import pytest

from src.workflows import approvals as A
from src.workflows import consents as cons
from src.workflows import errors as E
from src.workflows import service as workflows
from src.workflows.actions.common import digest_of
from src.workflows.authority import Operation, authorize_operation
from src.workflows.engine.executors import ApprovalSpec, EffectPlan, StepContext
from src.workflows.readiness import readiness
from src.workflows.validator import iter_steps
from tests.db_pg.test_workflows_authority_pg import (  # noqa: F401
    LENDER,
    OWNER,
    STRANGER,
    Prober,
    _acks,
    _activate,
    _artifacts_env,
    _definition,
    _grant,
    _plan_slack,
    _run,
    _sql,
    switch,
    world,
)

pytestmark = pytest.mark.pg_only

LENDER_EMAIL = f"{LENDER}@example.com"
APPROVE_NOTIFY = "agent:chief"


@pytest.fixture
def shared(monkeypatch, switch):  # noqa: F811
    from app import switches

    state = {"on": True}
    inner = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "workflow_shared_agents" else inner(name, *a, **k),
    )
    return state


def _lent_definition(*, approver: bool = True, step_agent: bool = False) -> dict:
    raw = _definition(consent=True)
    if approver:
        raw["bindings"]["cos"] = {"agent": "chief", "owner": "$bindings.lender"}
        for name, body in iter_steps(raw["do"]):
            if name == "notify":
                body["approval"] = "agent($bindings.cos)"
    if step_agent:
        raw["bindings"]["analyst"] = {"agent": "analyst", "owner": "$bindings.lender"}
        for name, body in iter_steps(raw["do"]):
            if name == "assess":
                body["agent"] = "$bindings.analyst"
    return raw


def _save_raw(world, raw: dict) -> str:  # noqa: F811
    return workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)[
        "artifact_id"
    ]


def _lender_agent(slug: str = "chief", agent_id: str = "wfa-chief", owner: str = LENDER) -> str:
    from src.repositories import agents_repo

    agents_repo().create(id=agent_id, owner_user_id=owner, name=slug, slug=slug, status="ready")
    return agent_id


def _lend(aid: str, **kwargs) -> dict:
    args = {"connection": APPROVE_NOTIFY, "operations": ["approve:notify"]}
    args.update(kwargs)
    return _grant(aid, **args)


def _codes(report) -> set[str]:
    return {c.code for c in report.checks if c.status != "ok"}


def _ready(aid: str):
    return readiness(aid, 1, acknowledged=_acks(aid, Prober()), prober=Prober())


def _share_with_everyone(agent_id: str) -> None:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_groups_repo

    group = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    resource_grants_repo().create(group["id"], "agent", agent_id)


def test_a_lent_approver_is_ready_only_with_the_switch_the_agent_and_a_live_consent(world, shared):  # noqa: F811
    aid = _save_raw(world, _lent_definition())
    _grant(aid)

    shared["on"] = False
    assert "shared_agents_off" in _codes(_ready(aid))
    shared["on"] = True

    assert "agent_missing" in _codes(_ready(aid))
    _lender_agent()
    assert "approver_consent_missing" in _codes(_ready(aid))

    consent = _lend(aid)
    assert consent["scope"]["agent_id"] == "wfa-chief" and consent["scope"]["agent_digest"].startswith("sha256:")
    report = _ready(aid)
    assert report.ready, _codes(report)
    assert report.pins["approver_agents"]["cos"]["agent_id"] == "wfa-chief"

    _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
    assert "approver_agent_changed" in _codes(_ready(aid))


def test_the_lenders_grant_is_refused_when_it_is_not_theirs_not_asked_or_switched_off(world, shared):  # noqa: F811
    aid = _save_raw(world, _lent_definition())

    with pytest.raises(cons.ConsentConnectionUnavailable):
        _lend(aid)
    _lender_agent()
    with pytest.raises(cons.ConsentInvalid):
        _lend(aid, operations=["approve:other"])
    with pytest.raises(cons.ConsentNotRequested):
        _lend(aid, connection="agent:linear-reviewer")
    with pytest.raises(cons.ConsentNotRequested):
        _lend(aid, person_user_id=STRANGER)
    shared["on"] = False
    with pytest.raises(cons.ConsentNotRequested):
        _lend(aid)
    shared["on"] = True
    assert _lend(aid)["connection_ref"] == APPROVE_NOTIFY


def _ctx(run: dict, bindings: dict, budget) -> StepContext:
    return StepContext(
        run_id=run["id"],
        root_run_id=run["root_run_id"],
        depth=0,
        artifact_id=run["artifact_id"],
        activation_id=run["activation_id"],
        owner_user_id=OWNER,
        initiator_user_id=OWNER,
        mode="live",
        authority_epoch=run["authority_epoch"],
        step_run_id="sr",
        step_name="notify",
        step_path="do[3].notify",
        branch="",
        iteration=0,
        attempt=1,
        max_attempts=1,
        invocation_key="k",
        kind="call",
        body={"call": "slack.post_message"},
        resolved={},
        bindings=bindings,
        execution_snapshot={},
        worker="w",
        budget=budget,
    )


class _Budget:
    root_run_id = "x"

    def reserve(self, kind, bound_usd, invocation_id=None):
        return "res"

    def settle(self, reservation_id, actual_usd):
        return True

    def mark_unknown(self, reservation_id):
        return True

    def release(self, reservation_id):
        return True


BINDINGS = {
    "cos": {"kind": "agent", "value": "chief", "owner": "$bindings.lender"},
    "lender": {"kind": "person", "value": LENDER_EMAIL},
}


def _invocation(run: dict, key: str) -> tuple[dict, EffectPlan]:
    from src.repositories import workflow_dispatch_repo

    payload = {"channel": "#support-alerts", "text": key}
    row, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key=key,
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload_hash=digest_of(payload),
        destination_digest="d",
        approvals_required=1,
        evidence_digest=digest_of({"e": 1}),
        policy_digest=digest_of({"p": 1}),
    )
    plan = EffectPlan(
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload=payload,
        destination={"channel": "#support-alerts"},
        evidence={"e": 1},
        policy={"p": 1},
        approvals=(ApprovalSpec("agent", "cos"),),
    )
    return row, plan


@pytest.fixture
def lent_run(world, shared):  # noqa: F811
    from src.repositories import agents_repo

    agents_repo().create(id="wfa-own-chief", owner_user_id=OWNER, name="chief", slug="chief", status="ready")
    _lender_agent()
    aid = _save_raw(world, _lent_definition())
    _grant(aid)
    _lend(aid)
    return _run(_activate(aid))


def test_a_lent_approver_decides_with_the_lenders_agent_never_the_owners_of_the_same_slug(lent_run):
    seen: list[str] = []

    def allow(action, agent):
        seen.append(agent["id"])
        return A.Verdict(True, "fine")

    invocation, plan = _invocation(lent_run, "k1")
    state = A.WorkflowApprovalGate(runner=allow).evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan)
    assert state.status == "ready" and seen == ["wfa-chief"]


def test_a_change_to_the_lent_agent_stops_approvals_and_tells_the_owner(lent_run, world):  # noqa: F811
    from src.repositories import notifications_inbox_repo

    called: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: called.append(1) or A.Verdict(True, "fine"))
    _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
    invocation, plan = _invocation(lent_run, "k2")
    state = gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan)
    assert state.status == "denied" and not called
    kinds = [n["kind"] for n in notifications_inbox_repo().list_for_user(OWNER)]
    assert "workflow_lent_agent_changed" in kinds


def test_a_change_while_the_approver_is_thinking_denies_instead_of_consuming_the_verdict(lent_run, world):  # noqa: F811
    from src.repositories import workflow_approvals_repo

    def edited_meanwhile(action, agent):
        _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
        return A.Verdict(True, "fine")

    invocation, plan = _invocation(lent_run, "k3")
    state = A.WorkflowApprovalGate(runner=edited_meanwhile).evaluate(
        _ctx(lent_run, BINDINGS, _Budget()), invocation, plan
    )
    assert state.status == "denied"
    (row,) = workflow_approvals_repo().for_invocation(invocation["id"])
    assert row["state"] == "denied" and row["decided_via"] == "agent"


def test_withdrawing_the_consent_or_the_switch_stops_the_lent_approver(lent_run, shared):
    from src.repositories import workflow_authority_repo

    allow = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    shared["on"] = False
    invocation, plan = _invocation(lent_run, "k4")
    assert allow.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan).status == "denied"
    shared["on"] = True

    (consent,) = [
        c
        for c in workflow_authority_repo().list_consents(lent_run["artifact_id"], _now())
        if c["connection_ref"] == APPROVE_NOTIFY
    ]
    cons.revoke_consent(user_id=LENDER, artifact_id=lent_run["artifact_id"], consent_id=consent["id"])
    invocation, plan = _invocation(lent_run, "k5")
    assert allow.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan).status == "denied"


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def test_a_shared_agent_runs_a_step_only_while_it_is_shared_with_the_owner(world, shared):  # noqa: F811
    from src.repositories import notifications_inbox_repo, resource_grants_repo, workflow_dispatch_repo

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    aid = _save_raw(world, _lent_definition(approver=False, step_agent=True))
    _grant(aid)

    shared["on"] = False
    assert "agent_other_owner" in _codes(_ready(aid))
    shared["on"] = True
    assert "agent_not_shared" in _codes(_ready(aid))

    _share_with_everyone("wfa-analyst")
    assert _ready(aid).ready
    activation = _activate(aid)
    assert activation["execution_snapshot"]["agents"]["assess"]["agent_owner_user_id"] == LENDER
    assert "workflow_shared_agent" in [n["kind"] for n in notifications_inbox_repo().list_for_user(LENDER)]

    run = _run(activation)
    step = Operation(run["id"], "agent.start", step="assess", agent_slug="analyst")
    assert authorize_operation(step).allowed
    dispatch = workflow_dispatch_repo()
    assert dispatch.claim_attempt(_plan_slack(run, "agent-ok", contract_name="agent.start")["id"], worker="w1")

    resource_grants_repo().delete_by_resource("agent", "wfa-analyst")
    assert authorize_operation(step).code == "agent_not_shared"
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "agent-gone", contract_name="agent.start")["id"], worker="w1")

    _share_with_everyone("wfa-analyst")
    shared["on"] = False
    assert authorize_operation(step).code == "agent_not_shared"
