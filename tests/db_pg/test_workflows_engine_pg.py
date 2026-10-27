from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from src.workflows.engine.coordinator import Coordinator
from src.workflows.engine.deterministic import Scripted, ScriptedGate, SimulatedCrash, scripted_registry
from src.workflows.engine.executors import ApprovalState, StepDone, StepFailed, StepWaiting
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
                approval: none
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


def _tick(root: str, scripted: Scripted, *, clock: Clock | None = None, gate=None, switch=None, fence=None, **extra):
    co = Coordinator(
        fence=fence or _fence(),
        clock=clock,
        executors=scripted_registry(scripted, gate),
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
    report = paths_report(parse_definition_text(BASIC), list(_steps(root).values()), "test")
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
        fence=_fence(), executors=scripted_registry(scripted), dispatcher=dispatcher, switch=lambda: True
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
            fence=_fence(), executors=scripted_registry(scripted), dispatcher=dispatcher, switch=lambda: True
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


def test_a_step_past_its_time_budget_fails(svc):
    definition = """
workflow: deadline-demo
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - slow: {agent: $bindings.reviewer, task: "s", budget: {minutes: 2}, output_schema: {ok: bool}}
"""
    _, activation = _save(svc, definition)
    root = _root(activation)
    clock = Clock()
    scripted = Scripted(steps={"slow": [StepWaiting("agent_run", agent_run_id="a1")]})
    assert not _tick(root, scripted, clock=clock).done
    clock.advance_to(clock.now + timedelta(minutes=3))
    result = _tick(root, scripted, clock=clock)
    assert result.state == "failed" and "time budget" in (_steps(root)["slow"]["decision"]["error"])
    assert scripted.cancelled == ["slow"]


APPROVED = BASIC.replace("approval: none", "approval: person")


def test_a_write_waits_for_its_approval_and_a_refusal_ends_the_run(svc):
    _, activation = _save(svc, APPROVED)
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
        "approval: none", "approval: none\n                dedupe_by: $assess.output.ids"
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
    assert jobs.start_due_schedules(soon) == 1
    assert jobs.start_due_schedules(soon) == 0


def test_the_job_handler_hands_the_wake_time_back_to_the_queue(svc):
    from app.worker.registry import ClaimContext, Deferred
    from src.workflows.engine.jobs import run_workflow_job

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    fence = _fence()
    handled = run_workflow_job({"root_run_id": root}, ClaimContext(job_id=fence.job_id, lease_token=fence.lease_token))
    assert isinstance(handled, (Deferred, dict))


def test_a_denied_authority_check_stops_the_write_before_the_claim(svc):
    from types import SimpleNamespace

    _, activation = _save(svc, BASIC)
    root = _root(activation)
    scripted = _scripted()

    def verdict(fields):
        if fields["contract"] == "slack.post_message":
            return SimpleNamespace(allowed=False, message="consent revoked", limits={})
        return SimpleNamespace(allowed=True, message="", limits={}, credential_subject_user_id=OWNER, consent_id=None)

    result = _tick(root, scripted, authorizer=verdict)
    assert not result.done and _state(root) == "blocked"
    assert [name for name, _ in scripted.delivered] == ["read"]
    from src.repositories import workflow_engine_repo

    reads = [
        i for i in workflow_engine_repo().invocations_for_root(root) if i["contract_name"] == "linear.read_comments"
    ]
    assert reads[0]["credential_subject_user_id"] == OWNER
