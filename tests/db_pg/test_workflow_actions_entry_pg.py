from __future__ import annotations

import uuid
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
    world,
)

pytestmark = pytest.mark.pg_only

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


def _calls(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []

    def transport(source, tool, arguments, **kwargs):
        calls.append((tool, dict(arguments)))
        return SimpleNamespace(data={"ok": True, "ts": "1.2"}, text="", is_error=False, error_text=None, digest="sha256:x")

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
