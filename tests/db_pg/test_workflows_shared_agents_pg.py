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
def shared(switch):  # noqa: F811
    return switch


def _lent_definition(*, approver: bool = True, step_agent: bool = False) -> dict:
    raw = _definition(consent=True)
    if approver:
        raw["bindings"]["cos"] = {"agent": "chief", "owner": "$bindings.lender"}
        for name, body in iter_steps(raw["do"]):
            if name == "notify":
                body["approval"] = ["agent($bindings.cos)", "person($bindings.lead)"]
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


LENDER_PROMPT = "Lender instructions."


def _set_prompt(world, agent_id: str, prompt: str) -> None:  # noqa: F811
    _sql(world, "UPDATE agents SET system_prompt = :p WHERE id = :a", p=prompt, a=agent_id)


@pytest.fixture
def lent_run(world, shared):  # noqa: F811
    from src.repositories import agents_repo

    agents_repo().create(id="wfa-own-chief", owner_user_id=OWNER, name="chief", slug="chief", status="ready")
    _lender_agent()
    _set_prompt(world, "wfa-chief", LENDER_PROMPT)
    aid = _save_raw(world, _lent_definition())
    slack = _grant(aid)
    _lend(aid)
    run = _run(_activate(aid))
    run["slack_consent_id"] = slack["id"]
    return run


def _pins(run: dict) -> dict:
    from src.repositories import workflow_activations_repo

    return workflow_activations_repo().get(run["activation_id"])["pins"]["borrowed_agents"]


def _approve_once(run: dict, key: str, **claim_fields):
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    invocation, plan = _invocation(run, key, **claim_fields)
    assert gate.evaluate(_ctx(run, BINDINGS, _Budget()), invocation, plan).status == "ready"
    return gate, invocation, plan


def _claimable(run: dict, key: str):
    from src.repositories import workflow_approvals_repo

    subject = {"credential_subject_user_id": LENDER, "consent_id": run["slack_consent_id"]}
    _, invocation, _plan = _approve_once(run, key, **subject)
    return invocation["id"], tuple(r["id"] for r in workflow_approvals_repo().for_invocation(invocation["id"]))


def _stop(world, how: str, run: dict) -> None:  # noqa: F811
    if how == "revoked":
        from datetime import UTC, datetime

        from src.repositories import workflow_authority_repo

        consent = next(
            c
            for c in workflow_authority_repo().list_consents(run["artifact_id"], datetime.now(UTC))
            if c["connection_ref"] == APPROVE_NOTIFY
        )
        cons.revoke_consent(user_id=LENDER, artifact_id=run["artifact_id"], consent_id=consent["id"])
    elif how == "expired":
        _sql(
            world,
            "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' "
            "WHERE connection_ref = 'agent:chief'",
        )
    else:
        _sql(world, "UPDATE users SET active = FALSE WHERE id = :u", u=LENDER)


STOPS = ["revoked", "expired", "lender deactivated"]


def test_a_lent_approver_is_ready_only_with_the_agent_and_a_live_consent(world, shared):  # noqa: F811
    aid = _save_raw(world, _lent_definition())
    _grant(aid)

    assert "agent_missing" in _codes(_ready(aid))
    _lender_agent()
    assert "agent_loan_missing" in _codes(_ready(aid))

    consent = _lend(aid)
    assert consent["scope"]["agent_id"] == "wfa-chief" and consent["scope"]["discloses_instructions"] is True
    assert "copied into runs" in consent["scope"]["disclosure"] and "agent_digest" not in consent["scope"]
    report = _ready(aid)
    assert report.ready, _codes(report)
    assert report.pins["borrowed_agents"]["cos"]["agent_id"].startswith("bw-")

    _sql(world, "UPDATE agents SET system_prompt = 'edited later' WHERE id = 'wfa-chief'")
    assert _ready(aid).ready


