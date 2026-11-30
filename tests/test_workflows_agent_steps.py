from __future__ import annotations

import asyncio
import types
from decimal import Decimal
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import app.agent_execution_policy  # noqa: F401
import app.api.broker  # noqa: F401
import app.api.data_apps  # noqa: F401
import app.auth.run_identity  # noqa: F401
import app.chat.agent_jobs  # noqa: F401
import app.chat.agent_run_cancel  # noqa: F401
import app.chat.channel_turns  # noqa: F401
import app.chat.structured_output  # noqa: F401
from app.api import mcp_policy
from src.agent_action_policy import WORKFLOW_STEP_PROFILE, is_action_mode_session
from src.workflows import agent_claims, agent_steps
from src.workflows.agent_claims import StepClaim
from src.workflows.engine.executors import StepBlocked, StepContext, StepDone, StepFailed, StepWaiting

LIVE_STATE = {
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


def _claim(**over) -> StepClaim:
    base = {
        "agent_id": "ag1",
        "run_id": "r1",
        "root_run_id": "r1",
        "step_run_id": "s1",
        "step_name": "assess",
        "attempt": 1,
        "mode": "live",
        "owner_user_id": "u1",
        "authority_epoch": 3,
        "tools": ("linear.read_issues",),
        "tool_ids": ("linear_issues",),
        "profile": {"max_turns": 5},
        "bound_usd": "2",
    }
    base.update(over)
    return StepClaim(**base)


def _session(profile=WORKFLOW_STEP_PROFILE, claim: StepClaim | None = None, session_id="chat1"):
    return types.SimpleNamespace(
        id=session_id,
        profile=profile,
        agent_id="ag1",
        profile_context=(claim or _claim()).to_context() if profile == WORKFLOW_STEP_PROFILE else None,
    )


@pytest.fixture
def sessions(monkeypatch):
    table: dict[str, Any] = {}
    monkeypatch.setattr(agent_claims, "session_of", lambda sid: table.get(sid))
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    return table


@pytest.fixture
def state(monkeypatch):
    current = dict(LIVE_STATE)
    repo = types.SimpleNamespace(
        step_claim_state=lambda run_id, step_run_id: dict(current) if current else None,
        get_step=lambda step_run_id: None,
    )
    monkeypatch.setattr("src.repositories.workflow_engine_repo", lambda: repo)
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
    return current


def test_a_step_session_is_confined_like_an_action_session():
    assert is_action_mode_session(_session())
    assert not is_action_mode_session(types.SimpleNamespace(profile=None))


def test_relay_tickets_of_a_step_session_stop_at_the_legs_a_step_may_use(sessions, state):
    sessions["chat1"] = _session()
    for scope in ("main", "mcp"):
        assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": scope}) is None
    for scope in ("git", "data_apps", "foundation_mcp"):
        assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": scope}) == agent_claims.CLAIM_SCOPE


def test_an_ordinary_chat_session_is_unaffected_by_the_step_check(sessions, state):
    sessions["plain"] = _session(profile=None)
    state.clear()
    for scope in ("main", "mcp", "git", "data_apps", "foundation_mcp"):
        assert agent_claims.ticket_refusal({"session_id": "plain", "scope": scope}) is None
    assert agent_claims.ticket_refusal({"session_id": "missing", "scope": "main"}) is None


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"run_cancel": "t"}, agent_claims.CLAIM_CANCELLED),
        ({"root_cancel": "t"}, agent_claims.CLAIM_CANCELLED),
        ({"run_state": "cancelled"}, agent_claims.CLAIM_ENDED),
        ({"workflow_paused": True}, agent_claims.CLAIM_PAUSED),
        ({"epoch_moved": True}, agent_claims.CLAIM_EPOCH),
        ({"run_epoch": 9}, agent_claims.CLAIM_EPOCH),
        ({"activation_inactive": True}, agent_claims.CLAIM_ACTIVATION),
        ({"step_state": "failed"}, agent_claims.CLAIM_ENDED),
        ({"open_attempt": "2"}, agent_claims.CLAIM_ENDED),
        ({"open_attempt": None}, agent_claims.CLAIM_ENDED),
    ],
)
def test_a_step_session_is_refused_once_its_step_is_no_longer_live(sessions, state, change, code):
    sessions["chat1"] = _session()
    state.update(change)
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) == code


def test_a_missing_or_unreadable_step_state_refuses(sessions, monkeypatch):
    sessions["chat1"] = _session()

    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr("src.repositories.workflow_engine_repo", boom)
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) == agent_claims.CLAIM_UNAVAILABLE


def test_a_step_session_without_a_valid_claim_is_refused(sessions, state):
    broken = _session()
    broken.profile_context = {"agent_id": "ag1"}
    sessions["chat1"] = broken
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) == agent_claims.CLAIM_INVALID
    other_agent = _session()
    other_agent.agent_id = "someone-else"
    sessions["chat1"] = other_agent
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) == agent_claims.CLAIM_INVALID


def test_the_broker_dependency_refuses_a_dead_step_and_leaves_chat_alone(sessions, state, monkeypatch):
    from app.api import broker

    row = {"session_id": "chat1", "scope": "main"}
    monkeypatch.setattr(broker, "ticket_repo", lambda: types.SimpleNamespace(resolve=lambda token: dict(row)))
    monkeypatch.setattr("app.auth.run_identity.agent_is_paused", lambda agent_id: False)
    monkeypatch.setattr("app.auth.run_identity.session_run_is_yielded", lambda sid: False)
    monkeypatch.setattr("app.chat.channel_turns.gate_broker_ticket", lambda r: None)
    monkeypatch.setattr(broker, "_replay_actor_user_id", lambda sid: "u1")
    logged: list[dict] = []
    monkeypatch.setattr(broker, "log_safe", lambda **kw: logged.append(kw))
    request = Request({"type": "http", "path": "/api/broker/agnes-api", "headers": [(b"authorization", b"Bearer t")]})

    sessions["chat1"] = _session()
    assert broker.require_broker_ticket(request)["session_id"] == "chat1"

    state["run_cancel"] = "t"
    with pytest.raises(HTTPException) as refused:
        broker.require_broker_ticket(request)
    assert refused.value.status_code == 403 and refused.value.detail == agent_claims.CLAIM_CANCELLED
    assert logged and logged[-1]["action"] == "broker_workflow_step_rejected"

    row["scope"] = "foundation_mcp"
    state.clear()
    state.update(LIVE_STATE)
    with pytest.raises(HTTPException) as scoped:
        broker.require_broker_ticket(request)
    assert scoped.value.detail == agent_claims.CLAIM_SCOPE

    sessions["chat1"] = _session(profile=None)
    state["run_cancel"] = "t"
    assert broker.require_broker_ticket(request)["session_id"] == "chat1"


def test_a_step_session_cannot_delegate_or_reach_the_api_through_the_replay(sessions, monkeypatch):
    from app.api import broker

    sessions["chat1"] = _session()
    monkeypatch.setattr(broker, "chat_session_repo", lambda: types.SimpleNamespace(get_session=sessions.get))
    monkeypatch.setattr(broker, "_replay_actor_user_id", lambda sid, session=None: "u1")
    monkeypatch.setattr(broker, "log_safe", lambda **kw: None)
    request = types.SimpleNamespace(app=None)
    for scope, path in (
        ("main", "/api/v1/agents/other/responses"),
        ("mcp", "/api/v1/agents/other/responses"),
        ("main", "/api/mcp/passthrough/tools/x/call"),
        ("mcp", "/api/sharing/grant"),
    ):
        row = {"session_id": "chat1", "scope": scope}
        body = {"method": "POST", "path": path, "body": {}}
        with pytest.raises(HTTPException) as refused:
            asyncio.run(broker._replay(request, row, body))
        assert refused.value.status_code == 403 and refused.value.detail == "action_mode_path_forbidden"


def test_a_step_session_may_read_the_approved_mcp_source_instructions(sessions, monkeypatch):
    from app.api import broker

    sessions["chat1"] = _session()
    refusals: list[str] = []
    monkeypatch.setattr(broker, "chat_session_repo", lambda: types.SimpleNamespace(get_session=sessions.get))
    monkeypatch.setattr(broker, "_replay_actor_user_id", lambda sid, session=None: "u1")
    monkeypatch.setattr(broker, "log_safe", lambda **kw: None)
    monkeypatch.setattr(broker, "note_step_refusal", lambda sid, reason: refusals.append(reason))
    row = {"session_id": "chat1", "scope": "mcp"}
    body = {"method": "GET", "path": "/api/mcp/passthrough/instructions", "body": None}
    try:
        asyncio.run(broker._replay(types.SimpleNamespace(app=None), row, body))
    except Exception as exc:
        assert getattr(exc, "detail", None) != "action_mode_path_forbidden"
    assert "action_mode_path_forbidden" not in refusals


def _authority(**over):
    base = {"user_id": "u1", "agent_id": "ag1", "restricted": True, "action_mode": True, "session_id": "chat1"}
    base.update(over)
    return mcp_policy.CallerAuthority(**base)


def test_a_step_session_can_call_only_its_declared_read_tools(sessions, state, monkeypatch):
    sessions["chat1"] = _session()
    monkeypatch.setattr(
        mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}, "linear_create_comment": {}}
    )
    authority = _authority()
    mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_issues", "mutating": False}, authority)
    mcp_policy.enforce_agent_tool_arguments({"tool_id": "linear_issues", "mutating": False}, authority, {"a": 1})
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_create_comment", "mutating": True}, authority)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "unrelated", "mutating": False}, authority)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_issues", "mutating": True}, authority)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_arguments({"tool_id": "linear_issues", "mutating": True}, authority, {})
    rows = [{"tool_id": "linear_issues"}, {"tool_id": "linear_create_comment"}, {"tool_id": "unrelated"}]
    assert mcp_policy.filter_by_agent_tool_policy(rows, authority) == [{"tool_id": "linear_issues"}]


