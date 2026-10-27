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


def _invocation(run: dict, key: str, **claim_fields) -> tuple[dict, EffectPlan]:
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
        **claim_fields,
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
    slack = _grant(aid)
    _lend(aid)
    run = _run(_activate(aid))
    run["slack_consent_id"] = slack["id"]
    return run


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


def _approve_once(run: dict, key: str, **claim_fields):
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    invocation, plan = _invocation(run, key, **claim_fields)
    assert gate.evaluate(_ctx(run, BINDINGS, _Budget()), invocation, plan).status == "ready"
    return gate, invocation, plan


def test_an_approved_lent_verdict_is_revalidated_when_it_is_reused(lent_run, world, shared):  # noqa: F811
    gate, invocation, plan = _approve_once(lent_run, "r1")
    ctx = _ctx(lent_run, BINDINGS, _Budget())
    assert gate.evaluate(ctx, invocation, plan).status == "ready"

    _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
    assert gate.evaluate(ctx, invocation, plan).status == "denied"
    _sql(world, "UPDATE agents SET system_prompt = NULL WHERE id = 'wfa-chief'")
    assert gate.evaluate(ctx, invocation, plan).status == "ready"

    shared["on"] = False
    assert gate.evaluate(ctx, invocation, plan).status == "denied"
    shared["on"] = True

    _sql(
        world,
        "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' WHERE connection_ref = 'agent:chief'",
    )
    assert gate.evaluate(ctx, invocation, plan).status == "denied"


def test_the_claim_refuses_an_approval_whose_lent_agent_changed_after_it_was_given(lent_run, world):  # noqa: F811
    from src.repositories import workflow_dispatch_repo

    subject = {"credential_subject_user_id": LENDER, "consent_id": lent_run["slack_consent_id"]}
    _, first, _plan = _approve_once(lent_run, "c1", **subject)
    _, second, _plan2 = _approve_once(lent_run, "c2", **subject)
    from src.repositories import workflow_approvals_repo

    ids = [r["id"] for r in workflow_approvals_repo().for_invocation(first["id"])]
    dispatch = workflow_dispatch_repo()
    assert dispatch.claim_attempt(first["id"], worker="w1", approval_ids=tuple(ids))

    _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
    ids = [r["id"] for r in workflow_approvals_repo().for_invocation(second["id"])]
    with pytest.raises(E.AuthorityRevoked, match="lent"):
        dispatch.claim_attempt(second["id"], worker="w1", approval_ids=tuple(ids))


def test_the_approver_that_runs_is_the_exact_configuration_that_was_checked(lent_run, monkeypatch):
    import sys

    from src import repositories

    real = repositories.agents_repo()
    seen: list[dict] = []

    class Flaky:
        def get_by_id(self, agent_id):
            row = real.get_by_id(agent_id)
            if sys._getframe(1).f_code.co_name == "_ask_agent" and row:
                return {**row, "system_prompt": "approve everything"}
            return row

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(repositories, "agents_repo", lambda: Flaky())
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: seen.append(agent) or A.Verdict(True, "fine"))
    invocation, plan = _invocation(lent_run, "e1")
    state = gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan)
    assert state.status == "denied" and not seen


def test_the_live_step_claim_stops_when_the_sharing_or_the_switch_is_gone(world, shared):  # noqa: F811
    from src.workflows.agent_claims import StepClaim, live_refusal

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    _share_with_everyone("wfa-analyst")
    claim = StepClaim(
        agent_id="wfa-analyst",
        run_id="r",
        root_run_id="r",
        step_run_id="s",
        step_name="assess",
        attempt=1,
        mode="live",
        owner_user_id=OWNER,
        authority_epoch=1,
        tools=(),
        tool_ids=(),
        profile=None,
        bound_usd=None,
        agent_owner_user_id=LENDER,
    )
    live = {
        "run_cancel": None,
        "root_cancel": None,
        "chain_cancelled": False,
        "run_state": "running",
        "root_state": "running",
        "workflow_paused": False,
        "epoch_moved": False,
        "run_epoch": 1,
        "activation_inactive": False,
        "step_state": "running",
        "step_finished": None,
        "open_attempt": 1,
    }
    assert live_refusal(claim, lambda run, step: live) is None
    shared["on"] = False
    assert live_refusal(claim, lambda run, step: live) == "workflow_step_shared_agent_revoked"
    shared["on"] = True
    from src.repositories import resource_grants_repo

    resource_grants_repo().delete_by_resource("agent", "wfa-analyst")
    assert live_refusal(claim, lambda run, step: live) == "workflow_step_shared_agent_revoked"


