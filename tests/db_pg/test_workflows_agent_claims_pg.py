from __future__ import annotations

import types
from decimal import Decimal

import pytest
import sqlalchemy as sa

from src.workflows import agent_claims
from src.workflows.agent_claims import StepClaim
from src.workflows.engine.deterministic import Scripted
from src.workflows.engine.executors import StepWaiting
from tests.db_pg import test_workflows_engine_pg as base
from tests.db_pg.test_workflows_engine_pg import BASIC, _root, _save, _scripted, _steps, _tick

pytestmark = pytest.mark.pg_only

_artifacts_env = base._artifacts_env
_claim_authority_is_not_under_test = base._claim_authority_is_not_under_test
svc = base.svc


class Probe(Scripted):
    claim: StepClaim | None = None

    def run(self, ctx):
        self.claim = StepClaim(
            agent_id="ag1",
            run_id=ctx.run_id,
            root_run_id=ctx.root_run_id,
            step_run_id=ctx.step_run_id,
            step_name=ctx.step_name,
            attempt=ctx.attempt,
            mode=ctx.mode,
            owner_user_id=ctx.owner_user_id,
            authority_epoch=ctx.authority_epoch,
            tools=(),
            tool_ids=(),
            profile=None,
            bound_usd="1",
        )
        return StepWaiting("agent_run")


def _tick_until_claimed(root, probe):
    clock = base.Clock()
    for _ in range(8):
        result = _tick(root, probe, clock=clock)
        assert not result.done
        if probe.claim is not None:
            return
        clock.advance_to(result.wake)
    raise AssertionError("the agent step never started")


def _started(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    probe = Probe(outputs={"read": {"comments": [{"id": "c1", "text": "hello"}]}})
    _tick_until_claimed(root, probe)
    return activation, root, probe.claim


def test_a_claim_is_live_only_while_its_step_attempt_is_open(svc):
    _, _root_id, claim = _started(svc)
    assert agent_claims.live_refusal(claim) is None
    stale = StepClaim(**{**claim.__dict__, "attempt": claim.attempt + 1})
    assert agent_claims.live_refusal(stale) == agent_claims.CLAIM_ENDED
    gone = StepClaim(**{**claim.__dict__, "step_run_id": "missing"})
    assert agent_claims.live_refusal(gone) == agent_claims.CLAIM_ENDED


def test_cancelling_the_run_revokes_the_claim_at_once(svc):
    from src.repositories import workflow_runs_repo

    _, root, claim = _started(svc)
    workflow_runs_repo().request_cancel(root)
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_CANCELLED


def test_moving_the_authority_or_pausing_revokes_the_claim_mid_run(svc, pg_engine):
    activation, _root_id, claim = _started(svc)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflows SET authority_epoch = authority_epoch + 1 WHERE artifact_id = :a"),
            {"a": activation["artifact_id"]},
        )
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_EPOCH
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflows SET authority_epoch = authority_epoch - 1, paused_at = CURRENT_TIMESTAMP, paused_reason = 'owner_request' "
                "WHERE artifact_id = :a"
            ),
            {"a": activation["artifact_id"]},
        )
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_PAUSED


def test_a_finished_step_no_longer_holds_a_claim(svc):
    _, root, claim = _started(svc)
    assert _tick(root, _scripted()).done
    assert _steps(root)["assess"]["state"] == "succeeded"
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_ENDED


def test_the_reservation_of_an_attempt_is_found_again_after_a_crash(svc):
    from src.repositories import workflow_budget_repo, workflow_engine_repo

    _, root, _claim = _started(svc)
    reserved = workflow_budget_repo().reserve(
        root_run_id=root, run_id=root, invocation_id="assess#1", kind="step", bound_usd=Decimal(2)
    )
    found = workflow_engine_repo().find_reservation(root, "step", "assess#1")
    assert found and found["id"] == reserved and found["state"] == "reserved"
    assert workflow_engine_repo().find_reservation(root, "step", "assess#2") is None


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)


def test_retiring_the_activation_revokes_the_claim(svc):
    from src.repositories import workflow_activations_repo

    activation, _root_id, claim = _started(svc)
    assert workflow_activations_repo().retire(activation["id"])
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_ACTIVATION