def test_a_missing_loan_asks_the_lender_once_and_their_page_lends_it_without_the_workflow(world, shared):  # noqa: F811
    from src.repositories import notifications_inbox_repo

    aid = _save_raw(world, _lent_definition())
    _grant(aid)
    _lender_agent()
    report = _ready(aid)
    assert "agent_loan_missing" in _codes(report) and "agent_missing" not in _codes(report)
    assert cons.ask_lenders(report) == 1
    cons.ask_lenders(report)
    asks = [n for n in notifications_inbox_repo().list_for_user(LENDER) if n["kind"] == cons.ASK_KIND]
    assert len(asks) == 1 and asks[0]["url"] == f"/workflow-consents/{aid}"
    assert cons.consent_request(aid, STRANGER) is None
    shown = {ask["kind"]: ask for ask in cons.consent_request(aid, LENDER)["asks"]}
    assert shown["connection"]["consent"] is not None
    assert (shown["agent"]["connection"], shown["agent"]["consent"]) == (APPROVE_NOTIFY, None)
    assert shown["agent"]["operations"] == ["approve:notify"] and "copied into runs" in shown["agent"]["disclosure"]
    _lend(aid)
    lent = {ask["kind"]: ask for ask in cons.consent_request(aid, LENDER)["asks"]}
    assert lent["agent"]["consent"]["connection_ref"] == APPROVE_NOTIFY
    assert [
        n["resolved_at"] is not None
        for n in notifications_inbox_repo().list_for_user(LENDER)
        if n["kind"] == cons.ASK_KIND
    ] == [True]


def test_the_lenders_grant_is_refused_when_it_is_not_theirs_or_not_asked(world, shared):  # noqa: F811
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
    assert _lend(aid)["connection_ref"] == APPROVE_NOTIFY


def test_activation_copies_the_lent_agent_into_an_agent_of_the_borrower(lent_run):
    from src.repositories import agents_repo, notifications_inbox_repo

    pin = _pins(lent_run)["cos"]
    clone = agents_repo().get_by_id(pin["agent_id"], include_managed=True)
    assert clone["owner_user_id"] == OWNER and clone["status"] == "ready"
    assert clone["system_prompt"] == LENDER_PROMPT and clone["slug"] == pin["slug"]
    assert pin["source_agent_id"] == "wfa-chief" and pin["lender_user_id"] == LENDER
    (notice,) = [n for n in notifications_inbox_repo().list_for_user(LENDER) if n["kind"] == "workflow_agent_borrowed"]
    assert notice["title"] != "Your agent was copied into a workflow" and "your agent chief" in notice["body"]
    assert notice["url"] == f"/workflow-consents/{lent_run['artifact_id']}"


def test_a_lent_approver_runs_the_copy_for_the_borrower_and_nobody_sees_it_through_the_source_agent(lent_run):
    from src.repositories import agent_runs_repo

    seen: list[dict] = []
    budget_events: list[str] = []

    class Budget(_Budget):
        def reserve(self, kind, bound_usd, invocation_id=None):
            budget_events.append(kind)
            return "res"

    gate = A.WorkflowApprovalGate(runner=lambda action, agent: seen.append(agent) or A.Verdict(True, "fine"))
    invocation, plan = _invocation(lent_run, "k1")
    assert gate.evaluate(_ctx(lent_run, BINDINGS, Budget()), invocation, plan).status == "ready"

    clone_id = _pins(lent_run)["cos"]["agent_id"]
    assert [a["id"] for a in seen] == [clone_id]
    assert seen[0]["system_prompt"] == LENDER_PROMPT and seen[0]["owner_user_id"] == OWNER
    assert budget_events == ["approver"]
    runs = agent_runs_repo()
    assert runs.list_for_agent("wfa-chief") == [] and runs.list_for_agent("wfa-own-chief") == []
    (run,) = runs.list_for_agent(clone_id)
    assert run["owner_user_id"] == OWNER and run["triggered_by_user_id"] == OWNER