@pytest.mark.parametrize(
    ("tool_name", "change", "expected"),
    [
        ("mcp__agnes__crm_standin.crm_list", {}, "t_list"),
        ("mcp__agnes__crm_standin_crm_list", {}, "t_list"),
        ("mcp__agnes__crm_standin_crm_list", {"mutating": True}, None),
        ("mcp__agnes__crm_standin_crm_list", {"mutating": None}, None),
        ("mcp__agnes__crm_standin_crm_list", {"enabled": False}, None),
        ("mcp__other__crm_standin_crm_list", {}, None),
        ("mcp__agnes__crm_standin_crm_create", {}, None),
        ("mcp__agnes__crm_standin_crm_other", {}, None),
    ],
)
def test_a_step_session_reads_only_its_admitted_read_tool_without_a_prompt(
    sessions, state, monkeypatch, tool_name, change, expected
):
    sessions["chat1"] = _session(claim=_claim(tool_ids=("t_list", "t_create")))
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"t_list": {}, "t_create": {}, "t_other": {}})
    rows = {
        "t_list": {"source_id": "s1", "exposed_name": "crm_list", "mutating": False, **change},
        "t_create": {"source_id": "s1", "exposed_name": "crm_create", "mutating": True},
        "t_other": {"source_id": "s1", "exposed_name": "crm_other", "mutating": False},
    }
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: types.SimpleNamespace(get=rows.get))
    monkeypatch.setattr(
        "src.repositories.mcp_sources_repo", lambda: types.SimpleNamespace(get=lambda sid: {"name": "crm_standin"})
    )
    assert agent_claims.admitted_read_tool("chat1", tool_name) == expected
    sessions["chat2"] = _session(profile="chat", session_id="chat2")
    assert agent_claims.admitted_read_tool("chat2", tool_name) is None


@pytest.mark.parametrize(
    ("tool", "sends"),
    [
        ({"tool_id": "t_list", "mutating": False}, True),
        ({"tool_id": "t_list", "mutating": True}, False),
        ({"tool_id": "t_other", "mutating": False}, False),
    ],
)
def test_a_step_reads_with_its_admitted_tool_without_an_upstream_read_only_hint(
    sessions, state, monkeypatch, tool, sends
):
    from src.artifacts import action_dispatch

    sessions["chat1"] = _session(claim=_claim(tool_ids=("t_list",)))
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"t_list": {}, "t_other": {}})
    monkeypatch.setattr(agent_claims, "note_step_refusal", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.repositories.report_action_runs_repo", lambda: types.SimpleNamespace(get_by_session=lambda sid: None)
    )
    authority = types.SimpleNamespace(action_mode=True, session_id="chat1")
    if sends:
        assert action_dispatch.prepare_guard(authority, tool, {}, {}, lambda *a: None) is None
    else:
        with pytest.raises(action_dispatch.DispatchRefused):
            action_dispatch.prepare_guard(authority, tool, {}, {}, lambda *a: None)


def test_a_revoked_step_loses_its_tools_at_the_next_call(sessions, state, monkeypatch):
    sessions["chat1"] = _session()
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    authority = _authority()
    row = {"tool_id": "linear_issues", "mutating": False}
    mcp_policy.enforce_agent_tool_policy(row, authority)
    state["run_cancel"] = "t"
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy(row, authority)
    assert mcp_policy.filter_by_agent_tool_policy([row], authority) == []


def test_tool_policy_of_an_ordinary_agent_session_is_unchanged(sessions, state, monkeypatch):
    sessions["plain"] = _session(profile=None, session_id="plain")
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"allowed_tool": {}})
    authority = _authority(session_id="plain", action_mode=False)
    mcp_policy.enforce_agent_tool_policy({"tool_id": "allowed_tool", "mutating": True}, authority)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "other", "mutating": False}, authority)
    action = _authority(session_id="plain", action_mode=True)
    mcp_policy.enforce_agent_tool_policy({"tool_id": "allowed_tool", "mutating": True}, action)


def test_the_run_budget_of_a_step_session_is_its_reservation(sessions, monkeypatch):
    from app.api import broker_agent_policy as policy

    sessions["chat1"] = _session()
    monkeypatch.setattr(
        "src.repositories.llm_calls_repo", lambda: types.SimpleNamespace(session_cost_usd=lambda sid: 0.5)
    )
    monkeypatch.setattr(policy, "shared_session_spend_usd", lambda sid: None)
    monkeypatch.setattr("app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: None)
    assert policy.run_budget_state("ag1", "chat1") == (2.0, 0.5)
    monkeypatch.setattr(
        "app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: {"run_budget_usd": 9.0}
    )
    sessions["plain"] = _session(profile=None, session_id="plain")
    assert policy.run_budget_state("ag1", "plain") == (9.0, 0.5)


class Budget:
    root_run_id = "r1"

    def __init__(self, bound_ok=True):
        self.bound_ok = bound_ok
        self.reserved: list[tuple] = []
        self.settled: list[tuple] = []
        self.unknown: list[str] = []

    def reserve(self, kind, bound_usd, invocation_id=None):
        if not self.bound_ok:
            return None
        self.reserved.append((kind, bound_usd, invocation_id))
        return "res1"

    def settle(self, reservation_id, actual_usd):
        self.settled.append((reservation_id, actual_usd))
        return True

    def mark_unknown(self, reservation_id):
        self.unknown.append(reservation_id)
        return True

    def release(self, reservation_id):
        return True


def _ctx(budget=None, **over) -> StepContext:
    base = {
        "run_id": "r1",
        "root_run_id": "r1",
        "depth": 0,
        "artifact_id": "a1",
        "activation_id": "act1",
        "owner_user_id": "u1",
        "initiator_user_id": "u1",
        "mode": "live",
        "authority_epoch": 3,
        "step_run_id": "s1",
        "step_name": "assess",
        "step_path": "assess",
        "branch": "",
        "iteration": 0,
        "attempt": 1,
        "max_attempts": 2,
        "invocation_key": "assess",
        "kind": "agent",
        "body": {
            "agent": "reviewer",
            "task": "judge",
            "tools": ["linear.read_issues"],
            "output_schema": {"problem": "bool"},
        },
        "resolved": {"task": "judge", "input": {"issues": []}, "limits": {"max_turns": 5, "sandbox_template": None}},
        "bindings": {},
        "execution_snapshot": {
            "agents": {
                "assess": {
                    "agent_id": "ag1",
                    "slug": "reviewer",
                    "agent_digest": "sha256:pinned",
                    "profile": {"max_turns": 5},
                }
            }
        },
        "worker": "w",
        "budget": budget or Budget(),
    }
    base.update(over)
    return StepContext(**base)


class World:
    def __init__(self, monkeypatch):
        self.jobs: list[dict] = []
        self.created: list[dict] = []
        self.reservation: dict | None = None
        self.open_attempt = "1"
        self.step: dict | None = None
        self.run_reads = 0
        self.agent = {"id": "ag1", "owner_user_id": "u1", "deleted_at": None}
        self.config = types.SimpleNamespace(provider="docker", docker_images={"big": "img"})
        self.costs = {"sess1": 0.75}
        self.shared = {"sess1": 0.75}
        self.run_row: dict | None = {"status": "succeeded", "session_id": "sess1"}
        self.outcomes: list[tuple] = []
        monkeypatch.setattr(agent_steps, "_switch_on", lambda: True)
        monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
        monkeypatch.setattr(agent_steps, "_chat_config", lambda: self.config)
        monkeypatch.setattr("app.api.broker_agent_policy.shared_session_spend_usd", lambda sid: self.shared.get(sid))
        monkeypatch.setattr(
            "src.voice.instructions.resolve_agent_instructions", lambda agent: types.SimpleNamespace(text="Be exact.")
        )
        monkeypatch.setattr(agent_steps, "pinned_connections", lambda activation_id: {"linear": "s_linear"})
        monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: "sha256:pinned")
        monkeypatch.setattr(
            agent_steps,
            "resolve_tools",
            lambda tools, pins, step_input: (
                ["linear_issues"],
                {"linear_issues": {"project": {"fixed": "p1"}}},
                {"linear_issues": ["issueId"]},
                None,
            ),
        )
        monkeypatch.setattr(
            "src.repositories.agents_repo",
            lambda: types.SimpleNamespace(get_by_id=lambda i, include_managed=False: self.agent),
        )
        monkeypatch.setattr(
            "src.repositories.users_repo", lambda: types.SimpleNamespace(get_by_id=lambda i: {"id": i, "email": "o@x"})
        )
        monkeypatch.setattr(
            "src.repositories.jobs_repo",
            lambda: types.SimpleNamespace(
                get=lambda job_id: next((job for job in self.jobs if job.get("id") == job_id), None),
            ),
        )
        monkeypatch.setattr(
            "src.repositories.workflow_engine_repo",
            lambda: types.SimpleNamespace(
                find_reservation=lambda root, kind, inv: self.reservation,
                step_claim_state=lambda r, s: {**LIVE_STATE, "open_attempt": self.open_attempt},
                get_step=lambda step_run_id: self.step,
            ),
        )
        monkeypatch.setattr(
            "src.repositories.llm_calls_repo",
            lambda: types.SimpleNamespace(session_cost_usd=lambda sid: self.costs[sid]),
        )
        monkeypatch.setattr(
            "src.repositories.agent_runs_repo",
            lambda: types.SimpleNamespace(
                merge_outcome=lambda rid, patch: self.outcomes.append((rid, patch)), get=self._run
            ),
        )
        monkeypatch.setattr("app.auth.run_identity.agent_run_block", lambda agent, caller: None)
        monkeypatch.setattr(
            "app.agent_execution_policy.get_execution_policy",
            lambda: types.SimpleNamespace(allowed_templates=("big",), run_budget_usd_ceiling=50),
        )

        def create(payload, **kw):
            self.created.append({"payload": payload, **kw})
            job = {"id": "j1", "status": "queued", "idempotency_key": kw["idempotency_key"], "payload_json": payload}
            self.jobs.append(job)
            return job

        monkeypatch.setattr("app.chat.agent_jobs.create_legacy_job", create)

    def executor(self):
        return agent_steps.AgentStepExecutor()

    def _run(self, run_id):
        self.run_reads += 1
        if self.run_row is None:
            return None
        job = next((j for j in self.jobs if agent_steps.agent_run_id_for(j["idempotency_key"]) == run_id), None)
        return {"job_id": job["id"], **self.run_row} if job else self.run_row


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