def test_a_nested_child_loses_its_claim_when_the_parent_is_paused_or_moved(svc, pg_engine):
    from src.repositories import workflows_repo

    child_text = """
workflow: child-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
"""
    child, _ = _save(svc, child_text)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-demo
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}", output_schema: {{inner: {{n: int}}}}}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    probe = Probe()
    _tick_until_claimed(root, probe)
    claim = probe.claim
    assert claim is not None and claim.run_id != claim.root_run_id
    assert agent_claims.live_refusal(claim) is None
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflows SET authority_epoch = authority_epoch + 1 WHERE artifact_id = :a"),
            {"a": activation["artifact_id"]},
        )
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_EPOCH
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflows SET authority_epoch = authority_epoch - 1, paused_at = CURRENT_TIMESTAMP, "
                "paused_reason = 'owner_request' WHERE artifact_id = :a"
            ),
            {"a": activation["artifact_id"]},
        )
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_PAUSED


AGENT_ONLY = """
workflow: agent-only-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
  project: {linear_project: "Desk"}
do:
  - assess:
      agent: $bindings.reviewer
      task: "judge"
      tools: [linear.read_issues]
      input: {project: $bindings.project}
      output_schema: {problem: bool}
"""


def test_an_agent_step_run_through_the_job_entry_point_sees_engine_shaped_bindings(svc, monkeypatch):
    from app.worker.kinds import _run_workflow_run
    from app.worker.registry import ClaimContext
    from src.workflows import agent_steps
    from src.workflows.engine.executors import AuthorityVerdict, StepBlocked, registry, use_registry

    seen: dict = {}

    def capture(self, ctx):
        seen["bindings"] = dict(ctx.bindings)
        seen["input"] = dict(ctx.resolved.get("input") or {})
        seen["limits"] = ctx.resolved.get("limits")
        seen["subject"] = ctx.credential_subject_user_id
        return StepBlocked("captured")

    monkeypatch.setattr(agent_steps, "_switch_on", lambda: True)
    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: True)
    monkeypatch.setattr(agent_steps.AgentStepExecutor, "run", capture)
    monkeypatch.setattr(
        agent_steps.AgentStepExecutor,
        "authorize",
        lambda self, ctx: AuthorityVerdict(True, "", ctx.owner_user_id, None, {"max_turns": 3}),
    )
    _, activation = _save(svc, AGENT_ONLY)
    root = _root(activation)
    fence = base._fence()
    with use_registry(type(registry())()):
        _run_workflow_run({"root_run_id": root}, ClaimContext(job_id=fence.job_id, lease_token=fence.lease_token))
    assert seen["bindings"]["project"] == {"kind": "linear_project", "value": "Desk"}
    assert seen["bindings"]["reviewer"]["kind"] == "agent"
    assert seen["input"] == {"project": "Desk"}
    assert seen["limits"] == {"max_turns": 3} and seen["subject"] == base.OWNER

    monkeypatch.setattr(agent_steps, "pinned_connections", lambda activation_id: {"linear": "s_linear"})
    monkeypatch.setattr(
        "src.repositories.mcp_sources_repo", lambda: types.SimpleNamespace(get=lambda i: {"id": i, "enabled": True})
    )
    monkeypatch.setattr("app.api.mcp_policy.uses_personal_login", lambda source: True)
    monkeypatch.setattr(
        "src.repositories.tool_registry_repo",
        lambda: types.SimpleNamespace(
            list_by_mode=lambda mode, enabled_only=True: [
                {
                    "tool_id": "t1",
                    "source_id": "s_linear",
                    "original_name": "list_issues",
                    "mutating": False,
                    "read_only_hint": True,
                }
            ]
        ),
    )
    _ids, constraints, _, problem = agent_steps.resolve_tools(
        ["linear.read_issues"], {"linear": "s_linear"}, seen["input"]
    )
    assert problem is None and constraints == {"t1": {"project": {"fixed": "Desk"}}}


def test_a_cancelled_intermediate_ancestor_revokes_the_claim(svc, pg_engine):
    from src.repositories import workflows_repo

    child_text = """
workflow: child-cancel
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
"""
    child, _ = _save(svc, child_text)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-cancel
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}", output_schema: {{inner: {{n: int}}}}}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    probe = Probe()
    _tick_until_claimed(root, probe)
    claim = probe.claim
    assert claim is not None and claim.run_id != claim.root_run_id
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE id = :r"),
            {"r": root},
        )
    assert agent_claims.live_refusal(claim) == agent_claims.CLAIM_CANCELLED