def test_the_lent_approver_stays_advisory(lent_run):
    from src.repositories import workflow_approvals_repo

    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    bindings = {**BINDINGS, "checker": {"kind": "person", "value": f"{STRANGER}@example.com"}}
    invocation, plan = _invocation(lent_run, "adv")
    plan = EffectPlan(
        **{**plan.__dict__, "approvals": (ApprovalSpec("agent", "cos"), ApprovalSpec("person", "checker"))}
    )
    state = gate.evaluate(_ctx(lent_run, bindings, _Budget()), invocation, plan)
    assert state.status == "pending" and state.detail["stage"] == 2
    assert [r["policy"] for r in workflow_approvals_repo().for_invocation(invocation["id"])] == ["agent", "person"]


@pytest.mark.parametrize("how", STOPS)
def test_every_stop_condition_denies_the_next_approval_and_a_reused_one(lent_run, world, shared, how):  # noqa: F811
    called: list[int] = []

    def runner(action, agent):
        called.append(1)
        return A.Verdict(True, "fine")

    gate = A.WorkflowApprovalGate(runner=runner)
    ctx = _ctx(lent_run, BINDINGS, _Budget())
    invocation, plan = _invocation(lent_run, "s1")
    assert gate.evaluate(ctx, invocation, plan).status == "ready"
    _stop(world, how, lent_run)
    assert gate.evaluate(ctx, invocation, plan).status == "denied"
    fresh, fresh_plan = _invocation(lent_run, "s2")
    assert gate.evaluate(ctx, fresh, fresh_plan).status == "denied" and len(called) == 1


@pytest.mark.parametrize("how", ["expired", "lender deactivated"])
def test_the_claim_refuses_an_approval_once_the_loan_has_ended(lent_run, world, shared, how):  # noqa: F811
    from src.repositories import workflow_dispatch_repo

    dispatch = workflow_dispatch_repo()
    first, first_ids = _claimable(lent_run, "c1")
    second, second_ids = _claimable(lent_run, "c2")
    assert dispatch.claim_attempt(first, worker="w1", approval_ids=first_ids)
    _stop(world, how, lent_run)
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(second, worker="w1", approval_ids=second_ids)


def test_a_borrowed_step_agent_runs_as_a_copy_and_stops_with_the_loan(world, shared):  # noqa: F811
    from src.repositories import agents_repo, workflow_dispatch_repo

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    _set_prompt(world, "wfa-analyst", LENDER_PROMPT)
    aid = _save_raw(world, _lent_definition(approver=False, step_agent=True))
    _grant(aid)
    assert "agent_loan_missing" in _codes(_ready(aid))
    _lend(aid, connection="agent:analyst", operations=["run:assess"])
    activation = _activate(aid)

    entry = activation["execution_snapshot"]["agents"]["assess"]
    assert entry["slug"] == "analyst" and entry["exec_slug"].startswith("borrowed-")
    assert entry["borrowed"]["lender_user_id"] == LENDER
    clone = agents_repo().get_by_id(entry["agent_id"], include_managed=True)
    assert clone["owner_user_id"] == OWNER and clone["system_prompt"] == LENDER_PROMPT

    run = _run(activation)
    step = Operation(run["id"], "agent.start", step="assess", agent_slug="analyst")
    dispatch = workflow_dispatch_repo()
    assert authorize_operation(step).allowed
    assert dispatch.claim_attempt(_plan_slack(run, "agent-ok", contract_name="agent.start")["id"], worker="w1")

    _sql(
        world,
        "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' "
        "WHERE connection_ref = 'agent:analyst'",
    )
    assert authorize_operation(step).code == "agent_loan_ended"
    with pytest.raises(E.AuthorityRevoked):
        dispatch.claim_attempt(_plan_slack(run, "agent-gone", contract_name="agent.start")["id"], worker="w1")


def test_a_step_profile_is_checked_against_the_agent_of_the_binding_owner(world, monkeypatch):  # noqa: F811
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


