from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from src.workflows import contracts
from src.workflows.contracts import ActionContract, InputField
from src.workflows.engine.deterministic import Scripted
from src.workflows.engine.executors import AsyncObservation
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _root,
    _save,
    _state,
    _steps,
    _tick,
    svc,
)

pytestmark = pytest.mark.pg_only

DEFINITION = """
workflow: async-demo
goal: "One asynchronous action runs once and finishes when its result is published"
trigger: {manual: true}
do:
  - ring:
      action: test.async
      input: {text: "hello"}
      approval: none
"""

ASYNC = ActionContract(
    name="test.async",
    title="Test: asynchronous action",
    provider="agnes",
    effect="write",
    credential_source="owner_service",
    retry="once",
    destinations=(),
    inputs=(InputField("text"),),
    output_schema={"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
    asynchronous=True,
)


@dataclass
class AsyncScripted(Scripted):
    observations: list[AsyncObservation] = field(default_factory=list)
    observed: int = 0
    stopped: bool = True

    def observe(self, ctx, plan):
        self.observed += 1
        if self.observations:
            return self.observations.pop(0)
        return AsyncObservation("pending")

    def cancel(self, ctx):
        self.cancelled.append(ctx.step_name)
        return self.stopped

    def confirm_stopped(self, ctx):
        return self.stopped


@pytest.fixture(autouse=True)
def _async_contract(monkeypatch):
    monkeypatch.setitem(contracts.REGISTRY, "test.async", ASYNC)
    monkeypatch.setattr(contracts, "_SWITCHED_CONTRACTS", (*contracts._SWITCHED_CONTRACTS, ASYNC))
    monkeypatch.setattr("app.switches.switch_value", lambda name: name in {"agent_workflows"})


def _start(svc):  # noqa: F811
    _, activation = _save(svc, DEFINITION)
    return _root(activation)


def test_acceptance_does_not_finish_the_step_and_polling_finishes_it_without_a_second_send(svc):  # noqa: F811
    root = _start(svc)
    scripted = AsyncScripted()
    first = _tick(root, scripted)
    assert not first.done and first.wake is not None and _state(root) == "running"
    assert _steps(root)["ring"]["finished_at"] is None
    assert len(scripted.delivered) == 1

    scripted.observations.append(AsyncObservation("done", output={"ref": "call-1"}))
    second = _tick(root, scripted)
    assert second.state == "succeeded"
    step = _steps(root)["ring"]
    assert step["state"] == "succeeded" and step["output"] == {"ref": "call-1"}
    assert len(scripted.delivered) == 1 and scripted.observed == 2


def test_an_invalid_result_fails_the_step_and_a_failed_operation_fails_it_too(svc):  # noqa: F811
    root = _start(svc)
    scripted = AsyncScripted(observations=[AsyncObservation("done", output={"wrong": 1})])
    assert _tick(root, scripted).state == "failed"
    assert "invalid output" in _steps(root)["ring"]["decision"]["error"]

    other = _start(svc)
    failing = AsyncScripted(observations=[AsyncObservation("failed", error="the call was cancelled")])
    assert _tick(other, failing).state == "failed"


def test_a_run_cancelled_while_the_operation_is_open_cancels_the_operation(svc):  # noqa: F811
    from src.repositories import workflow_runs_repo

    root = _start(svc)
    scripted = AsyncScripted()
    assert not _tick(root, scripted).done
    workflow_runs_repo().request_cancel(root)
    assert _tick(root, scripted).state == "cancelled"
    assert scripted.cancelled == ["ring"]


def _switch_off(monkeypatch):
    every = [*contracts._CONTRACTS, *contracts._SWITCHED_CONTRACTS]
    monkeypatch.setattr(contracts, "list_contracts", lambda: every)
    monkeypatch.setattr(contracts, "_available", lambda name: name != "test.async")


def test_an_operation_in_flight_still_finishes_after_its_switch_is_turned_off(svc, monkeypatch):  # noqa: F811
    root = _start(svc)
    scripted = AsyncScripted()
    assert not _tick(root, scripted).done
    _switch_off(monkeypatch)
    scripted.observations.append(AsyncObservation("done", output={"ref": "call-1"}))
    assert _tick(root, scripted).state == "succeeded"
    assert len(scripted.delivered) == 1


def test_a_step_that_was_never_dispatched_fails_once_its_action_is_gone(svc, monkeypatch):  # noqa: F811
    root = _start(svc)
    _switch_off(monkeypatch)
    scripted = AsyncScripted()
    assert _tick(root, scripted).state == "failed"
    assert scripted.delivered == []
