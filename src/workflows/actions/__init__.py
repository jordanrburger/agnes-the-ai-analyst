from __future__ import annotations

from typing import Any


def install(registry: Any) -> None:
    from src.workflows.actions.artifact import ArtifactUpdate
    from src.workflows.actions.connected import executors
    from src.workflows.approvals import WorkflowApprovalGate

    for name, executor in executors().items():
        registry.register_action(name, executor)
    registry.register_action("artifact.update", ArtifactUpdate())
    registry.set_gate(WorkflowApprovalGate())