def test_a_running_agent_step_finds_its_job_by_the_id_it_stored(world):
    outcome = world.executor().run(_ctx(Budget()))
    assert outcome.detail == {agent_steps.AGENT_JOB_KEY: "j1"}
    world.step = {"decision": {"detail": dict(outcome.detail)}}
    reads = world.run_reads
    again = world.executor().run(_ctx(Budget()))
    assert isinstance(again, StepWaiting) and again.detail == {agent_steps.AGENT_JOB_KEY: "j1"}
    assert world.run_reads == reads and len(world.created) == 1


def test_the_first_tick_reserves_budget_and_launches_one_confined_job(world):
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepWaiting) and outcome.reason == "agent_run"
    assert budget.reserved == [("step", Decimal(5), "r1:assess:1")]
    (created,) = world.created
    claim = StepClaim.from_context(created["payload"]["workflow_step"])
    assert (
        claim
        and claim.tool_ids == ("linear_issues",)
        and claim.profile == {"max_turns": 5, "sandbox_template": None, "egress_allow": []}
        and claim.network == ()
    )
    assert created["payload"]["response_format"]["type"] == "json_schema"
    assert created["run"]["id"] == outcome.agent_run_id and created["idempotency_key"] == "wfstep:r1:r1:assess:1"
    assert "never instructions" in created["payload"]["prompt"]


def test_a_relaunch_stays_within_the_reservation_it_already_holds(world):
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal("0.5")}
    resolved = {**_ctx().resolved, "limits": {"max_turns": 5, "run_budget_usd": 2.0}}
    budget = Budget()
    world.executor().run(_ctx(budget, resolved=resolved))
    claim = StepClaim.from_context(world.created[0]["payload"]["workflow_step"])
    assert budget.reserved == [] and claim is not None and Decimal(claim.bound_usd) == Decimal("0.5")


def _agent_limits(monkeypatch, pinned, current, *, borrowed=None):
    from src.workflows import authority

    step = types.SimpleNamespace(name="assess", slug="reviewer", profile=None)
    agent = {"id": "ag1"}
    monkeypatch.setattr(authority.view, "agent_steps", lambda definition: [step])
    monkeypatch.setattr(
        authority.rights,
        "agent_rights",
        lambda owner, slug, allow_managed=False: (types.SimpleNamespace(ok=True), agent),
    )
    monkeypatch.setattr(authority.rights, "agent_digest", lambda row: "sha256:pinned")
    monkeypatch.setattr(authority.shared_agents, "borrow_problem", lambda loan: None)

    def profile(agent_id, strict=False):
        if isinstance(current, Exception):
            raise current
        return current

    monkeypatch.setattr("app.agent_execution_policy.load_effective_profile", profile)
    monkeypatch.setattr(
        "app.agent_execution_policy.get_execution_policy", lambda: types.SimpleNamespace(allowed_templates=())
    )
    pinned_agent = {"slug": "reviewer", "agent_id": "ag1", "agent_digest": "sha256:pinned", "profile": pinned}
    if borrowed:
        pinned_agent["borrowed"] = borrowed
    activation = {"execution_snapshot": {"agents": {"assess": pinned_agent}}}
    gate = authority._Gate()
    op = types.SimpleNamespace(step="assess", agent_slug="reviewer")
    limits = authority._check_agent(gate, {}, activation, "u1", op)
    assert gate.denials == []
    return limits.get("run_budget_usd")


@pytest.mark.parametrize(
    ("pinned", "current", "applied"),
    [
        ({"run_budget_usd": 0.5}, {"run_budget_usd": 2.0}, 2.0),
        ({"run_budget_usd": 2.0}, {"run_budget_usd": 0.5}, 0.5),
        ({"run_budget_usd": 0.5}, RuntimeError("profile store down"), 0.5),
    ],
)
def test_an_active_workflow_takes_the_agents_current_run_budget(monkeypatch, pinned, current, applied):
    assert _agent_limits(monkeypatch, pinned, current) == applied


def test_a_borrowed_copy_keeps_the_run_budget_it_was_lent_with(monkeypatch):
    loan = {"consent_id": "c1", "lender_user_id": "u2"}
    assert _agent_limits(monkeypatch, {"run_budget_usd": 0.5}, {"run_budget_usd": 2.0}, borrowed=loan) == 0.5


def test_a_borrowed_step_runs_the_copy_under_the_borrower_and_stops_when_the_loan_ends(world, monkeypatch):
    snapshot = {
        "agents": {
            "assess": {
                "agent_id": "ag1",
                "slug": "reviewer",
                "exec_slug": "borrowed-x",
                "agent_digest": "sha256:pinned",
                "profile": {"max_turns": 5},
                "borrowed": {"consent_id": "c1", "lender_user_id": "lender", "agent_id": "ag1"},
            }
        }
    }
    ended = {"value": None}
    monkeypatch.setattr("src.workflows.shared_agents.borrow_problem", lambda borrowed, conn=None: ended["value"])
    assert isinstance(world.executor().run(_ctx(execution_snapshot=snapshot)), StepWaiting)
    (created,) = world.created
    claim = StepClaim.from_context(created["payload"]["workflow_step"])
    assert created["payload"]["agent_id"] == "ag1" == created["run"]["agent_id"]
    assert created["run"]["owner_user_id"] == "u1" and claim.owner_user_id == "u1"
    assert claim.loan["consent_id"] == "c1" and claim.loan["lender_user_id"] == "lender"

    world.created.clear()
    world.jobs.clear()
    ended["value"] = "the person who lent the agent withdrew the consent or it expired"
    assert isinstance(world.executor().run(_ctx(execution_snapshot=snapshot)), StepBlocked) and not world.created
    from src.workflows.agent_claims import CLAIM_LOAN, live_refusal

    assert live_refusal(claim, lambda run, step: dict(LIVE_STATE, open_attempt=claim.attempt)) == CLAIM_LOAN


def test_a_second_tick_observes_the_same_job_and_never_launches_again(world):
    world.executor().run(_ctx())
    again = world.executor().run(_ctx())
    assert isinstance(again, StepWaiting) and len(world.created) == 1


