from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows import errors as E
from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from src.workflows.engine.coordinator import Coordinator
from src.workflows.engine.deterministic import Scripted, ScriptedGate, SimulatedCrash, scripted_registry
from src.workflows.engine.executors import ApprovalState, SendResult, StepDone, StepFailed, StepWaiting
from src.workflows.fence import Fence, LeaseLost
from src.workflows.locks import lock_root
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg
from tests.db_pg.test_workflows_pg import OTHER, OWNER, _activate, _wait_until_blocked

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture(autouse=True)
def _claim_authority_is_not_under_test(request, monkeypatch):
    monkeypatch.setattr("src.workflows.authority.claim_precheck", lambda inv: None)
    if "real_claim_check" not in request.fixturenames:
        monkeypatch.setattr("src.workflows.authority.claim_check", lambda conn, inv: None)


@pytest.fixture
def real_claim_check(monkeypatch):
    from src.workflows import authority

    original = authority.claim_check
    calls: list[tuple[str, str]] = []

    def spy(conn, inv):
        calls.append((inv["contract_name"], inv["id"]))
        return original(conn, inv)

    monkeypatch.setattr(authority, "claim_check", spy)
    return calls


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


BASIC = """
workflow: engine-demo
goal: "Every problem reaches the channel once"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
  channel: {slack_channel: "#alerts"}
  project: {linear_project: "Desk"}
do:
  - read:
      call: linear.read_comments
      input: {project: $bindings.project}
      output_schema: {comments: [{id: string, text: string}]}
  - assess:
      agent: $bindings.reviewer
      task: "judge"
      input: {comments: $read.output.comments}
      output_schema: {problem: bool}
      retry: {max_attempts: 2, backoff_seconds: 5}
  - route:
      switch:
        - when: $assess.output.problem
          do:
            - notify:
                call: slack.post_message
                input: {channel: $bindings.channel, text: "a problem"}
                approval: person
        - default: end
"""

READ_OUT = {"comments": [{"id": "c1", "text": "hello"}]}


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance_to(self, moment: datetime | None) -> None:
        if moment is not None and moment > self.now:
            self.now = moment


def _save(svc, text: str, activate: bool = True):
    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(text), artifacts_service=svc
    )
    return saved, (_activate(saved) if activate else None)


def _root(activation: dict, *, mode: str = "live", trigger_key: str | None = None) -> str:
    from src.repositories import workflow_runs_repo

    run, _ = workflow_runs_repo().create_root_run(
        activation_id=activation["id"],
        initiator_user_id=OWNER,
        trigger_kind="manual",
        trigger_key=trigger_key,
        mode=mode,
    )
    return run["id"]


def _fence() -> Fence:
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    jobs.enqueue("workflow-run", {"root_run_id": "x"}, max_attempts=25, idempotency_key=f"t-{uuid.uuid4().hex}")
    job = jobs.claim_next(kinds=["workflow-run"], worker_id="test", lease_seconds=120)
    assert job is not None
    return Fence(job["id"], job["lease_token"])


class ApprovingGate(ScriptedGate):
    def evaluate(self, ctx, invocation, plan) -> ApprovalState:
        from src.repositories import workflow_approvals_repo

        if not plan.approvals:
            return ApprovalState("not_required")
        repo = workflow_approvals_repo()
        now = datetime.now(UTC)
        ids: list[str] = []
        for stage in range(1, len(plan.approvals) + 1):
            settled = [
                row
                for row in repo.for_invocation(invocation["id"])
                if row["stage"] == stage and row["state"] in ("approved", "consumed")
            ]
            if settled:
                ids.append(settled[0]["id"])
                continue
            row, _ = repo.request(
                root_run_id=ctx.root_run_id,
                invocation_id=invocation["id"],
                policy="person",
                stage=stage,
                payload_hash=invocation["payload_hash"],
                evidence_digest=invocation["evidence_digest"],
                policy_digest=invocation["policy_digest"],
                authority_epoch=ctx.authority_epoch,
                assignee_user_id=None,
                owner_routed=True,
                approver_agent_id=None,
                expires_at=now + timedelta(days=30),
            )
            if row["state"] == "pending":
                row = repo.decide(row["id"], approve=True, decided_by_user_id=ctx.owner_user_id, via="person", now=now)
            ids.append(row["id"])
        return ApprovalState("ready", approval_ids=tuple(ids))


def _tick(root: str, scripted: Scripted, *, clock: Clock | None = None, gate=None, switch=None, fence=None, **extra):
    co = Coordinator(
        fence=fence or _fence(),
        clock=clock,
        executors=scripted_registry(scripted, ApprovingGate() if gate is None else gate),
        switch=switch or (lambda: True),
        **extra,
    )
    return co.tick(root)


def _drive(root: str, scripted: Scripted, *, clock: Clock | None = None, limit: int = 12, **kwargs):
    clock = clock or Clock()
    result = None
    for _ in range(limit):
        result = _tick(root, scripted, clock=clock, **kwargs)
        if result.done:
            return result
        clock.advance_to(result.wake)
    return result


def _state(root: str) -> str:
    from src.repositories import workflow_runs_repo

    return workflow_runs_repo().get(root)["state"]


def _steps(root: str) -> dict[str, dict]:
    from src.repositories import workflow_engine_repo

    return {s["step_path"]: s for s in workflow_engine_repo().steps_for_root(root)}


def _scripted(problem: bool = True, **kwargs) -> Scripted:
    return Scripted(outputs={"read": READ_OUT, "assess": {"problem": problem}}, **kwargs)


