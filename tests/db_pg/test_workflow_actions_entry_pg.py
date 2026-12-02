from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.worker import kinds
from src.workflows import service as workflows
from src.workflows.actions import connected
from src.workflows.canonical import parse_definition_text
from src.workflows.engine.executors import ExecutorRegistry, use_registry
from tests.db_pg.test_workflows_authority_pg import (  # noqa: F401
    LENDER,
    OWNER,
    Prober,
    _activate,
    _artifacts_env,
    _run,
    _sql,
    switch,
)
from tests.db_pg.test_workflows_authority_pg import world as authority_world  # noqa: F401

pytestmark = pytest.mark.pg_only


@pytest.fixture
def world(authority_world):  # noqa: F811
    return authority_world


SLACK_ONLY = """
workflow: slack-only
goal: "A message reaches the channel once"
trigger: {manual: true}
budget: {usd: 5}
bindings:
  channel: {slack_channel: "#alerts"}
  slack: {connection: "Slack"}
  checker: {person: "wfa-lender@example.com"}
do:
  - notify:
      call: slack.post_message
      input: {channel: $bindings.channel, text: "hello"}
      approval: %s
"""


LINEAR_TO_SLACK = """
workflow: linear-to-slack
goal: "Support comments reach the channel"
trigger: {manual: true}
budget: {usd: 5}
bindings:
  channel: {slack_channel: "#alerts"}
  project: {linear_project: "Desk"}
  slack: {connection: "Slack"}
  linear: {connection: "Linear"}
do:
  - read:
      call: linear.read_comments
      input: {project: $bindings.project}
      output_schema: {comments: [{id: string, text: string}]}
  - notify:
      call: slack.post_message
      input: {channel: $bindings.channel, text: "hello"}
      approval: person
"""

CHILD_READS_LINEAR = """
workflow: child-reader
goal: "Read support comments"
trigger: {manual: true}
budget: {usd: 5}
bindings:
  project: {linear_project: "Desk"}
  linear: {connection: "Linear"}
do:
  - read:
      call: linear.read_comments
      input: {project: $bindings.project}
      output_schema: {comments: [{id: string, text: string}]}
"""

PARENT_WITH_CHILD = """
workflow: parent
goal: "A child reads Linear and the parent posts"
trigger: {manual: true}
budget: {usd: 5}
bindings:
  channel: {slack_channel: "#alerts"}
  slack: {connection: "Slack"}
do:
  - sub:
      workflow: %s
      digest: %s
  - notify:
      call: slack.post_message
      input: {channel: $bindings.channel, text: "hello"}
      approval: person
"""


def _save_text(world, text: str) -> dict:
    return workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(text), artifacts_service=world.svc
    )


def _slack_workflow(world, approval: str = "none") -> dict:
    raw = parse_definition_text(SLACK_ONLY % approval)
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=raw, artifacts_service=world.svc)
    return _activate(saved["artifact_id"])


def _claim() -> SimpleNamespace:
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    jobs.enqueue("workflow-run", {"root_run_id": "x"}, max_attempts=25, idempotency_key=f"t-{uuid.uuid4().hex}")
    job = jobs.claim_next(kinds=["workflow-run"], worker_id="test", lease_seconds=120)
    assert job is not None
    return SimpleNamespace(job_id=job["id"], lease_token=job["lease_token"])


def _router(monkeypatch) -> list[str]:
    tools: list[str] = []

    def transport(source, tool, arguments, **kwargs):
        tools.append(tool)
        data = {"ok": True, "ts": "1.2"} if tool == connected.SLACK_POST_MESSAGE else {"issues": []}
        return SimpleNamespace(data=data, text="", is_error=False, error_text=None, digest="sha256:x")

    monkeypatch.setattr(connected, "call_connected_tool", transport)
    return tools


def _drive(root: str) -> None:
    with use_registry(ExecutorRegistry()):
        for _ in range(6):
            kinds._run_workflow_run({"root_run_id": root}, _claim())
            from src.repositories import workflow_runs_repo

            if workflow_runs_repo().get(root)["state"] in ("succeeded", "failed", "blocked"):
                return


def _approve_open(world, root: str) -> int:
    import sqlalchemy as sa

    from src.repositories import workflow_approvals_repo

    with world.engine.connect() as conn:
        ids = (
            conn.execute(
                sa.text("SELECT id FROM workflow_approvals WHERE root_run_id = :r AND state = 'pending'"), {"r": root}
            )
            .scalars()
            .all()
        )
    for approval_id in ids:
        workflow_approvals_repo().decide(
            approval_id, approve=True, decided_by_user_id=OWNER, via="person", now=datetime.now(UTC)
        )
    return len(ids)