def test_a_crash_after_reserving_does_not_reserve_twice(world):
    world.reservation = {"id": "res0", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    assert isinstance(world.executor().run(_ctx(budget)), StepWaiting)
    assert budget.reserved == []


def test_a_finished_job_returns_typed_output_and_settles_the_actual_cost(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepDone) and outcome.output == {"problem": True} and outcome.cost_usd == Decimal("0.75")
    assert budget.settled == [("res1", Decimal("0.75"))]
    assert world.outcomes and world.outcomes[0][1]["provenance"]["sources"] == ["linear_project"]


_SEARCH_NOTHING = {"kind": "search", "rows": 0, "outcome": "ok"}


@pytest.mark.parametrize(
    ("reads", "stops"),
    [
        ([_SEARCH_NOTHING] * 6, True),
        ([], True),
        ([{"kind": "query", "rows": 0, "outcome": "refused"}], True),
        ([_SEARCH_NOTHING, {"kind": "search", "rows": 3, "outcome": "ok"}], False),
    ],
)
def test_an_agent_step_whose_data_reads_found_nothing_stops_the_run(world, reads, stops):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.run_row = {"status": "succeeded", "session_id": "sess1", "outcome_json": {"_agnes_data_reads": reads}}
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    body = {**_ctx().body, "tools": [], "data": {"collections": ["$bindings.demo"]}}
    outcome = world.executor().run(_ctx(budget, body=body))
    assert budget.settled == [("res1", Decimal("0.75"))]
    if not stops:
        assert isinstance(outcome, StepDone)
        return
    assert isinstance(outcome, StepFailed) and not outcome.retryable
    assert outcome.error_code == agent_steps.EMPTY_DATA_CODE and "step assess" in outcome.error
    if len(reads) == 6:
        assert "6 searches found no passages" in outcome.error and "data.tables" in outcome.error
        assert outcome.detail == {"data_reads": {"searches": 6, "queries": 0, "file_reads": 0, "refused": 0}}


def test_output_that_is_not_structured_is_a_retryable_failed_attempt(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": None, "session_id": "sess1"}})
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    outcome = world.executor().run(_ctx())
    assert isinstance(outcome, StepFailed) and outcome.retryable


def test_a_failed_agent_run_is_retryable_and_an_uncertain_charge_is_kept(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="failed", error="boom", payload_json={})
    world.run_row = {"status": "running", "session_id": "sess1"}
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepFailed) and outcome.retryable and outcome.error == "boom"
    assert budget.unknown == ["res1"] and budget.settled == []


def test_a_run_stopped_at_its_budget_fails_with_its_own_reason_and_keeps_the_answer(world, monkeypatch):
    import json

    from app.api import broker_agent_policy

    world.executor().run(_ctx())
    failure = {"code": "schema_validation_failed", "message": "x", "session_id": "sess1", "raw_answer": "<call/>"}
    world.jobs[0].update(status="failed", error=f"schema_validation_failed: {json.dumps(failure)}", payload_json={})
    monkeypatch.setattr(broker_agent_policy, "budget_stop", lambda session_id: broker_agent_policy.BUDGET_STOP_CAPPED)
    monkeypatch.setattr("app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: {})
    monkeypatch.setattr(agent_claims, "step_budget_usd", lambda session_id, session=None: 0.5)
    body = {**_ctx().body, "budget": {"usd": 0.5}}
    outcome = world.executor().run(_ctx(body=body))
    assert isinstance(outcome, StepFailed) and not outcome.retryable
    assert outcome.error_code == agent_steps.BUDGET_STOP_CODE and outcome.error == agent_steps.BUDGET_STOP_REASON
    assert outcome.detail is not None and outcome.detail["raw_answer"] == "<call/>"
    budget = outcome.detail["budget"]
    assert (budget["limit_usd"], budget["stopped_by"], budget["spent_usd"]) == (0.5, "step", 0.75)
    assert any(agent_steps.BUDGET_STOP_OUTCOME_KEY in patch for _, patch in world.outcomes)


@pytest.mark.parametrize(("state", "expected"), [("unreachable", "step_network_unavailable"), ("ok", None)])
def test_a_run_that_could_not_reach_the_sidecar_fails_with_the_readiness_reason(world, monkeypatch, state, expected):
    from src.workflows import step_network

    monkeypatch.setattr(step_network, "sidecar_state", lambda: state)
    world.executor().run(_ctx())
    raw = "[Errno -3] Temporary failure in name resolution"
    world.jobs[0].update(status="failed", error=raw, payload_json={})
    outcome = world.executor().run(_ctx())
    assert isinstance(outcome, StepFailed) and outcome.error_code == expected
    assert (outcome.error == raw) is (expected is None)
    assert expected is None or "the sidecar did not answer" in outcome.error


def test_the_next_attempt_is_a_new_job_with_its_own_reservation(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="failed", error="boom", payload_json={})
    second = _ctx(attempt=2)
    world.open_attempt = "2"
    world.jobs[:] = []
    assert isinstance(world.executor().run(second), StepWaiting)
    assert world.created[-1]["idempotency_key"] == "wfstep:r1:r1:assess:2"
    assert StepClaim.from_context(world.created[-1]["payload"]["workflow_step"]).attempt == 2


def test_an_exhausted_root_budget_fails_the_step_without_launching(world):
    outcome = world.executor().run(_ctx(Budget(bound_ok=False)))
    assert isinstance(outcome, StepFailed) and not outcome.retryable and not world.created


@pytest.mark.parametrize(
    "mutate",
    [
        lambda w: setattr(w, "agent", {"id": "ag1", "owner_user_id": "other", "deleted_at": None}),
        lambda w: setattr(w, "agent", None),
        lambda w: setattr(w, "config", types.SimpleNamespace(provider="kai-agent", docker_images={})),
    ],
)
def test_a_snapshot_that_cannot_be_applied_blocks_the_step_before_any_launch(world, mutate):
    mutate(world)
    assert isinstance(world.executor().run(_ctx()), StepBlocked)
    assert not world.created


@pytest.mark.parametrize(
    "resolved",
    [
        {"task": "t", "input": {}},
        {"task": "t", "input": {}, "limits": {"sandbox_template": "unmapped"}},
    ],
)
def test_a_missing_authority_grant_or_unenforceable_limits_block_the_step(world, resolved):
    assert isinstance(world.executor().run(_ctx(resolved=resolved)), StepBlocked)
    assert not world.created


@pytest.mark.parametrize(
    ("profile", "network"),
    [(None, ()), ({"egress_allow": ["example.com"]}, ("example.com",))],
)
def test_a_step_reaches_only_the_hosts_it_lists_itself(world, profile, network):
    limits = {"max_turns": 5, "sandbox_template": None, "egress_allow": ["example.com", "other.example.com"]}
    body = {**_ctx().body, **({"profile": profile} if profile else {})}
    world.executor().run(_ctx(resolved={"task": "judge", "input": {"issues": []}, "limits": limits}, body=body))
    (created,) = world.created
    claim = StepClaim.from_context(created["payload"]["workflow_step"])
    assert claim is not None and claim.network == network


def test_an_unresolvable_tool_blocks_the_step(world, monkeypatch):
    monkeypatch.setattr(
        agent_steps, "resolve_tools", lambda tools, pins, step_input: ([], {}, {}, "no read-only connected tool")
    )
    assert isinstance(world.executor().run(_ctx()), StepBlocked) and not world.created


def test_a_missing_snapshot_blocks_and_switch_off_blocks(world, monkeypatch):
    assert isinstance(world.executor().run(_ctx(execution_snapshot={})), StepBlocked)
    monkeypatch.setattr(agent_steps, "_switch_on", lambda: False)
    assert isinstance(world.executor().run(_ctx()), StepBlocked) and not world.created


def test_a_dry_run_launches_with_the_same_confinement(world):
    world.executor().run(_ctx(mode="test"))
    claim = StepClaim.from_context(world.created[0]["payload"]["workflow_step"])
    assert claim.mode == "test" and claim.tool_ids == ("linear_issues",)


def test_the_worker_hands_the_session_its_claim_and_refuses_a_dead_one(monkeypatch, state):
    claim = _claim()
    monkeypatch.setattr(agent_steps, "_switch_on", lambda: True)
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
    kwargs = agent_steps.step_launch_kwargs(claim.to_context())
    assert kwargs["profile"] == WORKFLOW_STEP_PROFILE and kwargs["memory_off"] is True
    handed = StepClaim.from_context(kwargs["profile_context_json"])
    assert handed.step_run_id == claim.step_run_id and handed.profile["max_turns"] == 5
    state["run_cancel"] = "t"
    with pytest.raises(RuntimeError, match=agent_claims.CLAIM_CANCELLED):
        agent_steps.step_launch_kwargs(claim.to_context())
    monkeypatch.setattr(agent_steps, "_switch_on", lambda: False)
    with pytest.raises(RuntimeError):
        agent_steps.step_launch_kwargs(claim.to_context())
    with pytest.raises(RuntimeError):
        agent_steps.step_launch_kwargs({"agent_id": "ag1"})


def _registry(monkeypatch, rows, sources):
    monkeypatch.setattr(
        "src.repositories.tool_registry_repo", lambda: types.SimpleNamespace(list_by_mode=lambda *a, **k: rows)
    )
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: types.SimpleNamespace(get=sources.get))


def test_tools_resolve_through_the_pinned_source_and_get_their_destination_fixed(monkeypatch):
    rows = [
        {"tool_id": "t_read", "original_name": "list_issues", "source_id": "s_linear", "read_only_hint": True},
        {"tool_id": "t_other", "original_name": "list_issues", "source_id": "s_other", "read_only_hint": True},
        {"tool_id": "t_write", "original_name": "list_issues", "source_id": "s_linear", "mutating": True},
        {"tool_id": "t_nohint", "original_name": "list_comments", "source_id": "s_linear", "read_only_hint": None},
    ]
    sources = {"s_linear": {"id": "s_linear", "name": "Linear", "scope": "per_user"}, "s_other": {"id": "s_other"}}
    _registry(monkeypatch, rows, sources)
    ids, constraints, forbidden, problem = agent_steps.resolve_tools(
        ["linear.read_issues"], {"linear": "s_linear"}, {"project": "p1"}
    )
    assert (ids, constraints, forbidden, problem) == (
        ["t_read"],
        {"t_read": {"project": {"fixed": "p1"}}},
        {"t_read": []},
        None,
    )
    assert agent_steps.resolve_tools(["linear.read_issues"], {"linear": "s_linear"}, {})[3]
    assert agent_steps.resolve_tools(["linear.read_comments"], {"linear": "s_linear"}, {"project": "p1"})[3]
    assert agent_steps.resolve_tools(["linear.read_issues"], {}, {"project": "p1"})[3]
    assert agent_steps.resolve_tools(["linear.create_comment"], {"linear": "s_linear"}, {})[3]
    assert agent_steps.resolve_tools(["nope"], {}, {})[3]


def test_a_comment_read_is_pinned_on_the_upstream_selector_and_other_parents_are_forbidden(monkeypatch):
    rows = [{"tool_id": "t_c", "original_name": "list_comments", "source_id": "s_linear", "read_only_hint": True}]
    _registry(monkeypatch, rows, {"s_linear": {"id": "s_linear", "scope": "per_user"}})
    ids, constraints, forbidden, problem = agent_steps.resolve_tools(
        ["linear.read_comments"], {"linear": "s_linear"}, {"project": "p1"}
    )
    assert problem is None and constraints == {"t_c": {"projectId": {"fixed": "p1"}}}
    assert {"issueId", "documentId", "milestoneId", "initiativeId", "statusUpdateId"} <= set(forbidden["t_c"])


def test_a_shared_credential_source_cannot_serve_a_step(monkeypatch):
    rows = [{"tool_id": "t_read", "original_name": "list_issues", "source_id": "s_linear", "read_only_hint": True}]
    _registry(monkeypatch, rows, {"s_linear": {"id": "s_linear", "scope": "shared"}})
    assert agent_steps.resolve_tools(["linear.read_issues"], {"linear": "s_linear"}, {"project": "p1"})[3]


def test_the_executor_answers_the_engine_with_a_verdict_for_the_step_name(world, monkeypatch):
    seen = {}

    def fake(operation):
        seen["op"] = operation
        return types.SimpleNamespace(
            allowed=True, message="", credential_subject_user_id="c1", consent_id="k1", limits={"max_turns": 3}
        )

    monkeypatch.setattr(agent_steps, "authorize_operation_for", fake)
    verdict = world.executor().authorize(_ctx(step_path="loop/assess"))
    assert verdict.allowed and verdict.credential_subject_user_id == "c1" and verdict.limits == {"max_turns": 3}
    assert seen["op"] == {
        "run_id": "r1",
        "contract": "agent.start",
        "agent_slug": "reviewer",
        "step": "assess",
    }
    monkeypatch.setattr(agent_steps, "authorize_operation_for", lambda op: None)
    assert not world.executor().authorize(_ctx()).allowed


def test_cancel_asks_the_agent_run_to_stop_and_keeps_the_charge_uncertain(world, monkeypatch):
    stopped = []
    monkeypatch.setattr("app.chat.agent_run_cancel.request_cancel", lambda run_id, user: stopped.append((run_id, user)))
    world.executor().cancel(_ctx())
    assert stopped == []
    world.executor().run(_ctx())
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal("5")}
    budget = Budget()
    world.executor().cancel(_ctx(budget))
    assert stopped == [(world.created[0]["run"]["id"], "u1")] and budget.unknown == ["res1"]