def test_the_run_list_names_the_version_each_run_ran_and_filters_by_it(svc):
    from src.workflows.engine import runs as engine_runs

    saved, first = _save(svc, BASIC)
    older = _root(first)
    later_on_first = _root(first, trigger_key="again")
    raw = parse_definition_text(BASIC)
    raw["goal"] = "a second version"
    second_version = workflows.add_version(
        actor={"id": OWNER},
        artifact_id=saved["artifact_id"],
        raw=raw,
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    second = _activate(
        {"artifact_id": saved["artifact_id"]},
        version=second_version["version_number"],
        expect_current=first["id"],
    )
    newer = _root(second)
    listed = engine_runs.list_runs(artifact_id=saved["artifact_id"])
    assert {r["id"]: r["definition_version"] for r in listed} == {older: 1, newer: 2, later_on_first: 1}
    ones = engine_runs.list_runs(artifact_id=saved["artifact_id"], definition_version=1, limit=1)
    assert [r["id"] for r in ones] == [later_on_first]
    assert engine_runs.list_runs(artifact_id=saved["artifact_id"], definition_version=7) == []


def test_a_run_walks_the_definition_and_sends_once(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    result = _drive(root, scripted)
    assert result.state == "succeeded" and _state(root) == "succeeded"
    steps = _steps(root)
    assert steps["assess"]["output"] == {"problem": True}
    assert steps["route"]["decision"]["case"] == 0
    assert [name for name, _ in scripted.delivered] == ["read", "notify"]
    from src.repositories import workflow_engine_repo

    invocations = workflow_engine_repo().invocations_for_root(root)
    assert {i["contract_name"]: i["state"] for i in invocations} == {
        "linear.read_comments": "succeeded",
        "slack.post_message": "succeeded",
    }
    assert all(len(i["receipts"]) == 1 and i["receipts"][0]["state"] == "accepted" for i in invocations)


def test_a_switch_without_a_matching_case_takes_default_end(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(problem=False)
    assert _drive(root, scripted).state == "succeeded"
    assert "notify" not in _steps(root)
    assert [name for name, _ in scripted.delivered] == ["read"]


def test_a_test_run_reads_live_and_simulates_writes(svc):
    from src.workflows.engine.runs import paths_report

    _, activation = _save(svc, BASIC)
    root = _root(activation, mode="test")
    scripted = _scripted()
    assert _drive(root, scripted).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["read"]
    notify = _steps(root)["notify"]
    assert notify["decision"]["simulated"] and notify["decision"]["receipt"]["label"] == "simulated"
    from src.repositories import workflow_engine_repo

    assert [i["contract_name"] for i in workflow_engine_repo().invocations_for_root(root)] == ["linear.read_comments"]
    from src.repositories import workflow_engine_repo as engine_repo

    tree = engine_repo().tree(root)
    report = paths_report(tree, {root: parse_definition_text(BASIC)}, list(_steps(root).values()), "test")
    assert report["simulated_writes"] == ["notify"] and report["not_exercised"] == []


def test_run_from_a_step_is_seeded_from_a_saved_run(svc):
    from src.workflows.engine.coordinator import rerun_key

    _, activation = _save(svc, BASIC)
    first = _root(activation)
    assert _drive(first, _scripted()).state == "succeeded"
    from src.workflows import service as workflow_service

    run, _ = workflow_service.start_seeded_test_run(
        user={"id": OWNER},
        activation_id=activation["id"],
        seed_run_id=first,
        trigger_key=rerun_key("assess", "one"),
    )
    scripted = Scripted(outputs={"assess": {"problem": False}})
    assert _drive(run["id"], scripted).state == "succeeded"
    steps = _steps(run["id"])
    assert steps["read"]["decision"]["seeded"] and steps["read"]["output"] == READ_OUT
    assert steps["assess"]["output"] == {"problem": False}
    assert [c for c in scripted.calls if c[0] != "run"] == []
    assert "notify" not in steps


def test_a_failed_attempt_is_an_attempt_of_the_same_step(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(steps={"assess": [StepFailed("model error", retryable=True)]})
    assert _drive(root, scripted).state == "succeeded"
    assess = _steps(root)["assess"]
    assert assess["attempts"] == 2 and assess["state"] == "succeeded"
    assert len([c for c in scripted.calls if c[:2] == ("run", "assess")]) == 2


def test_a_crash_after_the_send_never_resends_a_write(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(sends={"notify": [SimulatedCrash()]})
    with pytest.raises(SimulatedCrash):
        _tick(root, scripted)
    fresh = _scripted()
    result = _drive(root, fresh)
    assert result.state == "outcome_unknown" and _state(root) == "outcome_unknown"
    assert fresh.delivered == []
    assert _tick(root, fresh).state == "outcome_unknown"
    assert [c for c in fresh.calls if c[0] == "send"] == []


def test_a_commit_whose_reply_was_lost_does_not_send_again(svc):
    from src.repositories import workflow_dispatch_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    dispatcher = workflow_dispatch_repo()
    original = dispatcher.record_result
    scripted = _scripted()
    armed = {"on": False}
    send = scripted.send

    def arm(ctx, plan, attempt):
        armed["on"] = ctx.step_name == "notify"
        return send(ctx, plan, attempt)

    def lost_reply(*args, **kwargs):
        receipt = original(*args, **kwargs)
        if armed["on"]:
            raise SimulatedCrash()
        return receipt

    scripted.send = arm
    dispatcher.record_result = lost_reply
    first = Coordinator(
        fence=_fence(),
        executors=scripted_registry(scripted, ApprovingGate()),
        dispatcher=dispatcher,
        switch=lambda: True,
    )
    with pytest.raises(SimulatedCrash):
        first.tick(root)
    dispatcher.record_result = original
    assert [name for name, _ in scripted.delivered] == ["read", "notify"]
    assert _drive(root, scripted).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["read", "notify"]


def test_a_worker_with_an_expired_lease_cannot_write(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    stale = _fence()
    from src.repositories import workflow_engine_repo

    with workflow_engine_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET lease_expires_at = CURRENT_TIMESTAMP - interval '1 minute' WHERE id = :id"),
            {"id": stale.job_id},
        )
    with pytest.raises(LeaseLost):
        _tick(root, _scripted(), fence=stale)
    assert _state(root) == "queued" and _steps(root) == {}
    assert _drive(root, _scripted()).state == "succeeded"
    with pytest.raises(LeaseLost):
        workflow_engine_repo().ensure_step(root, root, "late", "", 0, 1, fence=stale)


def test_a_restart_mid_run_loses_and_repeats_nothing(svc):
    definition = """
workflow: fork-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - first: {agent: $bindings.reviewer, task: "a", output_schema: {ok: bool}}
  - both:
      fork:
        left: {agent: $bindings.reviewer, task: "l", output_schema: {ok: bool}}
        right: {agent: $bindings.reviewer, task: "r", output_schema: {ok: bool}}
  - last: {agent: $bindings.reviewer, task: "z", output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    ok = {"first": {"ok": True}, "left": {"ok": True}, "right": {"ok": True}, "last": {"ok": True}}
    crashing = Scripted(outputs=ok, steps={"right": [SimulatedCrash()]})
    with pytest.raises(SimulatedCrash):
        _tick(root, crashing)
    resumed = Scripted(outputs=ok)
    assert _drive(root, resumed).state == "succeeded"
    ran = [c[1] for c in resumed.calls if c[0] == "run"]
    assert ran == ["right", "last"]
    assert _steps(root)["both"]["output"] == {"left": {"ok": True}, "right": {"ok": True}}


def test_a_fork_joins_only_when_every_branch_succeeded(svc):
    definition = """
workflow: join-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - both:
      fork:
        left: {agent: $bindings.reviewer, task: "l", output_schema: {ok: bool}}
        right: {agent: $bindings.reviewer, task: "r", output_schema: {ok: bool}}
  - after: {agent: $bindings.reviewer, task: "z", output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    scripted = Scripted(outputs={"left": {"ok": True}, "after": {"ok": True}}, steps={"right": [StepFailed("no")]})
    assert _drive(root, scripted).state == "failed"
    assert "after" not in _steps(root)


def test_a_loop_is_bounded_by_its_list(svc):
    definition = """
workflow: loop-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - pick: {agent: $bindings.reviewer, task: "p", output_schema: {ids: [string]}}
  - each:
      for:
        in: $pick.output.ids
        max_iterations: 2
        do:
          - handle: {agent: $bindings.reviewer, task: "h", input: {id: $item}, output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    short = _root(activation)
    scripted = Scripted(outputs={"pick": {"ids": ["a", "b"]}, "handle": {"ok": True}})
    assert _drive(short, scripted).state == "succeeded"
    iterations = sorted(s["iteration"] for p, s in _steps(short).items() if p == "handle")
    assert len([c for c in scripted.calls if c[1] == "handle"]) == 2 and iterations
    long = _root(activation)
    too_many = Scripted(outputs={"pick": {"ids": ["a", "b", "c"]}, "handle": {"ok": True}})
    assert _drive(long, too_many).state == "failed"
    assert [c for c in too_many.calls if c[1] == "handle"] == []


def test_a_nested_workflow_runs_as_a_child_of_the_same_root(svc):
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
    from src.repositories import workflows_repo

    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-demo
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}", output_schema: {{inner: {{n: int}}}}}}
  - done: {{agent: $bindings.reviewer, task: "d", input: {{n: $sub.output.inner.n}}, output_schema: {{ok: bool}}}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    scripted = Scripted(outputs={"inner": {"n": 3}, "done": {"ok": True}})
    assert _drive(root, scripted).state == "succeeded"
    from src.repositories import workflow_engine_repo

    tree = workflow_engine_repo().tree(root)
    assert [r["depth"] for r in tree] == [0, 1] and {r["state"] for r in tree} == {"succeeded"}
    assert tree[1]["root_run_id"] == root


def test_a_nested_denial_keeps_its_reason_on_the_child_step_and_gives_the_parent_plain_text(svc):
    child_text = """
workflow: child-denied
goal: "g"
trigger: {manual: true}
bindings:
  channel: {slack_channel: "#alerts"}
do:
  - post: {call: slack.post_message, input: {channel: $bindings.channel, text: "t"}, approval: person}
"""
    child, _ = _save(svc, child_text)
    from src.repositories import workflow_runs_repo, workflows_repo

    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-denied
goal: "g"
trigger: {{manual: true}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    gate = ScriptedGate(states={"post": ApprovalState("denied", detail={"reason": "it quotes PRIVATE text"})})
    assert _drive(root, Scripted(), gate=gate).state == "rejected"
    error = workflow_runs_repo().get(root)["error"] or ""
    assert error and "PRIVATE" not in error
    steps = _steps(root)
    assert "PRIVATE" not in (steps["sub"]["decision"]["error"] or "")
    post = next(step for path, step in steps.items() if path.endswith("post"))
    assert "it quotes PRIVATE text" in post["decision"]["error"]


def test_cancel_stops_the_whole_tree_even_when_an_executor_cannot_cancel(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    waiting = _scripted(steps={"assess": [StepWaiting("agent_run", agent_run_id="ar1")]})
    assert not _tick(root, waiting).done
    assert _state(root) == "running"

    def broken_cancel(ctx):
        raise RuntimeError("cannot reach the agent")

    waiting.cancel = broken_cancel
    workflow_runs_repo().request_cancel(root)
    result = _tick(root, waiting)
    assert result.done and result.state == "cancelled" and _state(root) == "cancelled"
    assert _steps(root)["assess"]["state"] == "failed" and _steps(root)["assess"]["decision"]["cancelled"]
    from src.workflows.engine import runs as engine_runs

    console = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)["console"]
    finished = [a for a in console["activity"] if a["kind"] == "step_finished" and a["step_path"] == "assess"]
    assert [a["state"] for a in finished] == ["cancelled"]
    assert console["progress"]["counts"].get("failed") is None


def test_a_cancel_that_wins_the_lock_stops_the_claim(svc, pg_engine):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    dispatcher = workflow_dispatch_repo()
    original = dispatcher.claim_attempt
    at_claim, lock_held = threading.Event(), threading.Event()

    def gated(invocation_id, **kwargs):
        at_claim.set()
        lock_held.wait(20)
        return original(invocation_id, **kwargs)

    scripted = _scripted()
    outcome: list = []

    def run_tick():
        co = Coordinator(
            fence=_fence(),
            executors=scripted_registry(scripted, ApprovingGate()),
            dispatcher=dispatcher,
            switch=lambda: True,
        )
        try:
            outcome.append(co.tick(root))
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    dispatcher.claim_attempt = gated
    worker = threading.Thread(target=run_tick)
    worker.start()
    assert at_claim.wait(20)
    with workflow_engine_repo().engine.begin() as conn:
        lock_root(conn, root)
        lock_held.set()
        _wait_until_blocked(pg_engine, 1)
        conn.execute(
            sa.text("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE root_run_id = :r"),
            {"r": root},
        )
    worker.join(30)
    dispatcher.claim_attempt = original
    assert outcome and not isinstance(outcome[0], BaseException), outcome
    assert outcome[0].state == "cancelled" and _state(root) == "cancelled"
    assert scripted.delivered == []


def test_switching_workflows_off_mid_run_blocks_dispatch_and_keeps_cancel(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    flag = {"on": True}
    scripted = _scripted(steps={"assess": [StepWaiting("agent_run")]})
    clock = Clock()
    assert not _tick(root, scripted, clock=clock, switch=lambda: flag["on"]).done
    flag["on"] = False
    off = _tick(root, scripted, clock=clock, switch=lambda: flag["on"])
    assert not off.done and _state(root) == "blocked"
    assert [c for c in scripted.calls if c[0] == "send"] == [("send", "read", 1)]
    flag["on"] = True
    clock.advance_to(clock.now + timedelta(minutes=10))
    assert _tick(root, scripted, clock=clock, switch=lambda: flag["on"]).done
    assert _state(root) == "succeeded"
    other = _root(activation)
    flag["on"] = False
    assert not _tick(other, _scripted(), switch=lambda: flag["on"]).done
    workflow_runs_repo().request_cancel(other)
    assert _tick(other, _scripted(), switch=lambda: flag["on"]).state == "cancelled"


def test_an_ownership_handover_mid_run_stops_the_run(svc):
    from src.repositories import workflows_repo

    saved, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(steps={"assess": [StepWaiting("agent_run")]})
    assert not _tick(root, scripted).done
    with workflows_repo().engine.begin() as conn:
        workflows_repo().handover_in(conn, saved["artifact_id"], OTHER)
    result = _tick(root, scripted)
    assert result.state == "blocked" and _state(root) == "blocked"
    assert scripted.delivered == [("read", scripted.delivered[0][1])]


SLOW_STEP = """
workflow: deadline-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - slow: {agent: $bindings.reviewer, task: "s", budget: {minutes: 2}, output_schema: {ok: bool}}
"""


def test_a_step_blocked_until_its_time_budget_ran_out_says_what_blocked_it(svc):
    _, activation = _save(svc, SLOW_STEP)
    root = _root(activation)
    clock = Clock()
    reason = "agent-digest-changed"
    scripted = Scripted(denied={"slow": reason})
    assert not _tick(root, scripted, clock=clock).done
    assert _steps(root)["slow"]["state"] == "blocked"
    clock.advance_to(clock.now + timedelta(minutes=3))
    result = _tick(root, scripted, clock=clock)
    decision = _steps(root)["slow"]["decision"]
    assert result.state == "failed" and reason in decision["error"]
    assert decision["error_code"] == "blocked_too_long" and reason in _run_error(root)


def test_a_step_past_its_time_budget_fails(svc):
    _, activation = _save(svc, SLOW_STEP)
    root = _root(activation)
    clock = Clock()
    scripted = Scripted(steps={"slow": [StepWaiting("agent_run", agent_run_id="a1")]})
    assert not _tick(root, scripted, clock=clock).done
    clock.advance_to(clock.now + timedelta(minutes=3))
    result = _tick(root, scripted, clock=clock)
    assert result.state == "failed" and "time budget" in (_steps(root)["slow"]["decision"]["error"])
    assert scripted.cancelled == ["slow"]


def test_a_write_waits_for_its_approval_and_a_refusal_ends_the_run(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    gate = ScriptedGate()
    scripted = _scripted()
    waiting = _tick(root, scripted, gate=gate)
    assert not waiting.done and _state(root) == "waiting_for_approval"
    assert _steps(root)["notify"]["state"] == "waiting_for_approval"
    gate.states["notify"] = ApprovalState("denied")
    assert _tick(root, scripted, gate=gate).state == "rejected"
    assert _state(root) == "rejected" and scripted.delivered[-1][0] == "read"


def test_a_notified_event_is_not_notified_again(svc):
    definition = BASIC.replace(
        "approval: person", "approval: person\n                dedupe_by: $assess.output.ids"
    ).replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    _, activation = _save(svc, definition)
    scripted = Scripted(outputs={"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}})
    first = _root(activation)
    assert _drive(first, scripted).state == "succeeded"
    second = _root(activation)
    assert _drive(second, scripted).state == "succeeded"
    assert [name for name, _ in scripted.delivered].count("notify") == 1
    assert _steps(second)["notify"]["decision"]["deduped"]


def test_unstorable_outputs_are_refused_before_they_are_saved(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(steps={"assess": [StepDone(output={"problem": float("nan")})] * 2})
    assert _drive(root, scripted).state == "failed"
    assert _steps(root)["assess"]["state"] == "failed"


def test_a_scheduled_slot_starts_one_run(svc):
    from src.workflows.engine import jobs

    definition = BASIC.replace("trigger: {manual: true}", "trigger: {schedule: 'every 15m'}")
    _, activation = _save(svc, definition)
    soon = activation["activated_at"] + timedelta(minutes=16)
    assert jobs.latest_slot("every 15m", activation["activated_at"], activation["activated_at"]) is None
    slot = jobs.latest_slot("every 15m", activation["activated_at"], soon)
    assert slot == activation["activated_at"] + timedelta(minutes=15)
    from src.repositories import users_repo

    users_repo().update(id=activation["owner_user_id"], active=False)
    assert jobs.start_due_schedules(soon) == 0
    users_repo().update(id=activation["owner_user_id"], active=True)
    assert jobs.start_due_schedules(soon) == 1
    assert jobs.start_due_schedules(soon) == 0


def test_a_delay_schedule_counts_from_the_end_of_the_previous_run_and_runs_one_at_a_time(svc):
    from src.repositories import workflow_runs_repo
    from src.repositories.workflow_engine_pg import OpenRunExists
    from src.workflows.engine import jobs

    definition = BASIC.replace("trigger: {manual: true}", "trigger: {schedule: 'after 15m'}\nbudget: {minutes: 30}")
    _, activation = _save(svc, definition)
    manual = _root(activation)
    with pytest.raises(OpenRunExists):
        _root(activation)
    _root(activation, mode="test")
    assert jobs.start_due_schedules(activation["activated_at"] + timedelta(minutes=16)) == 0
    assert _drive(manual, _scripted()).state == "succeeded"
    ended = workflow_runs_repo().get(manual)["finished_at"]
    assert jobs.start_due_schedules(ended + timedelta(minutes=14)) == 0
    assert jobs.start_due_schedules(ended + timedelta(minutes=15)) == 1
    with pytest.raises(OpenRunExists):
        _root(activation)


def test_pruning_keeps_open_newest_and_unresolved_runs_and_every_run_keeps_its_audit_record(
    svc, pg_engine, monkeypatch
):
    import app.instance_config as instance_config
    from src.repositories import audit_repo, workflow_runs_repo, workflow_retention_pg
    from src.workflows.retention import prune_workflow_runs

    _, activation = _save(svc, BASIC)
    old, unresolved, newest = (_root(activation) for _ in range(3))
    for root in (old, unresolved, newest):
        assert _drive(root, _scripted()).state == "succeeded"
    open_run = _root(activation)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE workflow_runs SET finished_at = now() - interval '40 days' "
                "WHERE root_run_id = ANY(CAST(:ids AS VARCHAR[]))"
            ),
            {"ids": [old, unresolved]},
        )
        conn.execute(
            sa.text(
                "UPDATE workflow_step_runs SET decision = COALESCE(decision, '{}'::jsonb) || "
                "'{\"stop_unconfirmed\": true}'::jsonb WHERE run_id = :id"
            ),
            {"id": unresolved},
        )
    monkeypatch.setattr(workflow_retention_pg, "KEEP_NEWEST_PER_WORKFLOW", 1)
    monkeypatch.setattr(instance_config, "get_agent_workflows_works", lambda: True)
    monkeypatch.setattr(instance_config, "get_workflow_runs_retention_days", lambda: None)
    assert prune_workflow_runs()["pruned"] == 0
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("DELETE FROM audit_log WHERE action = 'workflow.run.finish' AND params ->> 'run_id' = :id"),
            {"id": old},
        )
    monkeypatch.setattr(instance_config, "get_workflow_runs_retention_days", lambda: 30)
    monkeypatch.setattr(instance_config, "get_audit_retention_days", lambda: 365)
    assert prune_workflow_runs()["pruned"] == 0
    monkeypatch.setattr(instance_config, "get_audit_retention_days", lambda: 7)
    assert prune_workflow_runs()["pruned"] == 1
    runs = workflow_runs_repo()
    assert runs.get(old) is None
    assert all(runs.get(r) is not None for r in (unresolved, newest, open_run))
    rows, _ = audit_repo().query(action="workflow.run.finish", limit=20)
    assert {
        json.loads(r["params"])["run_id"] if isinstance(r["params"], str) else r["params"]["run_id"] for r in rows
    } >= {unresolved, newest}


def test_the_job_handler_hands_the_wake_time_back_to_the_queue(svc):
    from app.worker.registry import ClaimContext, Deferred
    from src.workflows.engine.jobs import run_workflow_job

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    fence = _fence()
    handled = run_workflow_job({"root_run_id": root}, ClaimContext(job_id=fence.job_id, lease_token=fence.lease_token))
    assert isinstance(handled, (Deferred, dict))


def test_a_denied_authority_check_stops_the_write_before_the_claim(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(denied={"notify": "consent revoked"})
    result = _tick(root, scripted)
    assert not result.done and _state(root) == "blocked"
    assert [name for name, _ in scripted.delivered] == ["read"]
    from src.repositories import workflow_engine_repo

    reads = [
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "linear.read_comments"
    ]
    assert reads[0]["credential_subject_user_id"] == OWNER


def test_authority_that_cannot_be_asked_blocks_instead_of_allowing(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    scripted.authorize = None
    assert not _tick(root, scripted).done
    assert _state(root) == "blocked" and scripted.delivered == []


def test_a_tick_that_raises_fails_the_run(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)

    def unreadable():
        raise RuntimeError("the switch could not be read")

    result = _tick(root, _scripted(), switch=unreadable)
    assert result.done and result.state == "failed" and _state(root) == "failed"
    assert "RuntimeError" in _run_error(root)


def test_a_time_budget_beyond_the_calendar_sets_no_deadline(svc):
    text = BASIC.replace("trigger: {manual: true}", "trigger: {manual: true}\nbudget: {minutes: 5000000000}")
    text = text.replace('task: "judge"', 'task: "judge"\n      budget: {minutes: 5000000000}')
    _, activation = _save(svc, text)
    root = _root(activation)
    assert _drive(root, _scripted(problem=False)).state == "succeeded"


def _run_error(root: str) -> str:
    from src.repositories import workflow_runs_repo

    return workflow_runs_repo().get(root)["error"] or ""


def test_a_blocked_action_blocks_the_step_instead_of_failing_it(svc):
    from src.workflows.engine.executors import ActionBlocked

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    plan = scripted.plan

    def plan_or_block(ctx):
        if ctx.step_name == "notify":
            raise ActionBlocked("the Slack connection is not signed in")
        return plan(ctx)

    scripted.plan = plan_or_block
    assert not _tick(root, scripted).done
    assert _state(root) == "blocked" and "not signed in" in _run_error(root)


def test_a_run_waiting_for_an_approval_resumes_when_ticked_again(svc):
    from src.repositories import workflow_engine_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    assert workflow_engine_repo().set_run_state(root, root, ("queued",), "waiting_for_approval")
    assert _tick(root, _scripted()).state == "succeeded"
    assert _state(root) == "succeeded"


def test_a_cancel_that_arrives_while_an_agent_works_wins(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    run = scripted.run

    def run_then_cancel(ctx):
        workflow_runs_repo().request_cancel(root)
        return run(ctx)

    scripted.run = run_then_cancel
    result = _tick(root, scripted)
    assert result.state == "cancelled" and _state(root) == "cancelled"
    assert [name for name, _ in scripted.delivered] == ["read"]
    assert _steps(root)["assess"]["state"] == "failed"


def test_cancel_cleanup_resumes_after_a_crash_and_keeps_unconfirmed_reservations_counted(svc):
    from decimal import Decimal

    from src.repositories import workflow_budget_repo, workflow_engine_repo, workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    waiting = _scripted(steps={"assess": [StepWaiting("agent_run", agent_run_id="a1")]})
    assert not _tick(root, waiting).done
    reservation = workflow_budget_repo().reserve(
        root_run_id=root, run_id=root, invocation_id=None, kind="model_call", bound_usd=Decimal(1)
    )
    workflow_runs_repo().request_cancel(root)

    def crash(ctx):
        raise SimulatedCrash()

    waiting.cancel = crash
    with pytest.raises(SimulatedCrash):
        _tick(root, waiting)
    assert _state(root) not in ("cancelled", "succeeded", "failed")

    def refuse(ctx):
        raise RuntimeError("cannot reach the agent")

    waiting.cancel = refuse
    assert _tick(root, waiting).state == "cancelled"
    assert workflow_engine_repo().reservation_state(reservation) == "unknown"
    assert workflow_budget_repo().committed(root) == Decimal(1)


def test_a_failed_run_stops_the_executors_of_its_other_open_steps(svc):
    definition = """
workflow: stop-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - both:
      fork:
        wait: {agent: $bindings.reviewer, task: "s", output_schema: {ok: bool}}
        zbad: {agent: $bindings.reviewer, task: "b", output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    scripted = Scripted(steps={"wait": [StepWaiting("agent_run", agent_run_id="a1")], "zbad": [StepFailed("no")]})
    assert _tick(root, scripted).state == "failed"
    assert scripted.cancelled == ["wait"]


def test_a_test_run_never_returns_or_kicks_a_live_run(svc):
    from src.workflows.engine import runs as engine_runs

    saved, _ = _save(svc, BASIC)
    live = engine_runs.start_run(caller_user_id=OWNER, artifact_id=saved["artifact_id"], idempotency_key="k")
    test = engine_runs.start_test_run(
        user={"id": OWNER}, caller_user_id=OWNER, artifact_id=saved["artifact_id"], idempotency_key="k"
    )
    assert live["id"] != test["id"] and test["mode"] == "test" and live["mode"] == "live"


def test_a_call_waiting_for_approval_still_has_a_deadline(svc):
    text = BASIC.replace("trigger: {manual: true}", "trigger: {manual: true}\nbudget: {minutes: 1}")
    _, activation = _save(svc, text)
    root = _root(activation)
    clock = Clock()
    scripted = _scripted()
    assert not _tick(root, scripted, clock=clock, gate=ScriptedGate()).done
    clock.advance_to(clock.now + timedelta(minutes=2))
    result = _tick(root, scripted, clock=clock, gate=ScriptedGate())
    assert result.state == "failed" and _state(root) == "failed"


def test_two_runs_cannot_both_send_the_same_event(svc):
    definition = BASIC.replace(
        "approval: person", "approval: person\n                dedupe_by: $assess.output.ids"
    ).replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    _, activation = _save(svc, definition)
    outputs = {"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}}
    first, second = _root(activation), _root(activation)
    crashing = Scripted(outputs=outputs, sends={"notify": [SimulatedCrash()]})
    with pytest.raises(SimulatedCrash):
        _tick(first, crashing)
    other = Scripted(outputs=outputs)
    waiting = _tick(second, other)
    assert not waiting.done and "notify" not in [name for name, _ in other.delivered]
    assert _drive(first, Scripted(outputs=outputs)).state == "outcome_unknown"
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    unknown = next(
        i for i in workflow_engine_repo().invocations_for_root(first) if i["contract_name"] == "slack.post_message"
    )
    workflow_dispatch_repo().reconcile(
        unknown["receipts"][0]["id"], "reconciled_accepted", actor_user_id=OWNER, note="seen in Slack"
    )
    assert _drive(second, other).state == "succeeded"
    assert "notify" not in [name for name, _ in other.delivered]
    assert _steps(second)["notify"]["decision"]["deduped"]


TWO_KEYED_WRITES = (
    BASIC.replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    .replace("approval: person", "approval: person\n                dedupe_by: $assess.output.ids")
    .replace(
        "        - default: end",
        "            - escalate:\n"
        "                call: slack.post_message\n"
        '                input: {channel: $bindings.channel, text: "escalated"}\n'
        "                approval: person\n"
        "                dedupe_by: $assess.output.ids\n"
        "        - default: end",
    )
)


def _writes(scripted: Scripted) -> list[str]:
    return [name for name, _ in scripted.delivered if name in ("notify", "escalate")]


def test_each_step_sends_its_key_once_across_a_rerun(svc):
    _, activation = _save(svc, TWO_KEYED_WRITES)
    outputs = {"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}}
    first = Scripted(outputs=outputs, sends={"escalate": [SendResult("rejected", error="down", permanent=True)]})
    assert _drive(_root(activation), first).state == "failed"
    rerun = Scripted(outputs=outputs)
    root = _root(activation)
    assert _drive(root, rerun).state == "succeeded"
    assert _writes(first) + _writes(rerun) == ["notify", "escalate"]
    assert _steps(root)["notify"]["decision"]["deduped"]


def _shared_key_row(pg_engine, artifact_id: str, revision: str, holder: str | None) -> None:
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO workflow_event_revisions (artifact_id, source, event_key, revision, first_run_id, "
                "notified_at) VALUES (:a, 'workflow', 'c1', :r, :h, "
                "CASE WHEN CAST(:n AS BOOLEAN) THEN CURRENT_TIMESTAMP END)"
            ),
            {"a": artifact_id, "r": revision, "h": holder, "n": revision == ""},
        )


def test_a_key_stored_for_the_whole_workflow_still_stops_every_step(svc, pg_engine):
    saved, activation = _save(svc, TWO_KEYED_WRITES)
    _shared_key_row(pg_engine, saved["artifact_id"], "", None)
    scripted = Scripted(outputs={"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}})
    root = _root(activation)
    assert _drive(root, scripted).state == "succeeded"
    assert _writes(scripted) == []
    assert _steps(root)["notify"]["decision"]["deduped"] and _steps(root)["escalate"]["decision"]["deduped"]


def test_a_claim_held_for_the_whole_workflow_makes_the_step_wait(svc, pg_engine):
    saved, activation = _save(svc, TWO_KEYED_WRITES)
    _shared_key_row(pg_engine, saved["artifact_id"], "pending", "wfi_claimed_before")
    scripted = Scripted(outputs={"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}})
    root = _root(activation)
    waiting = _tick(root, scripted)
    assert not waiting.done and _writes(scripted) == []


def test_an_unkeyed_write_lost_between_claim_and_send_asks_for_a_person(svc):
    from src.repositories import workflow_dispatch_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    dispatcher = workflow_dispatch_repo()
    original = dispatcher.mark_sent
    scripted = _scripted()

    def lost(*args, **kwargs):
        if scripted.delivered and scripted.delivered[-1][0] == "read":
            raise SimulatedCrash()
        return original(*args, **kwargs)

    dispatcher.mark_sent = lost
    first = Coordinator(
        fence=_fence(),
        executors=scripted_registry(scripted, ApprovingGate()),
        dispatcher=dispatcher,
        switch=lambda: True,
    )
    with pytest.raises(SimulatedCrash):
        first.tick(root)
    dispatcher.mark_sent = original
    resumed = _scripted()
    result = _tick(root, resumed)
    assert result.state == "outcome_unknown"
    from src.repositories import workflow_engine_repo

    notify = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )
    assert "not sent" in (notify["attempts"][0]["error"] or "")
    assert resumed.delivered == []


def test_a_test_run_that_never_reaches_its_start_step_fails(svc):
    from src.workflows import service as workflow_service
    from src.workflows.engine.coordinator import rerun_key

    _, activation = _save(svc, BASIC)
    first = _root(activation)
    assert _drive(first, _scripted(problem=False)).state == "succeeded"
    run, _ = workflow_service.start_seeded_test_run(
        user={"id": OWNER}, activation_id=activation["id"], seed_run_id=first, trigger_key=rerun_key("notify", "x")
    )
    assert _drive(run["id"], Scripted()).state == "failed"


def test_an_ended_loop_body_finishes_the_loop(svc):
    definition = """
workflow: end-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - pick: {agent: $bindings.reviewer, task: "p", output_schema: {ids: [string]}}
  - each:
      for:
        in: $pick.output.ids
        max_iterations: 3
        do:
          - gate:
              switch:
                - default: end
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    assert _drive(root, Scripted(outputs={"pick": {"ids": ["a"]}})).state == "succeeded"
    assert _steps(root)["each"]["finished_at"] is not None


def test_every_open_run_is_found_even_across_pages(svc):
    from src.repositories import workflow_engine_repo

    _, activation = _save(svc, BASIC)
    roots = {_root(activation) for _ in range(3)}
    assert set(workflow_engine_repo().open_roots(page=2)) == roots


def test_a_schedule_never_overlaps_its_own_open_run(svc):
    from src.workflows.engine import jobs

    definition = BASIC.replace("trigger: {manual: true}", "trigger: {schedule: 'every 15m'}")
    _, activation = _save(svc, definition)
    first_slot = activation["activated_at"] + timedelta(minutes=16)
    assert jobs.start_due_schedules(first_slot) == 1
    assert jobs.start_due_schedules(first_slot + timedelta(minutes=15)) == 0
    assert jobs.start_due_schedules(first_slot + timedelta(minutes=16)) == 0
    from src.repositories import workflow_activations_repo

    skipped = workflow_activations_repo().get(activation["id"])
    assert skipped["skipped_slots"] == 1 and skipped["skipped_slot_reason"] == "open_run"


def test_inspect_and_cancel_never_trust_a_read_only_agent(svc, monkeypatch):
    from app.auth.session_principal import AgentPrincipal
    from src.workflows.engine import runs as engine_runs

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    principal = object.__new__(AgentPrincipal)
    monkeypatch.setattr(engine_runs, "_level", lambda user, artifact_id: "read")
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.inspect_run(user=principal, caller_user_id=OWNER, run_id=root)
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.cancel_run(user=principal, caller_user_id=OWNER, run_id=root)


def test_each_step_names_its_agent_text_fields_from_its_own_runs_definition(svc):
    from src.repositories import workflows_repo
    from src.workflows.engine import runs as engine_runs

    child_text = """
workflow: text-child
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - draft: {agent: $bindings.reviewer, task: "i", output_schema: {page: any, n: int}}
"""
    child, _ = _save(svc, child_text)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: text-parent
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
  - draft: {{agent: $bindings.reviewer, task: "d", output_schema: {{page: string, n: int}}}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    assert _drive(root, Scripted(outputs={"draft": {"page": "# Brief\n\n- one", "n": 2}})).state == "succeeded"
    shown = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)
    fields = {(s["run_id"] == root, s["step_path"]): s["agent_text_fields"] for s in shown["steps"]}
    assert fields == {(True, "sub"): None, (True, "draft"): ["page"], (False, "draft"): []}


def test_a_whole_tree_inspection_needs_editor_rights_on_every_workflow_in_it(svc, monkeypatch):
    from src.repositories import workflows_repo
    from src.workflows.engine import runs as engine_runs

    child_text = """
workflow: tree-child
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
workflow: tree-parent
goal: "g"
trigger: {{manual: true}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    assert _drive(root, Scripted(outputs={"inner": {"n": 1}})).state == "succeeded"
    monkeypatch.setattr(
        engine_runs, "_level", lambda user, artifact_id: "read" if artifact_id == child["artifact_id"] else "manage"
    )
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)


def test_event_claims_belong_to_one_invocation_and_overlaps_never_send_twice(svc):
    from src.repositories import workflow_engine_repo
    from src.repositories.workflow_engine_pg import (
        EventsBusy,
        EventsPartial,
        claim_events_in,
        settle_pending_in,
    )

    saved, _ = _save(svc, BASIC)
    artifact = saved["artifact_id"]
    engine = workflow_engine_repo().engine
    with engine.begin() as conn:
        assert claim_events_in(conn, artifact, "workflow", ["a", "b"], "inv1") == ["a", "b"]
    with pytest.raises(EventsBusy), engine.begin() as conn:
        claim_events_in(conn, artifact, "workflow", ["b", "c"], "inv2")
    with engine.begin() as conn:
        assert claim_events_in(conn, artifact, "workflow", ["c"], "inv2") == ["c"]
        settle_pending_in(conn, "inv2", False)
        settle_pending_in(conn, "inv1", True)
    with pytest.raises(EventsPartial), engine.begin() as conn:
        claim_events_in(conn, artifact, "workflow", ["b", "c"], "inv3")
    assert workflow_engine_repo().event_status(artifact, "workflow", "b", "")["notified"]
    assert not workflow_engine_repo().event_status(artifact, "workflow", "c", "")["notified"]


def test_live_and_test_runs_never_share_an_idempotency_key(svc):
    from src.workflows.engine import runs as engine_runs

    saved, _ = _save(svc, BASIC)
    live = engine_runs.start_run(caller_user_id=OWNER, artifact_id=saved["artifact_id"], idempotency_key="test:k")
    test = engine_runs.start_test_run(
        user={"id": OWNER}, caller_user_id=OWNER, artifact_id=saved["artifact_id"], idempotency_key="k"
    )
    assert test["mode"] == "test" and live["id"] != test["id"]


def test_a_timed_out_agent_that_cannot_be_stopped_keeps_its_reservation_counted(svc):
    from decimal import Decimal

    from src.repositories import workflow_budget_repo, workflow_engine_repo

    definition = """
workflow: stop-unconfirmed
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - slow: {agent: $bindings.reviewer, task: "s", budget: {minutes: 1}, output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    clock = Clock()
    scripted = Scripted(steps={"slow": [StepWaiting("agent_run", agent_run_id="a1")]})
    assert not _tick(root, scripted, clock=clock).done
    reservation = workflow_budget_repo().reserve(
        root_run_id=root, run_id=root, invocation_id=None, kind="model_call", bound_usd=Decimal(2)
    )

    def refuse(ctx):
        raise RuntimeError("unreachable")

    scripted.cancel = refuse
    clock.advance_to(clock.now + timedelta(minutes=2))
    assert _tick(root, scripted, clock=clock).state == "failed"
    assert workflow_engine_repo().reservation_state(reservation) == "unknown"


def test_cancel_resolves_an_attempt_left_in_flight_before_ending_the_run(svc):
    from src.repositories import workflow_engine_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    crashing = _scripted(sends={"notify": [SimulatedCrash()]})
    with pytest.raises(SimulatedCrash):
        _tick(root, crashing)
    with workflow_engine_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE root_run_id = :r"),
            {"r": root},
        )
    assert _tick(root, _scripted()).state == "cancelled"
    invocations = workflow_engine_repo().invocations_for_root(root)
    notify = next(i for i in invocations if i["contract_name"] == "slack.post_message")
    assert [r["state"] for r in notify["receipts"]] == ["unknown"]
    assert workflow_engine_repo().inflight_attempts(root) == []


def test_an_agent_that_finishes_after_workflows_were_switched_off_does_not_complete_its_step(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    flag = {"on": True}
    scripted = _scripted()
    run = scripted.run

    def run_then_switch_off(ctx):
        outcome = run(ctx)
        if ctx.step_name == "assess":
            flag["on"] = False
        return outcome

    scripted.run = run_then_switch_off
    result = _tick(root, scripted, switch=lambda: flag["on"])
    assert not result.done and _state(root) == "blocked"
    assert _steps(root)["assess"]["finished_at"] is None
    assert [name for name, _ in scripted.delivered] == ["read"]


def test_a_send_blocked_before_sending_does_not_use_up_the_attempt(svc):
    from src.workflows.engine.executors import ActionBlocked

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    clock = Clock()
    scripted = _scripted(sends={"notify": [ActionBlocked("the Slack connection is not signed in")]})
    assert not _tick(root, scripted, clock=clock).done
    assert _state(root) == "blocked" and scripted.delivered[-1][0] == "read"
    clock.advance_to(clock.now + timedelta(minutes=5))
    assert _tick(root, scripted, clock=clock).state == "succeeded"
    assert [name for name, _ in scripted.delivered] == ["read", "notify"]


def test_claiming_an_event_waits_for_a_settlement_in_progress(svc, pg_engine):
    from src.repositories import workflow_engine_repo
    from src.repositories.workflow_engine_pg import AlreadyNotified, claim_events_in, settle_pending_in

    saved, _ = _save(svc, BASIC)
    artifact = saved["artifact_id"]
    engine = workflow_engine_repo().engine
    outcome: list = []

    def second_claim():
        try:
            with engine.begin() as conn:
                outcome.append(claim_events_in(conn, artifact, "workflow", ["e1"], "inv2"))
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    with engine.begin() as conn:
        claim_events_in(conn, artifact, "workflow", ["e1"], "inv1")
        worker = threading.Thread(target=second_claim)
        worker.start()
        _wait_until_blocked(pg_engine, 1)
        settle_pending_in(conn, "inv1", True)
    worker.join(30)
    assert len(outcome) == 1 and isinstance(outcome[0], AlreadyNotified)


def test_reconciling_an_unknown_send_settles_its_event_claims_even_after_cancel(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo
    from src.repositories.workflow_engine_pg import claim_events_in

    definition = BASIC.replace(
        "approval: person", "approval: person\n                dedupe_by: $assess.output.ids"
    ).replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    saved, activation = _save(svc, definition)
    outputs = {"read": READ_OUT, "assess": {"problem": True, "ids": ["c1"]}}
    root = _root(activation)
    with pytest.raises(SimulatedCrash):
        _tick(root, Scripted(outputs=outputs, sends={"notify": [SimulatedCrash()]}))
    with workflow_engine_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_runs SET cancel_requested_at = CURRENT_TIMESTAMP WHERE root_run_id = :r"),
            {"r": root},
        )
    assert _tick(root, Scripted(outputs=outputs)).state == "cancelled"
    notify = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )
    workflow_dispatch_repo().reconcile(
        notify["receipts"][0]["id"], "reconciled_not_sent", actor_user_id=OWNER, note="checked"
    )
    with workflow_engine_repo().engine.begin() as conn:
        assert claim_events_in(conn, saved["artifact_id"], "workflow", ["c1"], "later") == ["c1"]


def test_a_blocked_send_gives_the_step_its_attempt_back_and_the_executor_sees_the_subject(svc):
    from src.workflows.engine.executors import ActionBlocked

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    clock = Clock()
    scripted = _scripted(sends={"notify": [ActionBlocked("not signed in")]})
    assert not _tick(root, scripted, clock=clock).done
    assert _steps(root)["notify"]["attempts"] == 0
    clock.advance_to(clock.now + timedelta(minutes=5))
    assert _tick(root, scripted, clock=clock).state == "succeeded"
    assert scripted.subjects[-1] == OWNER


def test_an_agent_handle_is_kept_when_the_late_guard_stops_the_step(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    flag = {"on": True}
    scripted = _scripted(steps={"assess": [StepWaiting("agent_run", agent_run_id="agent-9")]})
    run = scripted.run

    def run_then_switch_off(ctx):
        outcome = run(ctx)
        flag["on"] = False
        return outcome

    scripted.run = run_then_switch_off
    assert not _tick(root, scripted, switch=lambda: flag["on"]).done
    assert _steps(root)["assess"]["agent_run_id"] == "agent-9"


def test_a_later_verdict_naming_another_credential_subject_blocks_the_send(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    scripted.subject_queue["notify"] = [OWNER, OTHER]
    assert not _tick(root, scripted).done
    assert _state(root) == "blocked" and "another credential subject" in _run_error(root)
    assert [name for name, _ in scripted.delivered] == ["read"]
    assert _tick(root, scripted).state in ("succeeded", "blocked")


CHILD_TEXT = """
workflow: pause-child
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
"""


def _parent_of_child(svc):
    from src.repositories import workflows_repo

    child, child_activation = _save(svc, CHILD_TEXT)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    text = f"""
workflow: pause-parent
goal: "g"
trigger: {{manual: true}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
"""
    parent, activation = _save(svc, text)
    return parent, activation, child_activation


def test_pausing_the_root_stops_a_child_agent_before_it_starts(svc):
    from src.repositories import workflow_runs_repo, workflows_repo

    parent, activation, _ = _parent_of_child(svc)
    root = _root(activation)
    runs = workflow_runs_repo()
    real = runs.create_child_run

    def create_then_pause(**kwargs):
        created = real(**kwargs)
        workflows_repo().pause(parent["artifact_id"], "owner_request")
        return created

    runs.create_child_run = create_then_pause
    scripted = Scripted(outputs={"inner": {"n": 1}})
    co = Coordinator(fence=_fence(), executors=scripted_registry(scripted), runs=runs, switch=lambda: True)
    result = co.tick(root)
    runs.create_child_run = real
    assert not result.done and _state(root) == "blocked"
    assert [c for c in scripted.calls if c[:2] == ("run", "inner")] == []


def test_a_child_run_cannot_be_created_under_a_paused_parent(svc):
    from src.repositories import workflow_runs_repo, workflows_repo

    parent, activation, child_activation = _parent_of_child(svc)
    root = _root(activation)
    workflows_repo().pause(parent["artifact_id"], "owner_request")
    with pytest.raises(E.WorkflowPaused):
        workflow_runs_repo().create_child_run(
            parent_run_id=root, parent_invocation_key="sub#0", activation_id=child_activation["id"]
        )


def test_the_engine_runs_the_real_claim_check_inside_the_claim_transaction(svc, real_claim_check):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()
    assert not _tick(root, scripted).done
    assert _state(root) == "blocked" and "not authorized" in _run_error(root)
    assert scripted.delivered == []
    assert _steps(root)["read"]["attempts"] == 0
    assert real_claim_check and real_claim_check[0][0] == "linear.read_comments"
    from src.repositories import workflow_engine_repo

    invocation = workflow_engine_repo().invocations_for_root(root)[0]
    assert invocation["attempts"] == [] and invocation["state"] == "planned"


def test_a_write_reconciled_as_accepted_keeps_the_output_the_next_step_reads(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    definition = BASIC.replace(
        "                approval: person\n        - default: end",
        '                approval: person\n            - after: {agent: $bindings.reviewer, task: "z", input: {n: $notify.output.n}, output_schema: {ok: bool}}\n        - default: end',
    )
    _, activation = _save(svc, definition)
    root = _root(activation)
    seen: list = []
    scripted = Scripted(
        outputs={"read": READ_OUT, "assess": {"problem": True}, "after": {"ok": True}},
        sends={"notify": [SendResult("unknown", output={"n": 3}, error="timeout")]},
    )
    run = scripted.run

    def spy(ctx):
        if ctx.step_name == "after":
            seen.append(ctx.resolved["input"])
        return run(ctx)

    scripted.run = spy
    assert _tick(root, scripted).state == "outcome_unknown"
    notify = next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )
    workflow_dispatch_repo().reconcile(
        notify["receipts"][0]["id"], "reconciled_accepted", actor_user_id=OWNER, note="seen in Slack"
    )
    assert _tick(root, scripted).state == "succeeded"
    assert _steps(root)["notify"]["output"]["n"] == 3
    assert seen == [{"n": 3}]


def test_the_latest_missed_cron_slot_is_found_after_a_long_outage():
    from src.workflows.engine import jobs

    activated = datetime(2026, 10, 10, 8, 0, tzinfo=UTC)
    now = datetime(2026, 10, 30, 12, 0, tzinfo=UTC)
    assert jobs.latest_slot("cron 0 9 * * 1", activated, now) == datetime(2026, 10, 26, 9, 0, tzinfo=UTC)
    assert jobs.latest_slot("cron 0 9 * * 1", datetime(2026, 10, 28, 8, 0, tzinfo=UTC), now) is None


def test_the_person_who_started_a_run_may_inspect_it_with_reader_rights(svc, monkeypatch):
    from src.repositories import workflow_runs_repo
    from src.workflows.engine import runs as engine_runs

    _, activation = _save(svc, BASIC)
    run, _created = workflow_runs_repo().create_root_run(
        activation_id=activation["id"], initiator_user_id=OTHER, trigger_kind="manual", trigger_key=None
    )
    monkeypatch.setattr(engine_runs, "_level", lambda user, artifact_id: "read")
    assert engine_runs.inspect_run(user={"id": OTHER}, caller_user_id=OTHER, run_id=run["id"])["run"]["id"] == run["id"]
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.inspect_run(user={"id": "someone-else"}, caller_user_id="someone-else", run_id=run["id"])


def test_paths_are_reported_per_workflow_when_step_names_collide(svc):
    from src.repositories import workflows_repo
    from src.workflows.engine import runs as engine_runs

    child, _ = _save(svc, CHILD_TEXT)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    text = f"""
workflow: collide-parent
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
  - gate:
      switch:
        - when: false
          do:
            - inner: {{agent: $bindings.reviewer, task: "p", output_schema: {{ok: bool}}}}
        - default: end
"""
    _, activation = _save(svc, text)
    root = _root(activation)
    assert _drive(root, Scripted(outputs={"inner": {"n": 1}})).state == "succeeded"
    paths = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)["paths"]
    assert "inner" in paths["not_exercised"]
    assert f"{child['artifact_id']}:inner" in paths["exercised"]


def test_a_dedupe_step_reports_new_and_unchanged_keys_only(svc):
    definition = BASIC.replace(
        "  - route:",
        "  - seen: {by: $assess.output.ids, scope: workflow}\n  - route:",
    ).replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    _, activation = _save(svc, definition)
    outputs = {"read": READ_OUT, "assess": {"problem": False, "ids": ["c1"]}}
    first, second = _root(activation), _root(activation)
    assert _drive(first, Scripted(outputs=outputs)).state == "succeeded"
    assert _drive(second, Scripted(outputs=outputs)).state == "succeeded"
    assert _steps(first)["seen"]["output"] == {"keys": ["c1"], "new": ["c1"], "unchanged": []}
    assert _steps(second)["seen"]["output"] == {"keys": ["c1"], "new": [], "unchanged": ["c1"]}


def test_a_replay_sees_events_as_new_after_a_live_run_saw_them_and_a_revoked_initiator_stops_it(svc):
    from src.workflows import service as workflow_service

    definition = BASIC.replace(
        "  - route:",
        "  - seen: {by: $assess.output.ids, scope: workflow}\n"
        "  - seen_again: {by: $assess.output.ids, scope: workflow}\n"
        "  - reread: {call: linear.read_comments, input: {project: $bindings.project}, "
        "output_schema: {comments: [{id: string, text: string}]}, dedupe_by: $assess.output.ids}\n  - route:",
    ).replace("output_schema: {problem: bool}", "output_schema: {problem: bool, ids: [string]}")
    saved, activation = _save(svc, definition)
    outputs = {"read": READ_OUT, "reread": READ_OUT, "assess": {"problem": False, "ids": ["c1"]}}
    live = _root(activation)
    assert _drive(live, Scripted(outputs=outputs)).state == "succeeded"
    again = _root(activation)
    assert _drive(again, Scripted(outputs=outputs)).state == "succeeded"
    assert _steps(again)["reread"]["decision"]["deduped"]

    replay, _ = workflow_service.start_replay_test_run(
        user={"id": OWNER},
        activation_id=activation["id"],
        source_run_id=live,
        trigger_key="replay:live:1",
        budget_cap_usd=None,
        expected_activation_id=activation["id"],
    )
    replay_script = Scripted(outputs=outputs)
    assert _drive(replay["id"], replay_script).state == "succeeded"
    steps = _steps(replay["id"])
    assert steps["seen"]["output"] == {"keys": ["c1"], "new": ["c1"], "unchanged": []}
    assert steps["seen_again"]["output"] == {"keys": ["c1"], "new": [], "unchanged": ["c1"]}
    assert not steps["reread"]["decision"].get("deduped")
    assert "reread" in [name for name, _ in replay_script.delivered]

    from src.workflows.engine.coordinator import rerun_key

    seeded, _ = workflow_service.start_seeded_test_run(
        user={"id": OWNER},
        activation_id=activation["id"],
        seed_run_id=replay["id"],
        trigger_key=rerun_key("seen_again", "one"),
    )
    assert _drive(seeded["id"], Scripted(outputs=outputs)).state == "succeeded"
    assert _steps(seeded["id"])["seen_again"]["output"] == {"keys": ["c1"], "new": [], "unchanged": ["c1"]}

    co = Coordinator(fence=_fence(), executors=scripted_registry(Scripted(), None), switch=lambda: True)
    detached = {
        "seeded_from_run_id": None,
        "replayed_from_run_id": None,
        "trigger_kind": "replay",
        "initiator_user_id": OTHER,
        "artifact_id": saved["artifact_id"],
    }
    assert co.access_problem(detached) is not None
    assert co.access_problem({**detached, "trigger_kind": "manual"}) is None


def test_a_nested_workflow_in_a_replay_has_its_own_event_ledger_and_the_replayed_event_time(svc):
    from src.repositories import workflows_repo
    from src.workflows import service as workflow_service

    child_text = """
workflow: child-ledger
goal: "g"
trigger: {manual: true}
do:
  - cseen: {by: $run.input.ids, scope: workflow}
  - cstart: {by: $run.started_at, scope: workflow}
"""
    child, _ = _save(svc, child_text)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-ledger
goal: "g"
trigger: {{manual: true}}
do:
  - pseen: {{by: $run.input.ids, scope: workflow}}
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}", input: {{ids: ["T-1"]}}}}
"""
    _, activation = _save(svc, parent_text)
    source = _root(activation)
    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO workflow_run_inputs (run_id, input) VALUES (:id, CAST(:v AS jsonb))"),
            {"id": source, "v": '{"ids": ["T-1"]}'},
        )
    replay, _ = workflow_service.start_replay_test_run(
        user={"id": OWNER},
        activation_id=activation["id"],
        source_run_id=source,
        trigger_key="replay:nested:1",
        budget_cap_usd=None,
        expected_activation_id=activation["id"],
    )
    assert _drive(replay["id"], Scripted()).state == "succeeded"
    steps = _steps(replay["id"])
    assert steps["pseen"]["output"]["new"] == ["T-1"]
    assert steps["cseen"]["output"] == {"keys": ["T-1"], "new": ["T-1"], "unchanged": []}
    assert steps["cstart"]["output"]["keys"] == [replay["replay_context"]["started_at"]]


def test_a_retained_output_never_crosses_to_a_later_attempt(svc):
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    doc, _ = _save(svc, BASIC, activate=False)
    text = f"""
workflow: keyed-demo
goal: "g"
trigger: {{manual: true}}
bindings:
  doc: {{artifact: "{doc["artifact_id"]}"}}
  reviewer: {{agent: reviewer}}
do:
  - write: {{call: artifact.update, input: {{artifact: $bindings.doc, markdown: "hello"}}, approval: none}}
  - after: {{agent: $bindings.reviewer, task: "z", input: {{v: $write.output.v}}, output_schema: {{ok: bool}}}}
"""
    _, activation = _save(svc, text)
    root = _root(activation)
    seen: list = []
    first = Scripted(
        outputs={"after": {"ok": True}}, sends={"write": [SendResult("unknown", output={"v": 1}, error="timeout")]}
    )
    run = first.run

    def spy(ctx):
        if ctx.step_name == "after":
            seen.append(ctx.resolved["input"])
        return run(ctx)

    first.run = spy
    assert _tick(root, first).state == "outcome_unknown"

    def receipts():
        invocation = next(
            i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "artifact.update"
        )
        return invocation["receipts"]

    workflow_dispatch_repo().reconcile(receipts()[0]["id"], "reconciled_not_sent", actor_user_id=OWNER, note="no")
    crashing = Scripted(outputs={"after": {"ok": True}}, sends={"write": [SimulatedCrash()]})
    with pytest.raises(SimulatedCrash):
        _tick(root, crashing)
    resumed = Scripted(outputs={"after": {"ok": True}})
    resumed.run = spy
    assert _tick(root, resumed).state == "outcome_unknown"
    workflow_dispatch_repo().reconcile(receipts()[1]["id"], "reconciled_accepted", actor_user_id=OWNER, note="yes")
    assert _tick(root, resumed).state == "succeeded"
    assert _steps(root)["write"]["output"] == {}
    assert seen == [{"v": None}]


def test_a_former_owner_of_a_scheduled_run_is_not_the_initiator(svc, monkeypatch):
    from src.repositories import workflow_runs_repo
    from src.workflows.engine import runs as engine_runs

    _, activation = _save(svc, BASIC)
    run, _created = workflow_runs_repo().create_root_run(
        activation_id=activation["id"], initiator_user_id=None, trigger_kind="schedule", trigger_key="slot-1"
    )
    monkeypatch.setattr(engine_runs, "_level", lambda user, artifact_id: "read")
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=run["id"])


def test_the_run_console_records_milestones_and_accounts_the_budget_once(svc):
    from decimal import Decimal

    from src.repositories import workflow_budget_repo
    from src.workflows.engine import runs as engine_runs

    saved, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(steps={"assess": [StepFailed("model error", retryable=True)]})
    assert _drive(root, scripted).state == "succeeded"
    budget = workflow_budget_repo()
    ids = [
        budget.reserve(root_run_id=root, run_id=root, invocation_id=None, kind="step", bound_usd=Decimal(bound))
        for bound in ("1", "2", "3", "4")
    ]
    assert budget.settle(ids[0], Decimal("0.5"))
    assert budget.mark_unknown(ids[1])
    assert budget.release(ids[3])
    from src.repositories import workflow_runs_repo

    parent = workflow_runs_repo().get(root)
    child, _ = workflow_runs_repo().create_child_run(
        parent_run_id=root, parent_invocation_key="c1", activation_id=parent["activation_id"]
    )
    child_row = budget.reserve(
        root_run_id=root, run_id=child["id"], invocation_id=None, kind="child", bound_usd=Decimal(1)
    )
    assert budget.settle(child_row, Decimal(1))
    detail = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)
    console = detail["console"]
    assert console["cost"] == {"usd": "1.5", "final": False}
    activity = console["activity"]
    assess_started = [a for a in activity if a["kind"] == "step_started" and a["step_path"] == "assess"]
    assess_finished = [a for a in activity if a["kind"] == "step_finished" and a["step_path"] == "assess"]
    assert len(assess_started) == 1 and len(assess_finished) == 1 and assess_finished[0]["attempts"] == 2
    assert all("branch" in a for a in activity)
    assert {"run_created", "run_started", "run_finished"} <= {a["kind"] for a in activity}
    assert console["activity_truncated"] is False
    assert console["progress"]["finished"] >= 1 and console["progress"]["current"] == []
    listed = engine_runs.list_runs(artifact_id=saved["artifact_id"])
    assert len(listed) == 1 and listed[0]["cost"] == {"usd": "1.5", "final": False}


def test_the_run_console_draws_the_pinned_version_and_adds_nothing_for_a_stranger(svc):
    from src.workflows.engine import runs as engine_runs

    saved, activation = _save(svc, BASIC)
    root = _root(activation)
    changed = BASIC.replace("Every problem reaches the channel once", "A different goal")
    workflows.add_version(
        actor={"id": OWNER, "level": "manage"},
        artifact_id=saved["artifact_id"],
        raw=parse_definition_text(changed),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    _activate(saved, version=2, expect_current=activation["id"])
    console = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=root)["console"]
    assert console["definition_version"] == 1
    assert console["definition"]["goal"] == "Every problem reaches the channel once"
    with pytest.raises(engine_runs.RunRefused):
        engine_runs.inspect_run(user={"id": OTHER}, caller_user_id=OTHER, run_id=root)


def test_the_next_scheduled_opportunity_follows_the_activation_and_says_why_it_waits(svc):
    from src.repositories import workflows_repo
    from src.workflows.engine import console, jobs

    definition = BASIC.replace("trigger: {manual: true}", "trigger: {schedule: 'every 1h'}")
    saved, activation = _save(svc, definition)
    start = activation["activated_at"]
    assert console.next_schedule(saved["artifact_id"], start + timedelta(minutes=30)) == {
        "status": "scheduled",
        "next_at": start + timedelta(hours=1),
    }
    assert jobs.next_slot("every 1h", start, start + timedelta(hours=1, minutes=1)) == start + timedelta(hours=2)
    assert console.next_schedule(saved["artifact_id"], start + timedelta(hours=1, minutes=1)) == {
        "status": "due",
        "next_at": start + timedelta(hours=1),
    }
    assert jobs.start_due_schedules(start + timedelta(hours=1, minutes=1)) == 1
    assert console.next_schedule(saved["artifact_id"], start + timedelta(hours=1, minutes=2))["status"] == (
        "previous_open"
    )
    leap = jobs.next_slot("cron 0 0 29 2 *", datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 2, tzinfo=UTC))
    assert leap == datetime(2028, 2, 29, tzinfo=UTC)
    workflows_repo().pause(saved["artifact_id"], "owner_request")
    assert console.next_schedule(saved["artifact_id"]) == {"status": "paused", "next_at": None}


def test_approval_activity_reports_the_decision_and_not_the_later_state(svc):
    from src.workflows.engine.console import _activity

    at = datetime(2026, 10, 28, 10, 0, tzinfo=UTC)
    approval = {
        "run_id": "r",
        "step_run_id": "s",
        "state": "consumed",
        "created_at": at,
        "decided_at": at + timedelta(minutes=1),
    }
    step = {
        "id": "s",
        "run_id": "r",
        "step_path": "notify",
        "state": "succeeded",
        "attempts": 1,
        "started_at": None,
        "finished_at": None,
    }
    refused = {**approval, "state": "denied", "decided_at": at + timedelta(minutes=2)}
    events, truncated = _activity([], [step], [], [approval, refused], [])
    decided = [e for e in events if e["kind"] == "approval_decided"]
    assert [e["state"] for e in decided] == ["approved", "rejected"] and truncated is False


def test_the_run_console_lists_a_steps_start_before_its_end_at_the_same_moment():
    from src.workflows.engine import console

    at = "2026-10-28T06:59:15.930222+00:00"
    tree = [
        {
            "id": "r1",
            "created_at": at,
            "started_at": at,
            "cancel_requested_at": None,
            "finished_at": at,
            "state": "succeeded",
        }
    ]
    steps = [
        {
            "id": "s1",
            "run_id": "r1",
            "step_path": "both",
            "branch": "",
            "started_at": at,
            "finished_at": at,
            "state": "succeeded",
            "attempts": 1,
            "decision": None,
        }
    ]
    events, _ = console._activity(tree, steps, [], [], [])
    assert [e["kind"] for e in events] == [
        "run_created",
        "run_started",
        "step_started",
        "step_finished",
        "run_finished",
    ]
    tree[0]["cancel_requested_at"] = at
    invocations = [
        {
            "run_id": "r1",
            "step_run_id": "s1",
            "attempts": [],
            "receipts": [{"history": [{"at": at, "to_state": "unknown"}]}],
        }
    ]
    events, _ = console._activity(tree, steps, invocations, [], [])
    kinds = [e["kind"] for e in events]
    assert kinds.index("cancel_requested") < kinds.index("receipt_event") < kinds.index("step_finished")


class ActionBlockedForTest(Exception):
    pass


ActionBlockedForTest.__name__ = "ActionBlocked"


def test_a_planned_action_whose_switch_is_off_waits_and_resumes_when_it_is_back_on_while_an_unknown_name_fails(
    svc, monkeypatch
):
    from src.workflows import contracts

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted(sends={"notify": [ActionBlockedForTest("switched off while queued")]})
    clock = Clock()
    first = _tick(root, scripted, clock=clock)
    assert first.state == "blocked"
    clock.advance_to(first.wake)
    real = contracts.get_contract
    monkeypatch.setattr(contracts, "get_contract", lambda name: None if name == "slack.post_message" else real(name))
    waiting = _tick(root, scripted, clock=clock)
    assert waiting.state == "blocked" and _state(root) != "failed"
    clock.advance_to(waiting.wake)
    monkeypatch.setattr(contracts, "get_contract", real)
    assert _drive(root, scripted, clock=clock).state == "succeeded"


def _loop_with_in_and_while(definition):
    definition["do"][1]["each"]["for"]["while"] = "false"


def _read_with_checks(definition):
    definition["do"][0]["read"]["checks"] = [{"validate": "false"}]


@pytest.mark.parametrize(
    ("tamper", "fragment"),
    [
        (_read_with_checks, "does not run checks"),
        (_loop_with_in_and_while, "both 'in' and 'while'"),
    ],
)
def test_a_run_resumed_after_its_definition_became_a_refused_form_fails_before_any_write(
    svc, monkeypatch, tamper, fragment
):
    import copy

    from src.repositories import workflow_runs_repo
    from src.repositories.workflow_engine_pg import WorkflowEnginePgRepository

    definition = """
workflow: legacy-demo
goal: "g"
trigger: {manual: true}
bindings:
  channel: {slack_channel: "#alerts"}
  project: {linear_project: "Desk"}
do:
  - read:
      call: linear.read_comments
      input: {project: $bindings.project}
      output_schema: {comments: [{id: string, text: string}]}
  - each:
      for:
        in: $read.output.comments
        max_iterations: 2
        do:
          - notify:
              call: slack.post_message
              input: {channel: $bindings.channel, text: "x"}
              approval: person
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    gate = ScriptedGate()
    scripted = Scripted(outputs={"read": READ_OUT, "notify": {}})
    assert not _tick(root, scripted, gate=gate).done
    assert [name for name, _ in scripted.delivered] == ["read"]
    original = WorkflowEnginePgRepository.definition_for

    def tampered(self, activation_id):
        row = original(self, activation_id)
        if row is not None:
            row["definition"] = copy.deepcopy(row["definition"])
            tamper(row["definition"])
        return row

    monkeypatch.setattr(WorkflowEnginePgRepository, "definition_for", tampered)
    gate.states["notify"] = ApprovalState("ready")
    assert _tick(root, scripted, gate=gate).state == "failed"
    assert fragment in (workflow_runs_repo().get(root)["error"] or "")
    assert [name for name, _ in scripted.delivered] == ["read"]


def test_a_run_resumed_with_a_legacy_form_in_a_pinned_child_fails_before_any_write(svc, monkeypatch):
    import copy

    from src.repositories import workflow_runs_repo, workflows_repo

    child_text = """
workflow: child-legacy
goal: "g"
trigger: {manual: true}
bindings:
  channel: {slack_channel: "#alerts"}
  project: {linear_project: "Desk"}
do:
  - read:
      call: linear.read_comments
      input: {project: $bindings.project}
      output_schema: {comments: [{id: string, text: string}]}
"""
    child, _ = _save(svc, child_text)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-legacy
goal: "g"
trigger: {{manual: true}}
bindings:
  channel: {{slack_channel: "#alerts"}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}", output_schema: {{read: {{comments: [{{id: string, text: string}}]}}}}}}
  - notify:
      call: slack.post_message
      input: {{channel: $bindings.channel, text: "x"}}
      approval: person
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    gate = ScriptedGate()
    scripted = Scripted(outputs={"read": READ_OUT, "notify": {}})
    assert not _tick(root, scripted, gate=gate).done
    assert [name for name, _ in scripted.delivered] == ["read"]
    repo = workflows_repo()
    original = type(repo).get_version_by_digest

    def tampered(self, artifact_id, wanted):
        row = original(self, artifact_id, wanted)
        if row is not None and artifact_id == child["artifact_id"]:
            row = copy.deepcopy(row)
            row["definition"]["do"][0]["read"]["checks"] = [{"validate": "false"}]
        return row

    monkeypatch.setattr(type(repo), "get_version_by_digest", tampered)
    gate.states["notify"] = ApprovalState("ready")
    assert _tick(root, scripted, gate=gate).state == "failed"
    assert "nested workflow sub" in (workflow_runs_repo().get(root)["error"] or "")
    assert [name for name, _ in scripted.delivered] == ["read"]


def test_a_nested_workflow_step_whose_checks_fail_fails_the_parent_step(svc):
    child_text = """
workflow: child-checked
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
"""
    child, _ = _save(svc, child_text)
    from src.repositories import workflows_repo

    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent_text = f"""
workflow: parent-checked
goal: "g"
trigger: {{manual: true}}
bindings:
  reviewer: {{agent: reviewer}}
do:
  - first: {{agent: $bindings.reviewer, task: "f", output_schema: {{ok: bool}}}}
  - sub:
      workflow: "{child["artifact_id"]}"
      digest: "{digest}"
      output_schema: {{inner: {{n: int}}}}
      checks: [{{validate: "$first.output.ok"}}]
  - done: {{agent: $bindings.reviewer, task: "d", output_schema: {{ok: bool}}}}
"""
    _, activation = _save(svc, parent_text)
    root = _root(activation)
    scripted = Scripted(outputs={"first": {"ok": False}, "inner": {"n": 3}, "done": {"ok": True}})
    assert _drive(root, scripted).state == "failed"
    assert _steps(root)["sub"]["state"] == "failed"
    assert "done" not in [name for name, _ in scripted.delivered]


def _notify_invocation(root: str) -> dict:
    from src.repositories import workflow_engine_repo

    return next(
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "slack.post_message"
    )


def test_a_failure_while_recording_a_send_leaves_a_write_a_person_can_settle(svc, monkeypatch):
    import src.repositories.workflow_engine_pg as engine_pg
    from src.repositories import workflow_dispatch_repo, workflow_engine_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    original = engine_pg.finish_step_in

    def refused(conn, step_run_id, state, decision, output):
        if (output or {}).get("ref") == "ref-notify":
            raise ValueError("unsupported Unicode escape sequence")
        return original(conn, step_run_id, state, decision, output)

    monkeypatch.setattr(engine_pg, "finish_step_in", refused)
    result = _drive(root, _scripted())
    assert result.done and _state(root) == "failed"
    assert workflow_engine_repo().inflight_attempts(root) == []
    notify = _notify_invocation(root)
    assert notify["state"] == "outcome_unknown" and notify["attempts"][-1]["state"] == "unknown"
    receipt = notify["receipts"][-1]
    assert workflow_dispatch_repo().reconcile(receipt["id"], "reconciled_accepted", actor_user_id=OWNER, note=None)


def test_a_send_that_was_certainly_not_sent_is_retried_and_never_counts_toward_a_pause(svc):
    from src.repositories import workflow_runs_repo, workflow_watch_repo

    _, activation = _save(svc, BASIC)
    clock = Clock()
    started = clock.now
    busy = SendResult("not_sent", error="the connector is busy")
    root = _root(activation)
    assert _drive(root, _scripted(sends={"notify": [busy, busy]}), clock=clock).state == "succeeded"
    assert clock.now - started >= timedelta(minutes=6)
    assert [a["state"] for a in _notify_invocation(root)["attempts"]] == ["not_sent", "not_sent", "accepted"]
    assert _steps(root)["notify"]["attempts"] == 1

    again = _root(activation)
    assert _drive(again, _scripted(sends={"notify": [busy] * 4}), clock=clock).state == "failed"
    run = workflow_runs_repo().get(again)
    assert run["error_code"] == "not_sent" and "tried 4 times" in run["error"]
    assert len(_notify_invocation(again)["attempts"]) == 4
    assert workflow_watch_repo().pause_on_failure_streak(activation["artifact_id"], 1) is None


def test_a_run_blocked_past_the_limit_fails_and_is_checked_less_often_meanwhile(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    clock = Clock()
    scripted = _scripted(denied={"notify": "consent revoked"})
    first = _tick(root, scripted, clock=clock)
    assert not first.done and _state(root) == "blocked"
    assert first.wake <= clock.now + timedelta(seconds=61)
    clock.now += timedelta(hours=3)
    later = _tick(root, scripted, clock=clock)
    assert _state(root) == "blocked" and later.wake >= clock.now + timedelta(minutes=15)
    clock.now += timedelta(hours=22)
    final = _tick(root, scripted, clock=clock)
    assert final.done and final.state == "failed"
    run = workflow_runs_repo().get(root)
    assert run["error_code"] == "blocked_too_long" and "consent revoked" in run["error"]


def test_a_block_for_another_reason_starts_the_clock_again(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    clock = Clock()
    denied = _scripted(denied={"notify": "consent revoked"})
    _tick(root, denied, clock=clock)
    first = workflow_runs_repo().get(root)
    assert first["blocked_code"] == "not_authorized"
    clock.now += timedelta(hours=25)
    unanswered = _scripted()
    unanswered.authorize = None
    result = _tick(root, unanswered, clock=clock)
    assert not result.done and _state(root) == "blocked"
    later = workflow_runs_repo().get(root)
    assert later["blocked_code"] == "authority_unavailable" and later["blocked_since"] > first["blocked_since"]


def test_a_run_whose_ticks_keep_stopping_the_worker_fails_after_three(svc):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    crashing = _scripted(steps={"assess": [SimulatedCrash() for _ in range(3)]})
    for _ in range(3):
        with pytest.raises(SimulatedCrash):
            _tick(root, crashing)
    result = _tick(root, crashing)
    assert result.done and result.state == "failed"
    assert workflow_runs_repo().get(root)["error_code"] == "ticks_lost"


def test_a_nested_workflow_activated_at_another_version_fails_the_step_instead_of_blocking(svc):
    import types

    child, _ = _save(
        svc,
        """
workflow: child-moved
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
""",
    )
    from src.repositories import workflows_repo

    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    _, activation = _save(
        svc,
        f"""
workflow: parent-moved
goal: "g"
trigger: {{manual: true}}
do:
  - sub: {{workflow: "{child["artifact_id"]}", digest: "{digest}"}}
""",
    )
    root = _root(activation)
    moved = types.SimpleNamespace(get_active=lambda artifact_id: {"id": "x", "definition_digest": "sha256:other"})
    result = _tick(root, Scripted(), activations=moved)
    assert result.done and result.state == "failed"
    assert _steps(root)["sub"]["decision"]["error_code"] == "nested_version_moved"


def test_the_sweep_queues_only_runs_without_a_job_and_a_wake_during_a_tick_is_kept(svc):
    from src.repositories import jobs_repo, workflow_engine_repo
    from src.workflows.engine import jobs

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    engine = workflow_engine_repo()
    assert root in engine.open_roots()
    jobs.kick_run(root)
    assert root not in engine.open_roots()
    repo = jobs_repo()
    others = []
    while True:
        job = repo.claim_next(kinds=["workflow-run"], worker_id="test", lease_seconds=60)
        assert job is not None
        if job["idempotency_key"] == jobs.job_key(root):
            break
        others.append(job)
    for other in others:
        repo.defer(other["id"], other["lease_token"], datetime.now(UTC))
    jobs.kick_run(root)
    assert repo.defer(job["id"], job["lease_token"], datetime.now(UTC) + timedelta(minutes=15))
    assert repo.get(job["id"])["run_after"] is None


def test_a_run_stores_its_previous_success_when_it_starts(svc, pg_engine):
    from src.repositories import workflow_runs_repo

    _, activation = _save(svc, BASIC)
    first = _root(activation)
    assert _drive(first, _scripted(problem=False)).state == "succeeded"
    finished = workflow_runs_repo().get(first)["finished_at"]
    with pg_engine.connect() as conn:
        kept = conn.execute(
            sa.text("SELECT last_succeeded_at FROM workflow_run_history WHERE artifact_id = :a"),
            {"a": activation["artifact_id"]},
        ).scalar()
    assert kept == finished
    second = _root(activation)
    assert _drive(second, _scripted(problem=False)).state == "succeeded"
    run = workflow_runs_repo().get(second)
    assert run["previous_success_recorded"] and run["previous_success_at"] == finished


def test_a_run_waiting_for_a_person_is_checked_again_after_fifteen_minutes(svc):
    _, activation = _save(svc, BASIC)
    root = _root(activation)
    clock = Clock()
    waiting = _tick(root, _scripted(), clock=clock, gate=ScriptedGate(states={"notify": ApprovalState("pending")}))
    assert not waiting.done and _state(root) == "waiting_for_approval"
    assert waiting.wake >= clock.now + timedelta(minutes=15)