def test_the_sweep_settles_an_unknown_agent_cost_after_the_cancelled_run_is_finished(svc, monkeypatch):
    from src.repositories import workflow_budget_repo, workflow_engine_repo, workflow_runs_repo
    from src.workflows import agent_steps
    from src.workflows.engine import jobs

    _, activation = _save(svc, AGENT_ONLY)
    root = _root(activation)
    marker = "wfinv1"
    reservation = workflow_budget_repo().reserve(
        root_run_id=root, run_id=root, invocation_id=marker, kind="step", bound_usd=Decimal("0.01")
    )
    assert workflow_budget_repo().mark_unknown(reservation)
    workflow_runs_repo().request_cancel(root)
    run_id = agent_steps.agent_run_id_for(agent_steps.marker_key(root, marker))
    monkeypatch.setattr(
        "src.repositories.agent_runs_repo",
        lambda: types.SimpleNamespace(get=lambda rid: {"status": "running", "session_id": "sess1"}),
    )
    monkeypatch.setattr(
        "src.repositories.llm_calls_repo", lambda: types.SimpleNamespace(session_cost_usd=lambda sid: 1.0)
    )
    monkeypatch.setattr("app.api.broker_agent_policy.shared_session_spend_usd", lambda sid: 0.0)
    jobs.run_sweep_job({})
    assert workflow_engine_repo().reservation_state(reservation) == "unknown"
    assert _tick_cancel(root) == "cancelled"
    jobs.run_sweep_job({})
    assert workflow_engine_repo().reservation_state(reservation) == "unknown"
    monkeypatch.setattr(
        "src.repositories.agent_runs_repo",
        lambda: types.SimpleNamespace(
            get=lambda rid: {"status": "cancelled", "session_id": "sess1"} if rid == run_id else None
        ),
    )
    summary = jobs.run_sweep_job({})
    assert summary["reconciled"] == 1
    assert workflow_engine_repo().reservation_state(reservation) == "settled"
    assert workflow_budget_repo().committed(root) == Decimal(1)


def _tick_cancel(root):
    from src.workflows.engine.deterministic import Scripted

    return _tick(root, Scripted()).state


def _unknown_reservation(root, marker):
    from src.repositories import workflow_budget_repo

    reservation = workflow_budget_repo().reserve(
        root_run_id=root, run_id=root, invocation_id=marker, kind="step", bound_usd=Decimal("0.5")
    )
    assert workflow_budget_repo().mark_unknown(reservation)
    return reservation


def _end_root(pg_engine, root):
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_runs SET state = 'cancelled' WHERE id = :r"), {"r": root})


def test_unfinished_agents_cannot_starve_a_finished_one_in_the_sweep(svc, pg_engine, monkeypatch):
    from src.repositories import workflow_engine_repo
    from src.workflows import agent_steps

    _, activation = _save(svc, AGENT_ONLY)
    root = _root(activation)
    reservations = {m: _unknown_reservation(root, m) for m in ("m1", "m2", "m3")}
    _end_root(pg_engine, root)
    finished = agent_steps.agent_run_id_for(agent_steps.marker_key(root, "m3"))
    bases = {agent_steps.agent_run_id_for(agent_steps.marker_key(root, m)) for m in ("m1", "m2", "m3")}
    monkeypatch.setattr(
        "src.repositories.agent_runs_repo",
        lambda: types.SimpleNamespace(
            get=lambda rid: (
                None
                if rid not in bases
                else {"status": "cancelled", "session_id": None}
                if rid == finished
                else {"status": "running", "session_id": None}
            )
        ),
    )
    settled = []
    first = agent_steps.reconcile_due_reservations(lambda r, a: settled.append((r, a)), limit=2)
    assert first == 0 and settled == []
    second = agent_steps.reconcile_due_reservations(lambda r, a: settled.append((r, a)), limit=2)
    assert second == 1 and settled == [(reservations["m3"], Decimal(0))]
    assert workflow_engine_repo().reservation_state(reservations["m1"]) == "unknown"


def test_a_reservation_whose_agent_run_never_existed_is_settled_at_zero_after_the_grace(svc, pg_engine, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import workflow_budget_repo, workflow_engine_repo
    from src.workflows import agent_steps

    _, activation = _save(svc, AGENT_ONLY)
    root = _root(activation)
    reservation = _unknown_reservation(root, "lost")
    _end_root(pg_engine, root)
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: types.SimpleNamespace(get=lambda rid: None))
    budgets = workflow_budget_repo()
    assert agent_steps.reconcile_due_reservations(budgets.settle) == 0
    assert workflow_engine_repo().reservation_state(reservation) == "unknown"
    later = datetime.now(UTC) + agent_steps.MISSING_RUN_GRACE + timedelta(minutes=1)
    assert agent_steps.reconcile_due_reservations(budgets.settle, now=later) == 1
    assert workflow_engine_repo().reservation_state(reservation) == "settled"
    assert budgets.committed(root) == Decimal(0)
