from __future__ import annotations

import threading
from typing import Any

_install_lock = threading.Lock()
_MARKER = "_action_executors_installed"


def install(registry: Any) -> None:
    from src.workflows.actions.app_job import executors as app_job_executors
    from src.workflows.actions.artifact import ArtifactUpdate
    from src.workflows.actions.connected import executors
    from src.workflows.actions.data_reads import executors as data_executors
    from src.workflows.actions.email import executors as email_executors
    from src.workflows.actions.jira import JiraCreateIssue
    from src.workflows.actions.phone import executors as phone_executors
    from src.workflows.actions.tools import executors as tool_executors
    from src.workflows.actions.recipients import executors as recipient_executors
    from src.workflows.actions.web_reads import executors as web_executors
    from src.workflows.approvals import WorkflowApprovalGate
    from src.workflows.engine.executors import FailClosedGate

    for name, executor in executors().items():
        registry.register_action(name, executor)
    for name, executor in data_executors().items():
        registry.register_action(name, executor)
    for name, executor in web_executors().items():
        registry.register_action(name, executor)
    for name, executor in tool_executors().items():
        registry.register_action(name, executor)
    for name, executor in recipient_executors().items():
        registry.register_action(name, executor)
    registry.register_action("jira.create_issue", JiraCreateIssue())
    registry.register_action("artifact.update", ArtifactUpdate())
    for name, executor in email_executors().items():
        registry.register_action(name, executor)
    for name, executor in phone_executors().items():
        registry.register_action(name, executor)
    for name, executor in app_job_executors().items():
        registry.register_action(name, executor)
    if isinstance(registry.gate, FailClosedGate):
        registry.set_gate(WorkflowApprovalGate())


def install_action_executors() -> None:
    from src.workflows.engine.executors import registry

    current = registry()
    if getattr(current, _MARKER, False):
        return
    with _install_lock:
        if getattr(current, _MARKER, False):
            return
        install(current)
        setattr(current, _MARKER, True)