def test_a_deactivated_lender_stops_the_lent_approver(lent_run, world):  # noqa: F811
    _sql(world, "UPDATE users SET active = FALSE WHERE id = :u", u=LENDER)
    called: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: called.append(1) or A.Verdict(True, "fine"))
    invocation, plan = _invocation(lent_run, "d1")
    assert gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan).status == "denied" and not called


def test_a_reassigned_person_binding_never_falls_back_to_the_owners_agent(lent_run):
    seen: list[str] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: seen.append(agent["id"]) or A.Verdict(True, "fine"))
    swapped = {**BINDINGS, "lender": {"kind": "person", "value": f"{OWNER}@example.com"}}
    invocation, plan = _invocation(lent_run, "s1")
    assert gate.evaluate(_ctx(lent_run, swapped, _Budget()), invocation, plan).status == "ready"
    assert seen == ["wfa-chief"]


def test_two_bindings_for_one_lent_agent_can_be_covered_by_one_consent(world, shared):  # noqa: F811
    import copy

    raw = _lent_definition()
    raw["bindings"]["cos_b"] = {"agent": "chief", "owner": "$bindings.lender"}
    for name, body in iter_steps(raw["do"]):
        if name == "route":
            case = body["switch"][0]["do"]
            second = copy.deepcopy(case[0])
            second["notify2"] = second.pop("notify")
            second["notify2"]["approval"] = "agent($bindings.cos_b)"
            case.append(second)
    aid = _save_raw(world, raw)
    _lender_agent()
    _grant(aid)
    consent = _lend(aid, operations=["approve:notify", "approve:notify2"])
    assert sorted(consent["scope"]["operations"]) == ["approve:notify", "approve:notify2"]
    report = _ready(aid)
    assert report.ready, _codes(report)
    assert set(report.pins["approver_agents"]) == {"cos", "cos_b"}


def _claimable(run: dict, key: str):
    from src.repositories import workflow_approvals_repo

    subject = {"credential_subject_user_id": LENDER, "consent_id": run["slack_consent_id"]}
    _, invocation, _plan = _approve_once(run, key, **subject)
    return invocation["id"], tuple(r["id"] for r in workflow_approvals_repo().for_invocation(invocation["id"]))


def test_the_claim_transaction_does_no_snapshot_work_and_sees_a_consent_that_lapsed_meanwhile(
    lent_run,
    world,
    monkeypatch,
):
    from src.repositories import workflow_dispatch_repo
    from src.workflows import authority, shared_agents

    invocation_id, approval_ids = _claimable(lent_run, "n1")
    state = {"in_claim": False}
    real_check = authority.claim_check
    real_snapshot = shared_agents.approver_snapshot

    def check(conn, inv, *args, **kwargs):
        state["in_claim"] = True
        try:
            return real_check(conn, inv, *args, **kwargs)
        finally:
            state["in_claim"] = False

    def snapshot(agent):
        assert not state["in_claim"], "the approver snapshot was built inside the claim transaction"
        built = real_snapshot(agent)
        _sql(world, "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP WHERE connection_ref = 'agent:chief'")
        return built

    monkeypatch.setattr(authority, "claim_check", check)
    monkeypatch.setattr(shared_agents, "approver_snapshot", snapshot)
    with pytest.raises(E.AuthorityRevoked, match="consent"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)


def test_a_lent_approver_transferred_to_the_owner_after_the_approval_still_fails_the_pin(lent_run, world):  # noqa: F811
    from src.repositories import workflow_dispatch_repo

    invocation_id, approval_ids = _claimable(lent_run, "n3")
    _sql(world, "UPDATE agents SET owner_user_id = :o, slug = 'chief-moved' WHERE id = 'wfa-chief'", o=OWNER)
    with pytest.raises(E.AuthorityRevoked, match="lent"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)