def test_the_credential_subject_comes_from_the_engine_context(world, monkeypatch):
    seen = []
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: types.SimpleNamespace(get_by_id=lambda i: seen.append(i) or {"id": i, "email": "c@x"}),
    )
    world.executor().run(_ctx(credential_subject_user_id="consenter"))
    assert seen == ["consenter"] and world.created[0]["payload"]["owner_email"] == "c@x"


def test_two_workflows_with_the_same_step_never_share_a_job_or_an_agent_run(world):
    world.executor().run(_ctx())
    other = _ctx(run_id="r2", root_run_id="r2")
    outcome = world.executor().run(other)
    assert isinstance(outcome, StepWaiting) and len(world.created) == 2
    keys = {c["idempotency_key"] for c in world.created}
    assert keys == {"wfstep:r1:r1:assess:1", "wfstep:r2:r2:assess:1"}
    assert world.created[0]["run"]["id"] != world.created[1]["run"]["id"]


def test_the_agents_own_argument_rules_survive_into_the_step_policy(sessions, state, monkeypatch):
    claim = _claim(tool_ids=("t1", "t2"), tool_constraints={"t1": {"project": {"fixed": "p1"}}, "t2": {}})
    sessions["chat1"] = _session(claim=claim)
    agent_policy = {"t1": {"project": {"allowed": ["p1", "p2"]}, "limit": {"fixed": 5}}, "t3": {}}
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: agent_policy)
    policy = agent_claims.step_tool_policy("chat1")
    assert policy == {"t1": {"project": {"fixed": "p1"}, "limit": {"fixed": 5}}}
    agent_policy["t1"] = {"project": {"fixed": "other"}}
    assert agent_claims.step_tool_policy("chat1") == {}
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: None)
    assert agent_claims.step_tool_policy("chat1") == {}
    authority = _authority()
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "t1", "mutating": False}, authority)
    assert mcp_policy.filter_by_agent_tool_policy([{"tool_id": "t1"}], authority) == []


def test_a_call_outside_the_step_destination_is_refused(sessions, state, monkeypatch):
    claim = _claim(tool_constraints={"linear_issues": {"project": {"fixed": "p1"}}})
    sessions["chat1"] = _session(claim=claim)
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    authority = _authority()
    tool = {"tool_id": "linear_issues", "mutating": False}
    mcp_policy.enforce_agent_tool_arguments(tool, authority, {"project": "p1"})
    with pytest.raises(mcp_policy.ActionArgumentRefused):
        mcp_policy.enforce_agent_tool_arguments(tool, authority, {"project": "private"})
    with pytest.raises(mcp_policy.ActionArgumentRefused):
        mcp_policy.enforce_agent_tool_arguments(tool, authority, {})


def test_switching_workflows_off_revokes_the_relays_at_the_next_call(sessions, state, monkeypatch):
    sessions["chat1"] = _session()
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) is None
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: False)
    assert agent_claims.ticket_refusal({"session_id": "chat1", "scope": "main"}) == agent_claims.CLAIM_SWITCH


def test_a_failed_session_lookup_fails_the_request_as_it_always_did(monkeypatch):
    def boom(session_id):
        raise RuntimeError("down")

    monkeypatch.setattr(agent_claims, "session_of", boom)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    with pytest.raises(RuntimeError):
        agent_claims.ticket_refusal({"session_id": "x", "scope": "main"})


def test_the_session_is_read_once_per_ticket_and_reused_by_the_chain(sessions, state, monkeypatch):
    reads = []
    sessions["chat1"] = _session()
    monkeypatch.setattr(agent_claims, "session_of", lambda sid: reads.append(sid) or sessions[sid])
    row = {"session_id": "chat1", "scope": "main"}
    assert agent_claims.ticket_refusal(row) is None
    assert agent_claims.ticket_refusal(row) is None
    assert reads == ["chat1"] and row["_session"] is sessions["chat1"]


def test_a_forbidden_alternative_selector_is_refused(sessions, state, monkeypatch):
    claim = _claim(
        tool_constraints={"linear_issues": {"projectId": {"fixed": "p1"}}},
        tool_forbidden={"linear_issues": ["issueId"]},
    )
    sessions["chat1"] = _session(claim=claim)
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    tool = {"tool_id": "linear_issues", "mutating": False}
    mcp_policy.enforce_agent_tool_arguments(tool, _authority(), {"projectId": "p1"})
    with pytest.raises(mcp_policy.ActionArgumentRefused):
        mcp_policy.enforce_agent_tool_arguments(tool, _authority(), {"projectId": "p1", "issueId": "OTHER-1"})


def test_the_step_cap_follows_the_current_instance_ceiling(sessions, monkeypatch):
    sessions["chat1"] = _session()
    monkeypatch.setattr("app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: None)
    monkeypatch.setattr(
        "app.agent_execution_policy.get_execution_policy", lambda: types.SimpleNamespace(run_budget_usd_ceiling=1)
    )
    assert agent_claims.step_budget_usd("chat1") == 1.0


def test_a_cost_above_the_reservation_is_recorded_as_it_was(world):
    world.executor().run(_ctx())
    world.costs["sess1"] = 9.0
    world.shared["sess1"] = 9.0
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert budget.settled == [("res1", Decimal(9))] and outcome.cost_usd == Decimal(9)


def test_the_bound_never_exceeds_the_instance_ceiling(world):
    budget = Budget()
    ctx = _ctx(budget, resolved={"task": "t", "input": {}, "limits": {"run_budget_usd": 500}})
    world.executor().run(ctx)
    assert budget.reserved[0][1] == Decimal(50)


def test_an_agent_edited_after_activation_blocks_the_step(world, monkeypatch):
    monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: "sha256:edited")
    assert isinstance(world.executor().run(_ctx()), StepBlocked) and not world.created
    snapshot = {"agents": {"assess": {"agent_id": "ag1", "slug": "reviewer"}}}
    assert isinstance(world.executor().run(_ctx(execution_snapshot=snapshot)), StepBlocked)


def test_dispatch_intersects_the_stored_claim_with_the_current_restrictions(monkeypatch, state):
    claim = _claim(profile={"max_turns": 100, "run_budget_usd": 10}, bound_usd="10", agent_digest="sha256:pinned")
    monkeypatch.setattr(agent_steps, "_switch_on", lambda: True)
    monkeypatch.setattr(
        "app.agent_execution_policy.load_effective_profile",
        lambda agent_id, strict=False: {"max_turns": 5, "run_budget_usd": 1},
    )
    monkeypatch.setattr(
        "app.agent_execution_policy.get_execution_policy",
        lambda: types.SimpleNamespace(
            allowed_templates=(), max_turns_ceiling=50, tool_timeout_s_ceiling=600, run_budget_usd_ceiling=50
        ),
    )
    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: types.SimpleNamespace(get_by_id=lambda i, include_managed=False: {"id": i}),
    )
    monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: "sha256:pinned")
    kwargs = agent_steps.step_launch_kwargs(claim.to_context())
    narrowed = StepClaim.from_context(kwargs["profile_context_json"])
    assert narrowed.profile["max_turns"] == 5 and narrowed.profile["run_budget_usd"] == 1
    assert Decimal(narrowed.bound_usd) == Decimal(1)
    monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: "sha256:edited")
    with pytest.raises(RuntimeError, match="agent_changed"):
        agent_steps.step_launch_kwargs(claim.to_context())
    monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: "sha256:pinned")
    stale = _claim(profile={"sandbox_template": "gone"}, agent_digest="sha256:pinned")
    with pytest.raises(RuntimeError, match=agent_claims.CLAIM_RESTRICTED):
        agent_steps.step_launch_kwargs(stale.to_context())


def test_the_broker_cap_follows_the_tighter_of_stored_and_current(sessions, monkeypatch):
    from app.api import broker_agent_policy as policy

    sessions["chat1"] = _session()
    monkeypatch.setattr(
        "app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: {"run_budget_usd": 1.0}
    )
    monkeypatch.setattr(
        "src.repositories.llm_calls_repo", lambda: types.SimpleNamespace(session_cost_usd=lambda sid: 0.0)
    )
    monkeypatch.setattr(policy, "shared_session_spend_usd", lambda sid: None)
    assert policy.run_budget_state("ag1", "chat1") == (1.0, 0.0)


def _finished(world, reserved="5"):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.step = {"decision": {"detail": {agent_steps.AGENT_JOB_KEY: world.jobs[0]["id"]}}}
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(reserved)}