def test_the_copy_is_managed_the_borrower_cannot_change_it_and_a_tampered_copy_stops_admissions(lent_run, world):  # noqa: F811
    from src.agents_managed import ManagedAgentError
    from src.repositories import (
        agent_action_policy_repo,
        agent_execution_profiles_repo,
        agent_pauses_repo,
        agents_repo,
        resource_grants_repo,
    )

    clone_id = _pins(lent_run)["cos"]["agent_id"]
    repo = agents_repo()
    for change in (
        lambda: repo.update(clone_id, system_prompt=""),
        lambda: repo.soft_delete(clone_id),
        lambda: repo.transfer_owner(clone_id, from_user_id=OWNER, to_user_id=STRANGER, slug="x"),
        lambda: repo.set_scope(clone_id, []),
        lambda: agent_action_policy_repo().replace(clone_id, {}, OWNER),
        lambda: agent_execution_profiles_repo().upsert(
            clone_id,
            sandbox_template=None,
            egress_allow=[],
            max_turns=1,
            tool_timeout_s=None,
            run_budget_usd=None,
            updated_by=OWNER,
        ),
        lambda: agent_pauses_repo().pause(clone_id, OWNER),
        lambda: resource_grants_repo().create("g", "agent", clone_id),
    ):
        with pytest.raises(ManagedAgentError):
            change()
    assert clone_id not in [a["id"] for a in repo.list_for_user(OWNER)]

    called: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: called.append(1) or A.Verdict(True, "fine"))
    _sql(world, "UPDATE agents SET system_prompt = '' WHERE id = :a", a=clone_id)
    invocation, plan = _invocation(lent_run, "t1")
    assert gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan).status == "denied" and not called


def test_a_widened_tool_policy_of_the_copy_stops_admissions(lent_run, world):  # noqa: F811
    from src.repositories import workflow_dispatch_repo

    clone_id = _pins(lent_run)["cos"]["agent_id"]
    invocation_id, approval_ids = _claimable(lent_run, "t2")
    _sql(
        world,
        "INSERT INTO agent_action_tools (agent_id, tool_id, arg_constraints, set_by) "
        "VALUES (:a, 't-comment', '{}'::jsonb, :u)",
        a=clone_id,
        u=OWNER,
    )
    with pytest.raises(E.AuthorityRevoked, match="changed"):
        workflow_dispatch_repo().claim_attempt(invocation_id, worker="w1", approval_ids=approval_ids)
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: A.Verdict(True, "fine"))
    invocation, plan = _invocation(lent_run, "t3")
    assert gate.evaluate(_ctx(lent_run, BINDINGS, _Budget()), invocation, plan).status == "denied"


def test_another_workflow_cannot_bind_the_copy(lent_run, world):  # noqa: F811
    from src.workflows import rights

    pin = _pins(lent_run)["cos"]
    raw = _lent_definition(approver=False)
    raw["bindings"]["other"] = {"agent": pin["slug"]}
    assert "managed_agent" in {issue.code for issue in workflows.validate(raw, owner_user_id=OWNER).errors}
    result, _ = rights.agent_rights(OWNER, pin["slug"])
    assert result.code == "agent_missing"

    called: list[int] = []
    gate = A.WorkflowApprovalGate(runner=lambda action, agent: called.append(1) or A.Verdict(True, "fine"))
    stray = {"other": {"kind": "agent", "value": pin["slug"]}}
    invocation, plan = _invocation(lent_run, "b1")
    plan = EffectPlan(**{**plan.__dict__, "approvals": (ApprovalSpec("agent", "other"),)})
    assert gate.evaluate(_ctx(lent_run, stray, _Budget()), invocation, plan).status == "denied" and not called