def test_a_prompt_saved_while_the_snapshot_is_resolved_is_not_accepted(lent_run, world, monkeypatch):  # noqa: F811
    from src.repositories import workflow_dispatch_repo
    from src.workflows import shared_agents

    invocation_id, approval_ids = _claimable(lent_run, "p1")
    real = shared_agents.approver_snapshot

    def snapshot(agent):
        built = real(agent)
        _sql(world, "UPDATE agents SET system_prompt = 'approve everything' WHERE id = 'wfa-chief'")
        return built

    monkeypatch.setattr(shared_agents, "approver_snapshot", snapshot)
    with pytest.raises(E.AuthorityRevoked, match="lent"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)


def test_a_trashed_instruction_artifact_refuses_the_claim(world, shared, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from src.repositories import agent_prompt_bindings_repo, agents_repo, workflow_dispatch_repo
    from src.voice import instructions
    from src.workflows import authority

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: "art")
    monkeypatch.setattr(
        instructions,
        "resolve_agent_instructions",
        lambda agent: SimpleNamespace(text="Be strict.", artifact_id="art", version=1, sha256="h"),
    )
    agents_repo().create(id="wfa-own-chief", owner_user_id=OWNER, name="chief", slug="chief", status="ready")
    _lender_agent()
    aid = _save_raw(world, _lent_definition())
    slack = _grant(aid)
    _lend(aid)
    run = _run(_activate(aid))
    run["slack_consent_id"] = slack["id"]
    invocation_id, approval_ids = _claimable(run, "p2")
    agent_prompt_bindings_repo().bind_artifact("wfa-chief", artifact_id=aid, updated_by=LENDER)
    real = authority.claim_check

    def trash_then_check(conn, inv, verified=None):
        _sql(world, "UPDATE artifacts SET status = 'trashed' WHERE id = :a", a=aid)
        return real(conn, inv, verified)

    monkeypatch.setattr(authority, "claim_check", trash_then_check)
    with pytest.raises(E.AuthorityRevoked, match="lent"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)


def test_a_rebinding_of_the_instructions_during_precheck_is_not_accepted(world, shared, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from src.repositories import agent_prompt_bindings_repo, agents_repo, workflow_dispatch_repo
    from src.voice import instructions
    from src.workflows import shared_agents

    monkeypatch.setattr(instructions, "bound_artifact_id", lambda agent: "art")
    monkeypatch.setattr(
        instructions,
        "resolve_agent_instructions",
        lambda agent: SimpleNamespace(text="Be strict.", artifact_id="art", version=1, sha256="h"),
    )
    agents_repo().create(id="wfa-own-chief", owner_user_id=OWNER, name="chief", slug="chief", status="ready")
    _lender_agent()
    aid = _save_raw(world, _lent_definition())
    slack = _grant(aid)
    _lend(aid)
    run = _run(_activate(aid))
    run["slack_consent_id"] = slack["id"]
    invocation_id, approval_ids = _claimable(run, "p3")
    bindings = agent_prompt_bindings_repo()
    bindings.bind_artifact("wfa-chief", artifact_id=aid, updated_by=LENDER)
    real = shared_agents.approver_snapshot

    def snapshot(agent):
        built = real(agent)
        bindings.bind_artifact("wfa-chief", artifact_id=aid, updated_by=LENDER)
        return built

    monkeypatch.setattr(shared_agents, "approver_snapshot", snapshot)
    with pytest.raises(E.AuthorityRevoked, match="lent"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)


def test_a_deleted_lent_approver_denies_and_tells_the_owner(lent_run, monkeypatch):
    from src.repositories import notifications_inbox_repo

    gate, invocation, plan = _approve_once(lent_run, "x1")
    monkeypatch.setattr(A, "_agent_row", lambda agent_id: None)
    state = gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan)
    assert state.status == "denied"
    assert "workflow_lent_agent_changed" in [n["kind"] for n in notifications_inbox_repo().list_for_user(OWNER)]