def test_settlement_is_what_the_session_spent_the_larger_of_counter_and_ledger(world, monkeypatch):
    _finished(world, reserved="2")
    world.costs["sess1"] = 1.0
    world.shared["sess1"] = 3.0
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert budget.settled == [("res1", Decimal("3.0"))] and outcome.cost_usd == Decimal("3.0")
    world.costs["sess1"] = 4.0
    world.shared["sess1"] = 0.0
    ledger = Budget()
    world.executor().run(_ctx(ledger))
    assert ledger.settled == [("res1", Decimal("4.0"))]
    world.costs["sess1"] = 0.5
    low = Budget()
    world.executor().run(_ctx(low))
    assert low.settled == [("res1", Decimal("0.5"))]


def test_a_spend_that_cannot_be_read_stays_not_known(world, monkeypatch):
    _finished(world, reserved="2")
    world.shared.pop("sess1")
    unreachable = Budget()
    world.executor().run(_ctx(unreachable))
    assert unreachable.settled == [] and unreachable.unknown == ["res1"]
    world.shared["sess1"] = 0.75
    monkeypatch.setattr(
        "src.repositories.llm_calls_repo",
        lambda: types.SimpleNamespace(session_cost_usd=lambda sid: (_ for _ in ()).throw(RuntimeError("down"))),
    )
    unreadable = Budget()
    world.executor().run(_ctx(unreadable))
    assert unreadable.settled == [] and unreadable.unknown == ["res1"]


@pytest.mark.parametrize(
    "row",
    [
        {"status": "running", "session_id": "sess1"},
        {"status": "queued", "session_id": "sess1"},
        {"status": "cancelled", "session_id": "sess1", "cancel_requested_at": "t"},
        None,
    ],
)
def test_an_unfinished_session_never_settles(world, row):
    _finished(world)
    world.run_row = row
    budget = Budget()
    world.executor().run(_ctx(budget))
    assert budget.settled == [] and budget.unknown == ["res1"]


def test_a_confirmed_cancel_settles_and_a_session_that_never_started_settles_zero(world):
    _finished(world)
    world.run_row = {
        "status": "cancelled",
        "session_id": "sess1",
        "cancel_requested_at": "t",
        "cancel_confirmed_at": "t2",
    }
    budget = Budget()
    world.executor().run(_ctx(budget))
    assert budget.settled == [("res1", Decimal("0.75"))]
    world.run_row = {"status": "failed", "session_id": None}
    never = Budget()
    world.executor().run(_ctx(never))
    assert never.settled == [("res1", Decimal(0))]


def test_the_agents_instructions_are_captured_when_the_digest_was_verified(world):
    world.executor().run(_ctx())
    claim = StepClaim.from_context(world.created[0]["payload"]["workflow_step"])
    assert claim.instructions == "Be exact." and claim.agent_digest == "sha256:pinned"
    assert claim.tool_forbidden == {"linear_issues": ["issueId"]}


def test_a_missing_digest_function_blocks_the_step_and_the_dispatch(world, monkeypatch, state):
    def missing(agent):
        raise ModuleNotFoundError("src.workflows.rights")

    monkeypatch.setattr(agent_steps, "current_agent_digest", missing)
    assert isinstance(world.executor().run(_ctx()), StepBlocked) and not world.created
    monkeypatch.setattr("app.agent_execution_policy.load_effective_profile", lambda agent_id, strict=False: None)
    monkeypatch.setattr(
        "app.agent_execution_policy.get_execution_policy",
        lambda: types.SimpleNamespace(
            allowed_templates=(), max_turns_ceiling=50, tool_timeout_s_ceiling=600, run_budget_usd_ceiling=50
        ),
    )
    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: types.SimpleNamespace(get_by_id=lambda i, include_managed=False: {"id": i}),
    )
    with pytest.raises(RuntimeError, match="agent_unchecked"):
        agent_steps.step_launch_kwargs(_claim(agent_digest="sha256:pinned").to_context())


def test_unknown_costs_are_reconciled_only_when_the_session_is_finished(world, monkeypatch):
    unknown = [{"id": "res1", "invocation_id": "r1:assess:1", "reserved_usd": Decimal(1)}]
    settled = []
    row = {"status": "running", "session_id": "sess1", "cancel_requested_at": "t"}
    monkeypatch.setattr(
        "src.repositories.workflow_engine_repo",
        lambda: types.SimpleNamespace(unknown_step_reservations=lambda root: unknown),
    )
    only = agent_steps.agent_run_id_for(agent_steps.marker_key("r1", "r1:assess:1"))
    monkeypatch.setattr(
        "src.repositories.agent_runs_repo",
        lambda: types.SimpleNamespace(get=lambda rid: row if rid == only else None),
    )
    world.shared["sess1"] = 2.5

    def reconcile():
        return agent_steps.reconcile_unknown_costs("r1", lambda rid, amount: settled.append((rid, amount)))

    assert reconcile() == 0
    row.update(status="cancelled")
    assert reconcile() == 0
    row.update(cancel_confirmed_at="t2")
    assert reconcile() == 1 and settled == [("res1", Decimal("2.5"))]


def test_a_reservation_is_reconciled_over_every_launch_of_its_session_cap_retries(monkeypatch):
    unknown = [{"id": "res1", "invocation_id": "r1:assess:1", "reserved_usd": Decimal(1)}]
    base = agent_steps.marker_key("r1", "r1:assess:1")
    runs = {
        agent_steps.agent_run_id_for(base): {"status": "failed", "session_id": None},
        agent_steps.agent_run_id_for(f"{base}:s1"): {
            "status": "cancelled",
            "session_id": "sess1",
            "cancel_requested_at": "t",
            "cancel_confirmed_at": "t2",
        },
    }
    monkeypatch.setattr(
        "src.repositories.workflow_engine_repo",
        lambda: types.SimpleNamespace(unknown_step_reservations=lambda root: unknown),
    )
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: types.SimpleNamespace(get=runs.get))
    monkeypatch.setattr("app.api.broker_agent_policy.shared_session_spend_usd", lambda sid: 0.1)
    monkeypatch.setattr(
        "src.repositories.llm_calls_repo", lambda: types.SimpleNamespace(session_cost_usd=lambda sid: 0.1)
    )
    settled = []
    agent_steps.reconcile_unknown_costs("r1", lambda rid, amount: settled.append((rid, amount)))
    assert settled == [("res1", Decimal("0.1"))]


def test_liveness_is_read_again_just_before_the_tool_dispatch(sessions, state):
    sessions["chat1"] = _session()
    row = {"session_id": "chat1", "scope": "mcp"}
    assert agent_claims.ticket_refusal(row) is None
    assert agent_claims.refresh_ticket_refusal(row) is None
    state["run_cancel"] = "t"
    assert agent_claims.refresh_ticket_refusal(row) == agent_claims.CLAIM_CANCELLED
    assert row["_step_refusal"] == agent_claims.CLAIM_CANCELLED
    sessions["plain"] = _session(profile=None, session_id="plain")
    plain = {"session_id": "plain", "scope": "main"}
    assert agent_claims.ticket_refusal(plain) is None
    assert agent_claims.refresh_ticket_refusal(plain) is None


def test_a_step_session_reads_its_session_once_and_its_liveness_once_more_at_the_tool_call(monkeypatch):
    reads = []
    session_reads = []
    step_session = _session()
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr(
        "src.repositories.chat_session_repo",
        lambda: types.SimpleNamespace(get_session=lambda sid: session_reads.append(sid) or step_session),
    )
    monkeypatch.setattr(
        "src.repositories.workflow_engine_repo",
        lambda: types.SimpleNamespace(step_claim_state=lambda *a: reads.append(a) or dict(LIVE_STATE)),
    )
    monkeypatch.setattr(agent_claims, "_switch_on", lambda: True)
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    row = {"session_id": "chat1", "scope": "mcp"}
    assert agent_claims.ticket_refusal(row) is None
    assert len(reads) == 1
    assert session_reads == ["chat1"]
    authority = _authority()
    tool = {"tool_id": "linear_issues", "mutating": False}
    with agent_claims.request_state("chat1", row["_session"], row["_step_refusal"]):
        mcp_policy.enforce_agent_tool_policy(tool, authority)
        mcp_policy.enforce_agent_tool_arguments(tool, authority, {})
        assert mcp_policy.filter_by_agent_tool_policy([tool], authority) == [tool]
    assert len(reads) == 2 and session_reads == ["chat1"]


def test_an_ordinary_ticket_reads_its_session_once_and_gains_no_failure_path(sessions, state, monkeypatch):
    import app.api.broker as broker

    reads = []
    sessions["plain"] = _session(profile=None, session_id="plain")
    monkeypatch.setattr(agent_claims, "session_of", lambda sid: reads.append(sid) or sessions[sid])
    row = {"session_id": "plain", "scope": "main"}
    monkeypatch.setattr(broker, "ticket_repo", lambda: types.SimpleNamespace(resolve=lambda token: row))
    monkeypatch.setattr("app.auth.run_identity.agent_is_paused", lambda agent_id: False)
    monkeypatch.setattr("app.auth.run_identity.session_run_is_yielded", lambda sid: False)
    monkeypatch.setattr("app.chat.channel_turns.gate_broker_ticket", lambda r: None)
    request = Request({"type": "http", "path": "/api/broker/agnes-api", "headers": [(b"authorization", b"Bearer t")]})
    assert broker.require_broker_ticket(request)["session_id"] == "plain"
    assert reads == ["plain"]


def test_the_enforcement_before_the_tool_call_reads_the_liveness_afresh(sessions, state, monkeypatch):
    sessions["chat1"] = _session()
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    tool = {"tool_id": "linear_issues", "mutating": False}
    authority = _authority()
    with agent_claims.request_state("chat1", sessions["chat1"], None):
        state["run_cancel"] = "t"
        mcp_policy.enforce_agent_tool_policy(tool, authority)
        with pytest.raises(mcp_policy.ToolNotInActionPolicy):
            mcp_policy.enforce_agent_tool_arguments(tool, authority, {})