def _calls(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []

    def transport(source, tool, arguments, **kwargs):
        calls.append((tool, dict(arguments)))
        return SimpleNamespace(
            data={"ok": True, "ts": "1.2"}, text="", is_error=False, error_text=None, digest="sha256:x"
        )

    monkeypatch.setattr(connected, "call_connected_tool", transport)
    return calls


def test_the_worker_job_finds_the_action_executor_without_any_install_call(world, monkeypatch):
    activation = _slack_workflow(world)
    root = _run(activation)["id"]
    calls = _calls(monkeypatch)
    with use_registry(ExecutorRegistry()) as fresh:
        assert fresh.action_executor("slack.post_message") is None
        kinds._run_workflow_run({"root_run_id": root}, _claim())
        assert fresh.action_executor("slack.post_message") is not None
    assert [tool for tool, _ in calls] == [connected.SLACK_POST_MESSAGE]

    from src.repositories import workflow_engine_repo

    invocations = workflow_engine_repo().invocations_for_root(root)
    assert [i["state"] for i in invocations] == ["succeeded"]


def test_a_real_authority_denial_blocks_the_step_with_no_provider_call_and_no_approval(world, monkeypatch):
    activation = _slack_workflow(world, approval="person($bindings.checker)")
    root = _run(activation)["id"]
    _sql(world, "DELETE FROM tool_grants WHERE tool_id = 't-slack'")
    calls = _calls(monkeypatch)
    with use_registry(ExecutorRegistry()):
        kinds._run_workflow_run({"root_run_id": root}, _claim())

    import sqlalchemy as sa

    from src.repositories import workflow_engine_repo, workflow_runs_repo

    assert calls == []
    blocked = workflow_runs_repo().get(root)
    assert blocked["state"] == "blocked"
    assert "not authorized" in (blocked["error"] or "")
    assert workflow_engine_repo().invocations_for_root(root) == []
    with world.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM workflow_approvals")).scalar() == 0


def test_a_second_worker_waits_for_the_install_to_finish_and_sees_every_executor(monkeypatch):
    from src.workflows import actions
    from src.workflows.actions import connected as connected_mod
    from src.workflows.approvals import WorkflowApprovalGate

    entered = threading.Event()
    release = threading.Event()
    original = connected_mod.executors

    def slow():
        out = original()
        entered.set()
        assert release.wait(10)
        return out

    monkeypatch.setattr(connected_mod, "executors", slow)
    seen: list[tuple[bool, bool, bool]] = []
    with use_registry(ExecutorRegistry()) as fresh:
        first = threading.Thread(target=actions.install_action_executors)
        first.start()
        assert entered.wait(10)

        def second_worker():
            actions.install_action_executors()
            seen.append(
                (
                    fresh.action_executor("slack.post_message") is not None,
                    fresh.action_executor("artifact.update") is not None,
                    isinstance(fresh.gate, WorkflowApprovalGate),
                )
            )

        second = threading.Thread(target=second_worker)
        second.start()
        second.join(0.5)
        assert second.is_alive() and seen == []
        release.set()
        first.join(10)
        second.join(10)
    assert seen == [(True, True, True)]


def test_an_explicitly_installed_gate_survives_the_install():
    from src.workflows import actions
    from src.workflows.engine.executors import ApprovalState

    class DenyGate:
        def evaluate(self, ctx, invocation, plan):
            return ApprovalState("denied")

    gate = DenyGate()
    with use_registry(ExecutorRegistry(gate=gate)) as fresh:
        actions.install_action_executors()
        assert fresh.gate is gate
        assert fresh.action_executor("slack.post_message") is not None
        assert fresh.action_executor("artifact.update") is not None


def test_an_acknowledged_linear_source_reaches_a_bound_slack_channel_through_a_real_activation(world, monkeypatch):
    activation = _activate(_save_text(world, LINEAR_TO_SLACK)["artifact_id"])
    assert activation["acknowledgements"] and "binding" not in activation["acknowledgements"][0]["destination"]
    root = _run(activation)["id"]
    tools = _router(monkeypatch)
    _drive(root)
    assert connected.SLACK_POST_MESSAGE not in tools
    assert _approve_open(world, root) == 1
    _drive(root)

    from src.repositories import workflow_runs_repo

    assert workflow_runs_repo().get(root)["state"] == "succeeded"
    assert connected.SLACK_POST_MESSAGE in tools


def test_a_nested_linear_source_reaches_a_bound_slack_channel_only_when_acknowledged(world, monkeypatch):
    child = _save_text(world, CHILD_READS_LINEAR)
    _activate(child["artifact_id"])
    parent = _save_text(world, PARENT_WITH_CHILD % (child["artifact_id"], child["digest"]))
    activation = _activate(parent["artifact_id"])
    assert any(a["source"]["value"] == "Desk" for a in activation["acknowledgements"])
    root = _run(activation)["id"]
    tools = _router(monkeypatch)
    _drive(root)
    assert connected.SLACK_POST_MESSAGE not in tools
    assert _approve_open(world, root) == 1
    _drive(root)

    from src.repositories import workflow_runs_repo

    assert workflow_runs_repo().get(root)["state"] == "succeeded"
    assert connected.SLACK_POST_MESSAGE in tools

    _sql(world, "UPDATE workflow_activations SET acknowledgements = '[]' WHERE id = :i", i=activation["id"])
    again = _run(activation)["id"]
    tools.clear()
    _drive(again)
    assert workflow_runs_repo().get(again)["state"] == "blocked"
    assert connected.SLACK_POST_MESSAGE not in tools


def test_timed_out_connector_calls_never_grow_the_worker_threads_past_the_bound(monkeypatch):
    from src.workflows.actions import mcp

    gate = threading.Event()
    monkeypatch.setattr(mcp, "CALL_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(mcp, "_call", lambda *a: gate.wait(30))
    monkeypatch.setattr(mcp, "_pool", None)
    try:
        for _ in range(mcp.MAX_IN_FLIGHT_CALLS * 3):
            with pytest.raises((TimeoutError, mcp.NotSent)):
                mcp.call_connected_tool({"id": "s"}, "t", {}, subject_user_id=None)
        pool_threads = set(mcp._pool._threads)
        workers = [t for t in threading.enumerate() if t in pool_threads]
        assert 0 < len(workers) <= mcp.MAX_IN_FLIGHT_CALLS
    finally:
        gate.set()


def test_a_call_that_expires_in_the_queue_is_not_sent_and_makes_no_transport_call(monkeypatch):
    from src.workflows.actions import mcp

    gate = threading.Event()
    started: list[str] = []

    def blocked(source, tool, arguments, subject):
        started.append(tool)
        gate.wait(30)

    monkeypatch.setattr(mcp, "CALL_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(mcp, "_call", blocked)
    monkeypatch.setattr(mcp, "_pool", None)
    try:
        for _ in range(mcp.MAX_IN_FLIGHT_CALLS):
            with pytest.raises(TimeoutError):
                mcp.call_connected_tool({"id": "s"}, "occupy", {}, subject_user_id=None)
        with pytest.raises(mcp.NotSent):
            mcp.call_connected_tool({"id": "s"}, "write", {}, subject_user_id=None)
        assert "write" not in started
    finally:
        gate.set()


@pytest.mark.parametrize("revoked", [True, False])
def test_authority_revoked_while_a_call_waits_in_the_queue_is_refused_in_the_worker_before_the_tool_call(
    monkeypatch, revoked
):
    from concurrent.futures import ThreadPoolExecutor

    from connectors.mcp import client
    from src.workflows.actions import mcp
    from src.workflows.actions.errors import ActionBlocked

    gate = threading.Event()
    calls: list[str] = []
    still_granted = threading.Event()
    still_granted.set()

    async def fake_call_tool_async(source, tool, arguments, *, caller_user_id=None, before_call=None, **kwargs):
        if before_call is not None:
            await before_call()
        calls.append(tool)
        return SimpleNamespace(text="", data={"ok": True}, is_error=False, error_text=None)

    def recheck() -> None:
        if not still_granted.is_set():
            raise ActionBlocked("the grant was removed")

    pool = ThreadPoolExecutor(max_workers=1)
    queued = threading.Event()
    submit = pool.submit

    def submit_and_signal(*args, **kwargs):
        future = submit(*args, **kwargs)
        queued.set()
        return future

    monkeypatch.setattr(pool, "submit", submit_and_signal)
    monkeypatch.setattr(mcp, "_pool", pool)
    monkeypatch.setattr(client, "call_tool_async", fake_call_tool_async)
    caught: list[BaseException] = []

    def write() -> None:
        try:
            mcp.call_connected_tool({"id": "s"}, "write", {}, subject_user_id="u", recheck=recheck)
        except BaseException as exc:  # noqa: BLE001
            caught.append(exc)

    submit(gate.wait, 30)
    caller = threading.Thread(target=write)
    caller.start()
    assert queued.wait(30)
    if revoked:
        still_granted.clear()
    gate.set()
    caller.join(30)
    pool.shutdown()
    if revoked:
        assert calls == [] and len(caught) == 1 and isinstance(caught[0], ActionBlocked)
    else:
        assert calls == ["write"] and not caught