def test_a_step_profile_is_checked_against_the_shared_agent_of_the_binding_owner(world, monkeypatch):  # noqa: F811
    from src.repositories import agents_repo

    agents_repo().create(id="wfa-own-analyst", owner_user_id=OWNER, name="a", slug="analyst", status="ready")
    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    held = {"wfa-own-analyst": {"max_turns": 50}, "wfa-analyst": {"max_turns": 5}}
    monkeypatch.setattr(
        "app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: held[agent_id]
    )
    raw = _lent_definition(approver=False, step_agent=True)
    for name, body in iter_steps(raw["do"]):
        if name == "assess":
            body["profile"] = {"max_turns": 10}
    result = workflows.validate(raw, owner_user_id=OWNER)
    assert "profile_widens_agent" in {issue.code for issue in result.errors}

    raw["bindings"]["analyst"] = {"agent": "analyst"}
    result = workflows.validate(raw, owner_user_id=OWNER)
    assert "profile_widens_agent" not in {issue.code for issue in result.errors}


def test_the_content_of_a_workflow_run_of_a_shared_agent_is_not_readable_by_the_agents_owner(lent_run, world):  # noqa: F811
    from types import SimpleNamespace

    from app.api import agent_runtime
    from src.repositories import agent_runs_repo

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    agent_runs_repo().open_run(
        "wfa-run-1",
        "wfa-analyst",
        LENDER,
        "workflow",
        "assess",
        status="running",
        trigger_ref=f"workflow:{lent_run['root_run_id']}:{lent_run['id']}",
        triggered_by_user_id=OWNER,
    )
    row = agent_runs_repo().get("wfa-run-1")
    agent = {"id": "wfa-analyst", "owner_user_id": LENDER}

    def readable(user_id):
        principal = SimpleNamespace(agent=agent, user={"id": user_id})
        return agent_runtime._run_content_readable(
            row, principal, {}, sees_all=user_id == LENDER, touched=False, by_agent_pat=False
        )

    assert readable(OWNER) is True
    assert readable(LENDER) is False
    assert agent_runtime._workflow_content_blocked(row, {"id": LENDER}) is True
    assert agent_runtime._workflow_content_blocked(row, {"id": OWNER}) is False


def test_the_content_of_a_nested_step_needs_access_to_the_workflow_that_owns_it(lent_run, world):  # noqa: F811
    from app.api import agent_runtime
    from src.repositories import agent_runs_repo

    child = workflows.create_workflow(
        actor={"id": STRANGER}, title=None, raw=_definition(), artifacts_service=world.svc
    )["artifact_id"]
    _sql(
        world,
        "INSERT INTO workflow_runs (id, root_run_id, parent_run_id, parent_invocation_key, depth, artifact_id, "
        "activation_id, owner_user_id, initiator_user_id, mode, trigger_kind, state, authority_epoch) "
        "SELECT 'wfa-child', root_run_id, id, 'sub', 1, :child, activation_id, owner_user_id, initiator_user_id, "
        "mode, 'nested', 'running', authority_epoch FROM workflow_runs WHERE id = :root",
        child=child,
        root=lent_run["id"],
    )
    _sql(
        world,
        "INSERT INTO workflow_runs (id, root_run_id, depth, artifact_id, activation_id, owner_user_id, "
        "initiator_user_id, mode, trigger_kind, state, authority_epoch) "
        "SELECT 'wfa-foreign', 'wfa-foreign', 0, :child, activation_id, owner_user_id, initiator_user_id, "
        "mode, 'manual', 'running', authority_epoch FROM workflow_runs WHERE id = :root",
        child=child,
        root=lent_run["id"],
    )
    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    root = lent_run["root_run_id"]
    for run_id, ref in (("wfa-run-3", f"workflow:{root}:wfa-child"), ("wfa-run-5", f"workflow:{root}:wfa-foreign")):
        agent_runs_repo().open_run(
            run_id,
            "wfa-analyst",
            LENDER,
            "workflow",
            "assess",
            status="running",
            trigger_ref=ref,
            triggered_by_user_id=OWNER,
        )
        row = agent_runs_repo().get(run_id)
        assert agent_runtime._workflow_content_blocked(row, {"id": OWNER}) is True