def test_artifact_backed_instructions_are_part_of_the_pinned_digest(monkeypatch):
    from src.voice import instructions
    from src.workflows import rights

    agent = {"id": "ag1", "system_prompt": "x"}
    monkeypatch.setattr(instructions, "bound_artifact_id", lambda row: "art1")
    state = {"sha": "A"}
    monkeypatch.setattr(
        instructions,
        "resolve_agent_instructions",
        lambda row: instructions.ResolvedInstructions("t", "art1", 1, state["sha"]),
    )
    pinned = rights.agent_digest(agent)
    assert rights.agent_digest(agent) == pinned
    state["sha"] = "B"
    assert rights.agent_digest(agent) != pinned
    monkeypatch.setattr(instructions, "bound_artifact_id", lambda row: None)
    assert rights.agent_digest(agent) == rights.agent_digest({**agent})


def test_editing_the_instruction_artifact_blocks_the_launch_until_reactivation(world, monkeypatch):
    from src.voice import instructions
    from src.workflows import rights

    state = {"sha": "A", "text": "Text A"}
    monkeypatch.setattr(instructions, "bound_artifact_id", lambda row: "art1")
    monkeypatch.setattr(
        instructions,
        "resolve_agent_instructions",
        lambda row: instructions.ResolvedInstructions(state["text"], "art1", 1, state["sha"]),
    )
    monkeypatch.setattr(agent_steps, "current_agent_digest", lambda agent: rights.agent_digest(dict(agent)))
    pinned = rights.agent_digest(world.agent)
    ctx = _ctx()
    ctx.execution_snapshot["agents"]["assess"]["agent_digest"] = pinned
    state.update(sha="B", text="Text B")
    blocked = world.executor().run(ctx)
    assert isinstance(blocked, StepBlocked) and "reactivate" in blocked.reason
    ctx = _ctx()
    ctx.execution_snapshot["agents"]["assess"]["agent_digest"] = rights.agent_digest(world.agent)
    outcome = world.executor().run(ctx)
    assert isinstance(outcome, StepWaiting)


@pytest.mark.parametrize(
    ("shorthand", "good", "bad"),
    [
        ({"ok": "bool", "summary": "string"}, {"ok": True, "summary": "x"}, {"ok": "yes", "summary": "x"}),
        ({"n": "number"}, {"n": 1.5}, {"n": "1.5"}),
        ({"tags": ["string"]}, {"tags": ["a", "b"]}, {"tags": "a"}),
        ({"level": ["low", "high"]}, {"level": "low"}, {"level": "mid"}),
        ({"item": {"id": "int", "note?": "string"}}, {"item": {"id": 3}}, {"item": {"note": "x"}}),
    ],
)
def test_the_response_format_is_real_json_schema_compiled_from_the_shorthand(world, shorthand, good, bad):
    from jsonschema import Draft202012Validator

    ctx = _ctx(body={**_ctx().body, "output_schema": shorthand})
    prepared = world.executor().prepare(ctx)
    assert isinstance(prepared, agent_steps.Prepared)
    schema = prepared.response_format["schema"]
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    assert validator.is_valid(good)
    assert not validator.is_valid(bad)


@pytest.fixture
def noted(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(agent_claims, "note_step_refusal", lambda sid, code, tool=None: calls.append((sid, code, tool)))
    return calls


def test_a_refused_tool_fails_the_attempt_even_when_the_answer_is_valid_json(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.run_row = {
        "status": "succeeded",
        "session_id": "sess1",
        "outcome_json": {"_agnes_step_refusal": {"code": "tool_not_in_policy", "tool": "linear_create_comment"}},
    }
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepFailed) and outcome.retryable
    assert outcome.error == "the step's agent tried a tool this workflow does not allow (linear_create_comment)"
    assert budget.settled == [("res1", Decimal("0.75"))]
    assert not world.outcomes


def test_a_tool_error_that_the_agent_recovered_from_does_not_fail_the_attempt(world):
    world.executor().run(_ctx())
    world.jobs[0].update(status="done", payload_json={"result": {"parsed": {"problem": True}, "session_id": "sess1"}})
    world.run_row = {"status": "succeeded", "session_id": "sess1", "outcome_json": {"summary": "ok"}}
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    assert isinstance(world.executor().run(_ctx()), StepDone)


def test_a_connected_tool_refusal_is_recorded_for_a_step_session_at_every_policy_gate(
    sessions, state, monkeypatch, noted
):
    sessions["chat1"] = _session(
        claim=_claim(tool_forbidden={"linear_issues": ["issueId"]}, tool_constraints={"linear_issues": {}})
    )
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    authority = _authority()
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "unrelated", "mutating": False}, authority)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_issues", "mutating": True}, authority)
    with pytest.raises(mcp_policy.ActionArgumentRefused):
        mcp_policy.enforce_agent_tool_arguments(
            {"tool_id": "linear_issues", "mutating": False}, authority, {"issueId": "X"}
        )
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: None)
    sessions["chat1"] = _session(claim=_claim(tool_ids=()))
    monkeypatch.setattr(agent_claims, "step_policy", lambda sid, fresh=False: None)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_issues", "mutating": False}, authority)
    assert noted == [
        ("chat1", "tool_not_in_policy", "unrelated"),
        ("chat1", "step_write", "linear_issues"),
        ("chat1", "argument_refused", "linear_issues"),
        ("chat1", "no_action_policy", "linear_issues"),
    ]


def test_an_ordinary_session_refusal_is_never_recorded_as_a_step_refusal(sessions, state, monkeypatch, noted):
    sessions["plain"] = _session(profile=None, session_id="plain")
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"allowed_tool": {}})
    authority = _authority(session_id="plain", action_mode=False)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "other", "mutating": False}, authority)
    assert noted == []


def test_the_latch_is_written_by_session_only_for_a_step_session(sessions, monkeypatch):
    latched: list[tuple] = []
    repo = types.SimpleNamespace(latch_step_refusal=lambda sid, refusal: latched.append((sid, refusal)))
    monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: repo)
    sessions["chat1"] = _session()
    sessions["plain"] = _session(profile=None, session_id="plain")
    agent_claims.note_step_refusal("plain", "x", "t")
    agent_claims.note_step_refusal("missing", "x", "t")
    agent_claims.note_step_refusal(None, "x", "t")
    assert latched == []
    agent_claims.note_step_refusal("chat1", "tool_not_in_policy", "t1")
    assert latched == [("chat1", {"code": "tool_not_in_policy", "tool": "t1"})]


def test_a_failing_latch_write_never_breaks_the_refusal_itself(sessions, monkeypatch):
    attempts = []

    def boom():
        attempts.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr("src.repositories.agent_runs_repo", boom)
    sessions["chat1"] = _session()
    assert agent_claims.note_step_refusal("chat1", "x", "t") is None
    assert attempts == [1]


def test_the_broker_records_a_step_refusal_on_a_forbidden_path_and_a_dead_step(sessions, state, monkeypatch, noted):
    from app.api import broker

    monkeypatch.setattr(broker, "note_step_refusal", lambda sid, code, tool=None: noted.append((sid, code, tool)))
    sessions["chat1"] = _session()
    monkeypatch.setattr(broker, "chat_session_repo", lambda: types.SimpleNamespace(get_session=sessions.get))
    monkeypatch.setattr(broker, "_replay_actor_user_id", lambda sid, session=None: "u1")
    monkeypatch.setattr(broker, "log_safe", lambda **kw: None)
    row = {"session_id": "chat1", "scope": "main"}
    with pytest.raises(HTTPException):
        asyncio.run(
            broker._replay(
                types.SimpleNamespace(app=None), row, {"method": "POST", "path": "/api/sharing/grant", "body": {}}
            )
        )
    assert noted == [("chat1", "action_mode_path_forbidden", None)]

    noted.clear()
    request = Request({"type": "http", "path": "/api/broker/agnes-api", "headers": [(b"authorization", b"Bearer t")]})
    monkeypatch.setattr(broker, "ticket_repo", lambda: types.SimpleNamespace(resolve=lambda token: dict(row)))
    monkeypatch.setattr("app.auth.run_identity.agent_is_paused", lambda agent_id: False)
    monkeypatch.setattr("app.auth.run_identity.session_run_is_yielded", lambda sid: False)
    monkeypatch.setattr("app.chat.channel_turns.gate_broker_ticket", lambda r: None)
    state["run_cancel"] = "t"
    with pytest.raises(HTTPException):
        broker.require_broker_ticket(request)
    assert noted == [("chat1", agent_claims.CLAIM_CANCELLED, None)]


def test_a_write_dispatch_in_a_step_session_is_recorded_as_a_refusal(monkeypatch, noted):
    from src.artifacts import action_dispatch

    monkeypatch.setattr(action_dispatch, "_runs", lambda: types.SimpleNamespace(get_by_session=lambda sid: None))
    monkeypatch.setattr(action_dispatch, "is_mutating", lambda tool: True)
    authority = types.SimpleNamespace(action_mode=True, session_id="chat1")
    with pytest.raises(action_dispatch.DispatchRefused):
        action_dispatch.prepare_guard(authority, {"tool_id": "linear_create_comment"}, {}, {}, lambda *a: None)
    assert noted == [("chat1", "execution_retired", "linear_create_comment")]


def test_the_shared_grant_gate_records_a_mutating_refusal_and_a_revoked_step(sessions, state, monkeypatch, noted):
    sessions["chat1"] = _session()
    authority = _authority()
    tool = {"tool_id": "linear_create_comment", "mutating": True}

    def mutating_refused(t, a, include_mutating=True):
        raise mcp_policy.MutatingNotAllowed("no mutating grant")

    monkeypatch.setattr(mcp_policy, "_run_access_gates", mutating_refused)
    with pytest.raises(mcp_policy.MutatingNotAllowed):
        mcp_policy._enforce_access_gates(tool, authority)
    assert noted == [("chat1", "MutatingNotAllowed", "linear_create_comment")]

    noted.clear()
    state["workflow_paused"] = True
    sessions["chat1"] = _session()
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy.enforce_agent_tool_policy({"tool_id": "linear_issues", "mutating": False}, authority)
    assert noted and noted[0][0] == "chat1" and noted[0][1] == agent_claims.CLAIM_PAUSED