def test_one_copy_per_workflow_and_a_deleted_copy_is_made_again_on_activation(lent_run, world):  # noqa: F811
    from src.repositories import agents_repo

    first = _pins(lent_run)["cos"]["agent_id"]
    other = _save_raw(world, _lent_definition())
    _grant(other)
    _lend(other)
    second = _activate(other)["pins"]["borrowed_agents"]["cos"]["agent_id"]
    assert second != first

    _sql(world, "UPDATE agents SET deleted_at = CURRENT_TIMESTAMP WHERE id = :a", a=first)
    renewed = _activate(lent_run["artifact_id"])["pins"]["borrowed_agents"]["cos"]["agent_id"]
    assert renewed.startswith(first) and renewed != first
    assert agents_repo().get_by_id(renewed, include_managed=True)["deleted_at"] is None


def test_a_rework_approval_by_a_lent_agent_or_the_owner_runs_under_the_borrower(lent_run):  # noqa: F811
    from src.repositories import (
        agent_runs_repo,
        workflow_activations_repo,
        workflow_approvals_repo,
        workflow_dispatch_repo,
    )

    pin = _pins(lent_run)["cos"]
    approvers = workflow_activations_repo().get(lent_run["activation_id"])["execution_snapshot"]["approvers"]
    assert approvers["cos"]["agent_id"] == pin["agent_id"] and approvers["cos"]["slug"] == pin["slug"]

    bindings = {**BINDINGS, "checker": {"kind": "person", "value": f"{STRANGER}@example.com"}}
    either = ApprovalSpec("agent", "cos", escalate_person=True, escalate_binding="checker", offer_escalation=True)

    def decide(key: str, verdict: A.Verdict):
        invocation, plan = _invocation(lent_run, key)
        plan = EffectPlan(**{**plan.__dict__, "approvals": (either,)})
        gate = A.WorkflowApprovalGate(runner=lambda action, agent: verdict)
        return gate.evaluate(_ctx(lent_run, bindings, _Budget()), invocation, plan), invocation

    allowed, _ = decide("rw1", A.Verdict(True, "fine"))
    assert allowed.status == "ready"
    denied, denied_invocation = decide("rw2", A.Verdict(False, "wrong tone, shorten it"))
    assert denied.status == "denied"
    (row,) = workflow_approvals_repo().for_invocation(denied_invocation["id"])
    assert row["state"] == "denied" and "shorten" in str(row.get("decision_reason"))
    escalated, escalated_invocation = decide("rw3", A.Verdict(False, "not sure", escalate=True))
    assert escalated.status == "pending"
    escalated_rows = workflow_approvals_repo().for_invocation(escalated_invocation["id"])
    assert {r["policy"] for r in escalated_rows} == {"agent", "person"}

    runs = agent_runs_repo()
    assert runs.list_for_agent("wfa-chief") == []
    assert {r["owner_user_id"] for r in runs.list_for_agent(pin["agent_id"])} == {OWNER}

    subject = {"credential_subject_user_id": LENDER, "consent_id": lent_run["slack_consent_id"]}
    claimable, ids = _claimable(lent_run, "rw4")
    assert workflow_dispatch_repo().claim_attempt(claimable, worker="w1", approval_ids=ids)
    assert subject


def test_a_lent_approver_in_an_agent_or_person_stage_needs_the_consent_for_that_step(world, shared, monkeypatch):  # noqa: F811
    import copy

    raw = _lent_definition()
    for name, body in iter_steps(raw["do"]):
        if name == "route":
            case = body["switch"][0]["do"]
            second = copy.deepcopy(case[0])
            second["notify2"] = second.pop("notify")
            second["notify2"]["approval"] = "agent($bindings.cos) or person($bindings.lender)"
            case.append(second)
    from src.workflows import shared_agents

    uses = shared_agents.agent_uses(raw)
    assert uses["cos"] == {"approve:notify", "approve:notify2"}