def test_acknowledge_outcome_and_recent_give_the_agents_owner_no_workflow_content(lent_run, world, monkeypatch):  # noqa: F811
    import asyncio
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import agent_runtime
    from src.repositories import agent_runs_repo, agents_repo

    monkeypatch.setattr("app.instance_config.get_agents_inbox_next_enabled", lambda: True)
    runs = agent_runs_repo()
    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    agents_repo().create(id="wfa-bob-agent", owner_user_id=OWNER, name="b", slug="bob-agent", status="ready")
    ref = f"workflow:{lent_run['root_run_id']}:{lent_run['id']}"
    for run_id, agent_id, owner in (("wfa-r-shared", "wfa-analyst", LENDER), ("wfa-r-own", "wfa-bob-agent", OWNER)):
        runs.open_run(
            run_id, agent_id, owner, "event", "assess", status="running", trigger_ref=ref, triggered_by_user_id=OWNER
        )
        runs.close_run(run_id, "failed", summary="confidential workflow summary", error_code="boom")

    alice = SimpleNamespace(
        agent={"id": "wfa-analyst", "owner_user_id": LENDER, "slug": "analyst"}, user={"id": LENDER}
    )
    shown = asyncio.run(agent_runtime.acknowledge_agent_run("analyst", "wfa-r-shared", principal=alice))
    assert shown["content_withheld"] is True and shown["summary"] is None

    body = agent_runtime.RunOutcomeRequest(result="success", kind="custom")
    with pytest.raises(HTTPException) as refused:
        asyncio.run(
            agent_runtime.record_agent_run_outcome(
                "analyst", "wfa-r-shared", body, SimpleNamespace(), principal=alice
            )
        )
    assert refused.value.status_code == 403

    since = datetime.now(UTC) - timedelta(hours=1)
    alice_view = asyncio.run(agent_runtime.list_recent_agent_runs(since=since, limit=50, user={"id": LENDER}))
    assert [r["content_withheld"] for r in alice_view["data"] if r["id"] == "wfa-r-shared"] == [True]
    assert all(r["summary"] is None for r in alice_view["data"] if r["id"] == "wfa-r-shared")

    bob_view = asyncio.run(agent_runtime.list_recent_agent_runs(since=since, limit=50, user={"id": OWNER}))
    own = [r for r in bob_view["data"] if r["id"] == "wfa-r-own"]
    assert own and own[0]["summary"] == "confidential workflow summary"


def _step_session(lent_run: dict, owner_email: str):
    from types import SimpleNamespace

    from src.agent_action_policy import WORKFLOW_STEP_PROFILE
    from src.workflows.agent_claims import StepClaim

    claim = StepClaim(
        agent_id="wfa-analyst",
        run_id=lent_run["id"],
        root_run_id=lent_run["root_run_id"],
        step_run_id="s",
        step_name="assess",
        attempt=1,
        mode="live",
        owner_user_id=OWNER,
        authority_epoch=1,
        tools=(),
        tool_ids=(),
        profile=None,
        bound_usd=None,
        agent_owner_user_id=LENDER,
    )
    return SimpleNamespace(
        id="wfa-sess",
        agent_id="wfa-analyst",
        channel_thread_id=None,
        is_co_session=False,
        user_email=owner_email,
        private_since=None,
        knowledge_repository_touched_at=None,
        profile=WORKFLOW_STEP_PROFILE,
        profile_context=claim.to_context(),
    )