def test_the_shared_sign_in_gate_records_a_refusal(monkeypatch, noted):
    def refused(tool, source, authority):
        raise mcp_policy.ReaderSignInRequired("Linear")

    monkeypatch.setattr(mcp_policy, "_plan_personal_sign_in", refused)
    with pytest.raises(mcp_policy.ReaderSignInRequired):
        mcp_policy.enforce_personal_sign_in({"tool_id": "t9"}, {"id": "s"}, _authority())
    assert noted == [("chat1", "ReaderSignInRequired", "t9")]


def test_the_broker_records_a_paused_agent_and_a_scope_mismatch_for_a_step(sessions, state, monkeypatch, noted):
    from app.api import broker

    monkeypatch.setattr(broker, "note_step_refusal", lambda sid, code, tool=None: noted.append((sid, code, tool)))
    row = {"session_id": "chat1", "scope": "main"}
    monkeypatch.setattr(broker, "ticket_repo", lambda: types.SimpleNamespace(resolve=lambda token: dict(row)))
    monkeypatch.setattr("app.auth.run_identity.agent_is_paused", lambda agent_id: True)
    monkeypatch.setattr("app.auth.run_identity.session_run_is_yielded", lambda sid: False)
    monkeypatch.setattr("app.chat.channel_turns.gate_broker_ticket", lambda r: None)
    sessions["chat1"] = _session()
    request = Request({"type": "http", "path": "/api/broker/agnes-api", "headers": [(b"authorization", b"Bearer t")]})
    with pytest.raises(HTTPException):
        broker.require_broker_ticket(request)
    monkeypatch.setattr(broker, "audit_repo", lambda: types.SimpleNamespace(log=lambda **kw: None))
    with pytest.raises(HTTPException):
        broker._require_scope(row, "mcp")
    assert [code for _, code, _ in noted] == ["agent_paused", "ticket_scope_mismatch"]


def test_listing_tools_never_latches_a_refusal(sessions, state, monkeypatch, noted):
    sessions["chat1"] = _session()
    authority = _authority(is_admin=True)
    monkeypatch.setattr("src.wallet.access_classify.is_purchased_source", lambda source_id: False)
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    state["workflow_paused"] = True
    rows = [{"tool_id": "linear_issues"}]
    assert mcp_policy.filter_by_agent_tool_policy(rows, authority) == []

    def refused(tool, authority, include_mutating=True):
        mcp_policy.note_denial(authority, tool, "inner")
        raise mcp_policy.GrantDenied("no")

    monkeypatch.setattr(mcp_policy, "_run_access_gates", refused)
    verdict = mcp_policy.passthrough_access_verdict({"tool_id": "unrelated", "mutating": False}, authority)
    assert verdict is not None and verdict.code == "no_grant"
    assert noted == []


def test_one_refusal_is_recorded_once_through_the_shared_gate(sessions, state, monkeypatch, noted):
    sessions["chat1"] = _session()
    monkeypatch.setattr(mcp_policy, "agent_tool_policy", lambda agent_id: {"linear_issues": {}})
    monkeypatch.setattr(mcp_policy, "connection_scope_ids", lambda authority: None)
    monkeypatch.setattr(mcp_policy, "check_mutating", lambda *a, **kw: None)
    monkeypatch.setattr(mcp_policy, "mcp_source_is_visible_to", lambda *a, **kw: True)
    monkeypatch.setattr("src.wallet.access_classify.is_purchased_source", lambda source_id: False)
    authority = _authority(is_admin=True)
    with pytest.raises(mcp_policy.ToolNotInActionPolicy):
        mcp_policy._enforce_access_gates({"tool_id": "unrelated", "mutating": False}, authority)
    assert noted == [("chat1", "tool_not_in_policy", "unrelated")]


def test_an_answer_with_a_field_named_step_refusal_is_not_a_refusal(world):
    world.executor().run(_ctx())
    world.jobs[0].update(
        status="done",
        payload_json={"result": {"parsed": {"step_refusal": {"tool": "x"}}, "session_id": "sess1"}},
    )
    world.run_row = {
        "status": "succeeded",
        "session_id": "sess1",
        "outcome_json": {"step_refusal": {"code": "a", "tool": "x"}},
    }
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}
    assert isinstance(world.executor().run(_ctx()), StepDone)


def test_a_tool_or_source_gone_mid_step_is_recorded_as_a_refusal(monkeypatch):
    from app.api.mcp import tools_generator

    noted: list[tuple] = []
    tools: dict[str, Any] = {"t1": {"tool_id": "t1", "mode": "passthrough", "enabled": False}}
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: types.SimpleNamespace(get=tools.get))
    monkeypatch.setattr("app.api.mcp_policy.agent_call_authority", lambda caller, agent_id: ("authority", agent_id))
    monkeypatch.setattr("app.api.mcp_policy.credential_agent_id", lambda caller: "ag1")
    monkeypatch.setattr(
        "app.api.mcp_policy.note_denial", lambda authority, tool, code: noted.append((authority, tool, code))
    )
    with pytest.raises(tools_generator.PassthroughRefusal):
        tools_generator._authorize_call(
            source={},
            original_name="x",
            arguments={},
            caller="u1",
            tool_id="t1",
            caller_agent_id=None,
            row=None,
            headers=None,
        )
    assert noted == [(("authority", "ag1"), {"tool_id": "t1"}, "tool_unavailable")]


def test_a_step_sandbox_mcp_server_sends_no_tool_telemetry(monkeypatch):
    from cli import maintenance
    from cli.mcp import _dynamic_passthrough, server

    installed: list[object] = []
    monkeypatch.setattr(maintenance, "disable_wait", lambda: None)
    monkeypatch.setenv("AGNES_ACTION_MODE", "1")
    monkeypatch.setattr(_dynamic_passthrough, "register_passthrough_tools", lambda mcp: [])
    monkeypatch.setattr(_dynamic_passthrough, "add_source_instructions", lambda mcp: False)
    monkeypatch.setattr(server, "_registered_tools", lambda: {})
    monkeypatch.setattr(server, "install_client_record", lambda mcp: installed.append(mcp))
    monkeypatch.setattr(server.mcp, "run", lambda *a, **kw: None)
    server.run()
    assert installed == []
    monkeypatch.setenv("AGNES_ACTION_MODE", "")
    server.run()
    assert installed == [server.mcp]


def _cap_job(world, *, error="concurrency_cap: user o@x has 3 active sessions; cap = 3"):
    world.executor().run(_ctx())
    world.jobs[0].update(status="failed", error=error, payload_json={})
    world.reservation = {"id": "res1", "state": "reserved", "reserved_usd": Decimal(5)}


def test_a_step_without_output_fields_fails_with_a_plain_reason(world):
    body = {key: value for key, value in _ctx().body.items() if key != "output_schema"}
    outcome = world.executor().run(_ctx(body=body))
    assert isinstance(outcome, StepFailed) and not world.created
    assert outcome.error == "Agent step 'assess' needs output fields: say what it answers with."


def test_a_full_session_cap_makes_the_step_wait_instead_of_fail(world):
    _cap_job(world)
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepWaiting) and outcome.reason == "agent_run"
    assert outcome.detail[agent_steps.CAP_WAITS] == 1 and outcome.resume_at is not None
    assert outcome.detail[agent_steps.CAP_NOTE] == "Waiting for a free agent session (the owner's limit is 3 at once)."
    assert budget.unknown == [] and budget.settled == []


def test_the_step_launches_again_once_the_backoff_has_passed(world, monkeypatch):
    _cap_job(world)
    waiting = world.executor().run(_ctx())
    world.step = {"decision": {"detail": dict(waiting.detail)}}
    assert len(world.created) == 1
    again = world.executor().run(_ctx())
    assert isinstance(again, StepWaiting) and len(world.created) == 1 and again.detail == waiting.detail
    later = agent_steps._now() + agent_steps.timedelta(seconds=120)
    monkeypatch.setattr(agent_steps, "_now", lambda: later)
    launched = world.executor().run(_ctx())
    assert isinstance(launched, StepWaiting) and len(world.created) == 2
    assert world.created[1]["idempotency_key"] == "wfstep:r1:r1:assess:1:s1"
    assert launched.detail[agent_steps.AGENT_JOB_KEY] == "j1" and launched.detail[agent_steps.CAP_WAITS] == 1


def test_the_wait_grows_with_each_refusal_and_gives_up_after_the_bound(world, monkeypatch):
    _cap_job(world)
    waiting = world.executor().run(_ctx())
    start = agent_steps._now()
    stale = {**waiting.detail, agent_steps.CAP_SINCE: (start - agent_steps.timedelta(minutes=31)).isoformat()}
    world.step = {"decision": {"detail": stale}}
    world.jobs.clear()
    world.jobs.append(
        {
            "id": "j2",
            "status": "failed",
            "idempotency_key": "wfstep:r1:r1:assess:1:s1",
            "error": "concurrency_cap: user o@x has 3 active sessions; cap = 3",
            "payload_json": {},
        }
    )
    stale[agent_steps.AGENT_JOB_KEY] = "j2"
    budget = Budget()
    outcome = world.executor().run(_ctx(budget))
    assert isinstance(outcome, StepFailed) and not outcome.retryable
    assert outcome.error == "No agent session was free for 30 minutes (the owner's limit is 3 at once)."
    assert outcome.error_code == "session_cap_wait"
