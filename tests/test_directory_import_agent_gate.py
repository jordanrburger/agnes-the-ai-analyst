from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import admin_directory_imports as imports
from app.auth.session_principal import AgentPrincipal


def _agent() -> AgentPrincipal:
    return AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="u1",
        owner_email="boss@x.com",
        intersection={},
    )


def test_an_agent_run_may_plan_for_an_admin_owner_but_never_apply(monkeypatch):
    monkeypatch.setattr(imports, "is_user_admin", lambda user_id, conn=None: user_id == "u1")
    planner = imports.require_admin_or_agent_planner(user=_agent(), conn=None)
    assert (planner["id"], planner["planned_by_agent"]) == ("u1", "agent a1")

    with pytest.raises(HTTPException) as refused:
        imports.require_admin_to_apply("plan-7", user=_agent(), conn=None)
    assert refused.value.status_code == 403
    assert refused.value.detail["message"] == "Ask an admin to apply plan plan-7."


def test_an_agent_run_whose_owner_is_not_an_admin_may_not_plan(monkeypatch):
    monkeypatch.setattr(imports, "is_user_admin", lambda user_id, conn=None: False)
    with pytest.raises(HTTPException) as refused:
        imports.require_admin_or_agent_planner(user=_agent(), conn=None)
    assert refused.value.status_code == 403