def test_a_lender_who_does_not_exist_is_replaced_by_the_owner(world, shared):  # noqa: F811
    raw = _lent_definition()
    raw["bindings"]["lender"] = {"person": "ghost@example.com"}
    aid = _save_raw(world, raw)
    check = next(c for c in readiness(aid, 1, prober=Prober()).checks if c.code == "agent_lender_unknown")
    shown = check.public(admin=False, owner=True)
    assert shown["fix_actor"] == "owner" and shown["fix_link"] == f"/workflows/{aid}?designer=1"


@pytest.mark.parametrize("how", ["revoked", "expired"])
def test_a_loan_that_ends_during_the_probes_refuses_the_activation_and_leaves_no_copy(world, shared, how):  # noqa: F811
    from src.repositories import agents_repo, notifications_inbox_repo

    _lender_agent()
    aid = _save_raw(world, _lent_definition())
    _grant(aid)
    _lend(aid)
    clone_id = _ready(aid).pins["borrowed_agents"]["cos"]["agent_id"]
    fired: list[bool] = []

    def end_loan() -> None:
        if not fired:
            fired.append(True)
            _stop(world, how, {"artifact_id": aid})

    with pytest.raises(E.WorkflowError):
        _activate(aid, Prober(hook=end_loan))
    assert fired
    assert agents_repo().get_by_id(clone_id, include_managed=True) is None
    assert "workflow_agent_borrowed" not in [n["kind"] for n in notifications_inbox_repo().list_for_user(LENDER)]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"system_prompt": "x" * 4001}, id="instructions over the limit"),
        pytest.param({"model": "not-a-real-model"}, id="unsupported model"),
    ],
)
def test_a_lent_approver_the_runtime_would_refuse_is_not_ready(world, shared, change):  # noqa: F811
    _lender_agent()
    column, value = next(iter(change.items()))
    _sql(world, f"UPDATE agents SET {column} = :v WHERE id = 'wfa-chief'", v=value)
    aid = _save_raw(world, _lent_definition())
    _grant(aid)
    _lend(aid)
    report = _ready(aid)
    assert not report.ready
    assert "approver_unusable" in _codes(report)


LIVE_STEP_STATE = {
    "run_state": "running",
    "run_cancel": None,
    "run_epoch": 3,
    "mode": "live",
    "root_state": "running",
    "root_cancel": None,
    "workflow_paused": False,
    "epoch_moved": False,
    "activation_inactive": False,
    "step_state": "running",
    "open_attempt": "1",
    "step_finished": None,
}


@pytest.mark.parametrize(
    "case",
    [
        "live step",
        "no step claim",
        "another agent's step",
        "not a workflow step session",
        "finished step",
        "cancelled run",
        "retired activation",
        "revoked loan",
    ],
)
def test_a_borrowed_copy_authenticates_only_inside_its_own_live_step(world, shared, monkeypatch, case):  # noqa: F811
    import types

    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.agent_action_policy import WORKFLOW_STEP_PROFILE
    from src.repositories import chat_session_repo, users_repo
    from src.workflows import agent_claims
    from src.workflows.agent_claims import StepClaim

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    aid = _save_raw(world, _lent_definition(approver=False, step_agent=True))
    _grant(aid)
    _lend(aid, connection="agent:analyst", operations=["run:assess"])
    entry = _activate(aid)["execution_snapshot"]["agents"]["assess"]
    clone_id = entry["agent_id"]

    state = dict(LIVE_STEP_STATE)
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
    monkeypatch.setattr(
        "src.repositories.workflow_engine_repo",
        lambda: types.SimpleNamespace(step_claim_state=lambda run_id, step_run_id: dict(state) if state else None),
    )

    def claim_for(agent_id: str) -> dict:
        return StepClaim(
            agent_id=agent_id,
            run_id="r",
            root_run_id="r",
            step_run_id="sr",
            step_name="assess",
            attempt=1,
            mode="live",
            owner_user_id=OWNER,
            authority_epoch=3,
            tools=(),
            tool_ids=(),
            profile=None,
            bound_usd=None,
            loan=entry["borrowed"],
        ).to_context()

    context = {"agent_id": clone_id} if case == "no step claim" else claim_for(clone_id)
    if case == "another agent's step":
        context = claim_for("bw-someotheragent")
    if case == "finished step":
        state.clear()
    elif case == "cancelled run":
        state["run_cancel"] = "t"
    elif case == "retired activation":
        state["activation_inactive"] = True
    elif case == "revoked loan":
        _sql(
            world,
            "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' "
            "WHERE connection_ref = 'agent:analyst'",
        )
    session = chat_session_repo().create_session(
        user_email=users_repo().get_by_id(OWNER)["email"],
        surface=Surface.API,
        agent_id=clone_id,
        profile=None if case == "not a workflow step session" else WORKFLOW_STEP_PROFILE,
        profile_context=context,
    )
    principal, reason = resolve_token_to_user(None, mint_agent_session_jwt(session.id))
    if case == "live step":
        assert principal is not None, reason
        assert principal.agent_id == clone_id
    else:
        assert principal is None and reason == "invalid_token"


