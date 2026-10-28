from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows.actions import phone
from tests.db_pg.test_workflows_pg import (  # noqa: F401
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only


def test_names_and_limits_are_pinned_at_the_first_plan_and_survive_later_step_updates(svc):  # noqa: F811
    from src.repositories import workflow_engine_repo

    run = _running_run(_activate(_save(svc)))
    repo = workflow_engine_repo()
    step = repo.ensure_step(run["root_run_id"], run["id"], "call", "", 0, 1, fence=None)
    ctx = SimpleNamespace(root_run_id=run["root_run_id"], step_run_id=step["id"], fence=None)
    first = phone.pinned(
        ctx, lambda: {"owner_name": "Jana", "agent_name": "Scout", "limits": {"max_call_seconds": 1200}}
    )
    renamed = phone.pinned(
        ctx, lambda: {"owner_name": "Jana K.", "agent_name": "Scout 2", "limits": {"max_call_seconds": 60}}
    )
    assert renamed == first
    repo.update_step(run["root_run_id"], step["id"], fence=None, state="running", decision={"waiting": "approval"})
    again = phone.pinned(ctx, lambda: {"owner_name": "other"})
    assert again == first
    assert repo.get_step(step["id"])["decision"]["waiting"] == "approval"