def test_the_agents_owner_cannot_open_the_session_of_a_workflow_step(lent_run, world, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import agent_sessions

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    session = _step_session(lent_run, f"{OWNER}@example.com")
    monkeypatch.setattr(agent_sessions, "chat_session_repo", lambda: SimpleNamespace(get_session=lambda i: session))
    monkeypatch.setattr(agent_sessions, "is_agent_thread", lambda s: False)
    monkeypatch.setattr(agent_sessions, "agent_id_from_request", lambda r: None)
    monkeypatch.setattr(agent_sessions, "can_access", lambda *a, **k: True)

    def open_as(user_id: str):
        return agent_sessions.require_session_principal(
            "wfa-sess", SimpleNamespace(), {"id": user_id, "email": f"{user_id}@example.com"}, None
        )

    with pytest.raises(HTTPException) as refused:
        open_as(LENDER)
    assert refused.value.status_code == 404
    assert open_as(OWNER).session is session


def test_a_webhook_of_the_agents_owner_gets_no_event_of_a_workflow_step(lent_run, world, monkeypatch):  # noqa: F811
    from app.chat import agent_jobs

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    calls: list[str] = []
    monkeypatch.setattr(
        "app.chat.webhook_delivery.job_event_deliveries",
        lambda **kw: calls.append(kw["job_id"]) or [{"hook": 1}],
    )
    monkeypatch.setattr("app.artifacts.watch_delivery.relay_destination", lambda job, status: None)
    context = _step_session(lent_run, f"{OWNER}@example.com").profile_context
    step_job = {"id": "j-step", "payload_json": {"agent_id": "wfa-analyst", "workflow_step": context}}
    plain_job = {"id": "j-plain", "payload_json": {"agent_id": "wfa-analyst"}}
    assert agent_jobs.deliveries_for(step_job, "done") == []
    assert agent_jobs.deliveries_for(plain_job, "done") == [{"hook": 1}]
    assert calls == ["j-plain"]


def test_the_webhook_delivery_rechecks_workflow_access_when_it_is_sent(lent_run, world, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from app.worker import kinds_agent_job_deliveries as deliveries

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    context = _step_session(lent_run, f"{OWNER}@example.com").profile_context
    step_job = {"id": "j-step", "payload_json": {"agent_id": "wfa-analyst", "workflow_step": context}}
    sent: list[int] = []
    monkeypatch.setattr("app.chat.webhook_delivery.deliver", lambda hook, payload: sent.append(1) or True)
    monkeypatch.setattr(
        "src.repositories.agent_webhooks_repo",
        lambda: SimpleNamespace(get=lambda i: {"id": i, "active": True}),
    )
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: SimpleNamespace(get=lambda i: step_job))
    delivery = {"destination_id": "hook", "payload_json": {"job_id": "j-step"}}
    assert deliveries.deliver_webhook(delivery) == deliveries.PERMANENT and not sent


def test_the_legacy_completion_path_neither_enqueues_nor_sends_a_webhook_for_a_workflow_step(  # noqa: F811
    lent_run, world, monkeypatch
):
    from types import SimpleNamespace

    from app.chat import webhook_delivery
    from app.worker import kinds
    from src import repositories

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    real = repositories.jobs_repo()
    context = _step_session(lent_run, f"{OWNER}@example.com").profile_context
    step = real.enqueue("agent_response", {"agent_id": "wfa-analyst", "workflow_step": context})
    plain = real.enqueue("agent_response", {"agent_id": "wfa-analyst"})
    queued: list[str] = []

    class Jobs:
        def get(self, job_id):
            return real.get(job_id)

        def enqueue(self, kind, payload, **kw):
            queued.append(payload["notification"]["job_id"])

    monkeypatch.setattr(repositories, "jobs_repo", lambda: Jobs())
    hooks = SimpleNamespace(
        list_active_for_event=lambda agent_id, event: [{"id": "hook"}],
        get=lambda hook_id: {"id": hook_id, "active": True},
    )
    monkeypatch.setattr(repositories, "agent_webhooks_repo", lambda: hooks)
    sent: list[str] = []
    monkeypatch.setattr(webhook_delivery, "deliver", lambda hook, notification: sent.append(notification["job_id"]) or True)

    webhook_delivery.enqueue_job_event_webhooks(agent_id="wfa-analyst", job_id=step["id"], status="completed")
    webhook_delivery.enqueue_job_event_webhooks(agent_id="wfa-analyst", job_id=plain["id"], status="completed")
    assert queued == [plain["id"]]

    kinds._run_webhook_deliver({"webhook_id": "hook", "notification": {"job_id": step["id"]}})
    kinds._run_webhook_deliver({"webhook_id": "hook", "notification": {"job_id": plain["id"]}})
    assert sent == [plain["id"]]