def _two_loans(world, shared):  # noqa: F811
    _lender_agent()
    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    aid = _save_raw(world, _lent_definition(step_agent=True))
    _grant(aid)
    _lend(aid)
    _lend(aid, connection="agent:analyst", operations=["run:assess"])
    pins = _ready(aid).pins["borrowed_agents"]
    return aid, [pin["agent_id"] for pin in pins.values()]


@pytest.mark.parametrize("failure", ["second copy refused", "consent expires while copying"])
def test_a_refused_activation_leaves_no_copy_of_any_lent_agent(world, shared, monkeypatch, failure):  # noqa: F811
    from src.repositories import agents_repo, notifications_inbox_repo
    from src.workflows import shared_agents

    aid, clone_ids = _two_loans(world, shared)
    assert len(clone_ids) == 2
    real = shared_agents.materialize
    calls: list[str] = []

    def flaky(spec, borrower_user_id, clone_id, *args, **kwargs):
        calls.append(clone_id)
        result = real(spec, borrower_user_id, clone_id, *args, **kwargs)
        if len(calls) == 2:
            if failure == "second copy refused":
                raise shared_agents.SpecRefused("the second copy is refused")
            _sql(
                world,
                "UPDATE workflow_consents SET expires_at = CURRENT_TIMESTAMP - interval '1 minute' "
                "WHERE connection_ref = 'agent:analyst'",
            )
        return result

    monkeypatch.setattr(shared_agents, "materialize", flaky)
    with pytest.raises(E.WorkflowError):
        _activate(aid)
    assert len(calls) == 2
    for clone_id in clone_ids:
        assert agents_repo().get_by_id(clone_id, include_managed=True) is None
    assert "workflow_agent_borrowed" not in [n["kind"] for n in notifications_inbox_repo().list_for_user(LENDER)]


@pytest.mark.parametrize("egress", [[], ["api.example.com", "hooks.example.com"]], ids=["no hosts", "hosts"])
def test_a_lent_agent_with_a_saved_execution_profile_activates_and_its_copy_carries_the_profile(
    world,  # noqa: F811
    shared,  # noqa: F811
    egress,
):
    from src.repositories import agent_execution_profiles_repo

    _lender_agent(slug="analyst", agent_id="wfa-analyst")
    agent_execution_profiles_repo().upsert(
        "wfa-analyst",
        sandbox_template=None,
        egress_allow=egress,
        max_turns=10,
        tool_timeout_s=None,
        run_budget_usd=None,
        updated_by=LENDER,
    )
    aid = _save_raw(world, _lent_definition(approver=False, step_agent=True))
    _grant(aid)
    _lend(aid, connection="agent:analyst", operations=["run:assess"])
    clone_id = _activate(aid)["execution_snapshot"]["agents"]["assess"]["agent_id"]
    copied = agent_execution_profiles_repo().get(clone_id)
    assert copied["max_turns"] == 10 and copied["egress_allow"] == egress
