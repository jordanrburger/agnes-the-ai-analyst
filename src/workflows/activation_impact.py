from __future__ import annotations

from collections.abc import Callable
from typing import Any

SHOWN_RUNS = 50


def open_runs_pinned_to_active(
    artifact_id: str, *, can_open: Callable[[str], bool], caller: str | None
) -> dict[str, Any] | None:
    from src.repositories import artifacts_repo, workflow_activations_repo, workflow_engine_repo
    from src.workflows.engine import console
    from src.workflows.step_waits import add_waits_for

    activation = workflow_activations_repo().get_active(artifact_id)
    if activation is None:
        return None
    engine = workflow_engine_repo()
    roots = engine.roots_pinned_to_activation(activation["id"], SHOWN_RUNS + 1)
    capped = len(roots) > SHOWN_RUNS
    roots = roots[:SHOWN_RUNS]
    names = console.initiator_names([r.get("initiator_user_id") for r in roots])
    runs: list[dict[str, Any]] = []
    for root in roots:
        visible = {
            run["id"]
            for run in engine.tree(root["id"])
            if run["artifact_id"] == artifact_id or can_open(run["artifact_id"])
        }
        steps = [dict(step) for step in engine.steps_for_root(root["id"]) if step["run_id"] in visible]
        add_waits_for(steps, caller)
        waits: list[dict[str, Any]] = []
        for step in steps:
            wait = step.get("waits_for")
            if wait is not None and wait not in waits:
                waits.append(wait)
        nested = root["artifact_id"] != artifact_id
        calling = None
        hidden = nested and not can_open(root["artifact_id"])
        if nested and not hidden:
            artifact = artifacts_repo().get(root["artifact_id"]) or {}
            calling = {"id": root["artifact_id"], "title": artifact.get("title") or "A workflow"}
        runs.append(
            {
                "id": root["id"],
                "mode": root["mode"],
                "state": root["state"],
                "trigger_kind": root["trigger_kind"],
                "initiator_user_id": None if hidden else root.get("initiator_user_id"),
                "initiator_name": None if hidden else names.get(str(root.get("initiator_user_id") or "")),
                "created_at": root["created_at"],
                "unsettled": root["state"] == "outcome_unknown",
                "nested": nested,
                "calling_workflow": calling,
                "waits_for": waits,
            }
        )
    return {
        "activation_id": activation["id"],
        "version_number": activation["version_number"],
        "capped": capped,
        "runs": runs,
    }
