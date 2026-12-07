from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.workflows.activation_impact import open_runs_pinned_to_active
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
    _root,
    _save,
)
from tests.db_pg.test_workflows_engine_pg import svc as engine_svc  # noqa: F401

pytestmark = pytest.mark.pg_only


@pytest.fixture
def svc(engine_svc):  # noqa: F811
    return engine_svc


CHILD = """
workflow: impact-child
goal: "g"
trigger: {manual: true}
bindings:
  reviewer: {agent: reviewer}
do:
  - inner: {agent: $bindings.reviewer, task: "i", output_schema: {n: int}}
"""


def _parent(child_id: str, digest: str) -> str:
    return f"""
workflow: impact-parent
goal: "g"
trigger: {{manual: true}}
do:
  - sub: {{workflow: "{child_id}", digest: "{digest}"}}
"""


def _set_state(run_id: str, state: str) -> None:
    from src.repositories import workflow_runs_repo

    with workflow_runs_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE workflow_runs SET state = :s WHERE id = :id"), {"s": state, "id": run_id})


def test_live_and_test_runs_of_the_active_activation_are_listed_and_unsettled_ones_are_marked(svc):
    saved, activation = _save(svc, CHILD)
    live = _root(activation)
    test = _root(activation, mode="test", trigger_key="t")
    unknown = _root(activation, trigger_key="u")
    _set_state(unknown, "outcome_unknown")
    done = _root(activation, trigger_key="d")
    _set_state(done, "succeeded")

    found = open_runs_pinned_to_active(saved["artifact_id"], can_open=lambda _a: True, caller=OWNER)

    assert found is not None
    assert found["activation_id"] == activation["id"]
    by_id = {run["id"]: run for run in found["runs"]}
    assert set(by_id) == {live, test, unknown}
    assert by_id[test]["mode"] == "test"
    assert by_id[unknown]["unsettled"] is True
    assert by_id[live]["unsettled"] is False
    assert not by_id[live]["nested"]


def test_a_run_of_another_workflow_waiting_inside_is_listed_and_named_only_when_openable(svc):
    from src.repositories import workflow_runs_repo, workflows_repo

    child, child_activation = _save(svc, CHILD)
    digest = workflows_repo().get_version(child["artifact_id"], 1)["digest"]
    parent, parent_activation = _save(svc, _parent(child["artifact_id"], digest))
    root = _root(parent_activation)
    nested, _ = workflow_runs_repo().create_child_run(
        parent_run_id=root, parent_invocation_key="sub", activation_id=child_activation["id"]
    )
    _set_state(root, "running")
    _set_state(nested["id"], "running")

    seen = open_runs_pinned_to_active(child["artifact_id"], can_open=lambda _a: True, caller=OWNER)
    assert seen is not None
    assert [run["id"] for run in seen["runs"]] == [root]
    assert seen["runs"][0]["nested"] is True
    assert seen["runs"][0]["calling_workflow"]["id"] == parent["artifact_id"]

    hidden = open_runs_pinned_to_active(
        child["artifact_id"], can_open=lambda a: a == child["artifact_id"], caller=OWNER
    )
    assert hidden is not None
    assert hidden["runs"][0]["calling_workflow"] is None
    assert hidden["runs"][0]["waits_for"] == []
    assert hidden["runs"][0]["initiator_name"] is None and hidden["runs"][0]["initiator_user_id"] is None

    quiet = open_runs_pinned_to_active(parent["artifact_id"], can_open=lambda _a: True, caller=OWNER)
    assert quiet is not None
    assert [run["id"] for run in quiet["runs"]] == [root]
    assert quiet["runs"][0]["nested"] is False
