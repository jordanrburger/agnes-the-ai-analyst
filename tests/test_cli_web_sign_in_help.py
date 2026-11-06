from __future__ import annotations

import re

import pytest

from app.auth.agent_management import require_agent_creator
from app.auth.dependencies import require_session_token
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

NOTE = "Needs an interactive (web) sign-in; the server refuses personal access tokens."

SESSION_ONLY = [
    (("agent", "delete"), "DELETE", "/api/v1/agents/{agent_id}"),
    (("agent", "scope", "set"), "PUT", "/api/v1/agents/{agent_id}/scope"),
    (("agent", "token"), "POST", "/api/v1/agents/{agent_id}/tokens"),
    (("agent", "webhooks", "list"), "GET", "/api/v1/agents/{slug}/webhooks"),
    (("agent", "webhooks", "add"), "POST", "/api/v1/agents/{slug}/webhooks"),
    (("agent", "webhooks", "delete"), "DELETE", "/api/v1/agents/{slug}/webhooks/{webhook_id}"),
    (("agent", "memory", "approve"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "revert"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "archive"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "edit"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "restore"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "promote"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "withdraw"), "PATCH", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "memory", "add"), "POST", "/api/v1/agents/{agent_id}/memories"),
    (("agent", "memory", "delete"), "DELETE", "/api/v1/agents/{agent_id}/memories/{memory_id}"),
    (("agent", "credential", "set"), "PUT", "/api/v1/agents/{agent_id}/credentials/{kind}/{ref}"),
    (("agent", "credential", "remove"), "DELETE", "/api/v1/agents/{agent_id}/credentials/{kind}/{ref}"),
    (("agent", "profile", "set"), "PUT", "/api/v1/agents/{agent_id}/execution-profile"),
    (("agent", "schedule", "add"), "POST", "/api/v1/agents/{slug}/schedules"),
    (("agent", "schedule", "edit"), "PATCH", "/api/v1/agents/{slug}/schedules/{schedule_id}"),
    (("agent", "schedule", "enable"), "PATCH", "/api/v1/agents/{slug}/schedules/{schedule_id}"),
    (("agent", "schedule", "disable"), "PATCH", "/api/v1/agents/{slug}/schedules/{schedule_id}"),
    (("agent", "schedule", "run"), "POST", "/api/v1/agents/{slug}/schedules/{schedule_id}/runs"),
    (("agent", "schedule", "remove"), "DELETE", "/api/v1/agents/{slug}/schedules/{schedule_id}"),
    (("agent", "approvals", "set"), "PUT", "/api/v1/agents/{agent_id}/tool-approvals"),
    (("agent", "approvals", "add"), "PUT", "/api/v1/agents/{agent_id}/tool-approvals"),
    (("agent", "approvals", "remove"), "PUT", "/api/v1/agents/{agent_id}/tool-approvals"),
    (("agent", "trigger", "create"), "POST", "/api/v1/agents/{slug}/triggers"),
    (("agent", "trigger", "update"), "PATCH", "/api/v1/agents/{slug}/triggers/{trigger_id}"),
    (("agent", "trigger", "delete"), "DELETE", "/api/v1/agents/{slug}/triggers/{trigger_id}"),
    (("agent", "trigger", "rotate"), "POST", "/api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret"),
]

