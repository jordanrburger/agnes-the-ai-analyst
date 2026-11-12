from __future__ import annotations

from src.workflows.errors import WorkflowError


class ActionRefused(WorkflowError):
    code = "action_refused"

    def __init__(self, message: str = "", *, code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code


class ActionBlocked(ActionRefused):
    code = "action_blocked"