PAT_CAPABLE = [
    (("agent", "list"), "GET", "/api/v1/agents"),
    (("agent", "show"), "GET", "/api/v1/agents"),
    (("agent", "update"), "PUT", "/api/v1/agents/{agent_id}"),
    (("agent", "sign-ins"), "PUT", "/api/v1/agents/{agent_id}"),
    (("agent", "usage"), "GET", "/api/v1/agents/{slug}/usage"),
    (("agent", "ask"), "POST", "/api/v1/agents/{slug}/responses"),
    (("agent", "runs"), "GET", "/api/v1/agents/{slug}/runs"),
    (("agent", "run", "show"), "GET", "/api/v1/agents/{slug}/runs/{run_id}"),
    (("agent", "run", "outcome"), "POST", "/api/v1/agents/{slug}/runs/{run_id}/outcome"),
    (("agent", "memory", "list"), "GET", "/api/v1/agents/{agent_id}/memories"),
    (("agent", "credential", "list"), "GET", "/api/v1/agents/{agent_id}/credentials"),
    (("agent", "profile", "show"), "GET", "/api/v1/agents/{agent_id}/execution-profile"),
    (("agent", "schedule", "list"), "GET", "/api/v1/agents/{slug}/schedules"),
    (("agent", "approvals", "list"), "GET", "/api/v1/agents/{agent_id}/tool-approvals"),
    (("agent", "trigger", "list"), "GET", "/api/v1/agents/{slug}/triggers"),
    (("agent", "trigger", "deliveries"), "GET", "/api/v1/agents/{slug}/triggers/{trigger_id}/deliveries"),
    (("agent", "voice-settings"), "PUT", "/api/v1/agents/{agent_id}/voice-settings"),
    (("agent", "instruction-artifact"), "PUT", "/api/v1/agents/{agent_id}/instruction-artifact"),
    (("agent", "instruction-artifact"), "DELETE", "/api/v1/agents/{agent_id}/instruction-artifact"),
    (("wallet", "mandate", "create"), "POST", "/api/v1/wallet/mandates"),
    (("wallet", "mandate", "update"), "PATCH", "/api/v1/wallet/mandates/{mandate_id}"),
    (("wallet", "mandate", "revoke"), "DELETE", "/api/v1/wallet/mandates/{mandate_id}"),
    (("admin", "wallet", "mandate", "revoke"), "PUT", "/api/v1/wallet/finance/mandates/{mandate_id}/revocation"),
]


SWITCH_GATED = [
    (("agent", "create"), "POST", "/api/v1/agents"),
    (("agent", "duplicate"), "POST", "/api/v1/agents/{agent_id}/duplicate"),
]


def _help(path: tuple[str, ...]) -> str:
    result = runner.invoke(app, [*path, "--help"], env={"COLUMNS": "200", "NO_COLOR": "1"})
    assert result.exit_code == 0, result.output
    return " ".join(re.sub(r"[│╭╮╰╯─]", " ", result.output).split())


def _requires_session(dependant) -> bool:
    if dependant.call is require_session_token:
        return True
    return any(_requires_session(sub) for sub in dependant.dependencies)


def _route(shared_app, method: str, path: str):
    for route in shared_app.routes:
        if getattr(route, "path", None) == path and method in (getattr(route, "methods", None) or ()):
            return route
    raise AssertionError(f"no route {method} {path}")


@pytest.mark.parametrize(
    ("command", "method", "path"), SESSION_ONLY, ids=lambda v: " ".join(v) if isinstance(v, tuple) else None
)
def test_session_only_command_help_names_web_sign_in(command, method, path):
    assert NOTE in _help(command)


@pytest.mark.parametrize(
    ("command", "method", "path"), PAT_CAPABLE, ids=lambda v: " ".join(v) if isinstance(v, tuple) else None
)
def test_pat_capable_command_help_does_not_claim_web_sign_in(command, method, path):
    assert "interactive (web) sign-in" not in _help(command)


@pytest.mark.parametrize(
    ("command", "method", "path"),
    SESSION_ONLY + PAT_CAPABLE,
    ids=lambda v: " ".join(v) if isinstance(v, tuple) else None,
)
def test_label_matches_the_server_dependency(shared_app, command, method, path):
    assert _requires_session(_route(shared_app, method, path).dependant) is ((command, method, path) in SESSION_ONLY)


@pytest.mark.parametrize(
    ("command", "method", "path"), SWITCH_GATED, ids=lambda v: " ".join(v) if isinstance(v, tuple) else None
)
def test_switch_gated_command_help_names_both_credentials(shared_app, command, method, path):
    text = _help(command)
    assert "personal token" in text and "interactive (web) sign-in" in text
    assert any(sub.call is require_agent_creator for sub in _route(shared_app, method, path).dependant.dependencies)
