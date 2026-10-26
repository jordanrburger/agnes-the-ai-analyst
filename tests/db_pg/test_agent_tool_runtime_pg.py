from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset
from pydantic_ai.toolsets.abstract import ToolsetTool

from tests.db_pg._personal_agent_wake_util import install_runtime_client, reply, text, tool

pytestmark = pytest.mark.pg_only


class FakeAgnes(AbstractToolset[None]):
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    @property
    def id(self) -> str:
        return "agnes"

    async def get_tools(self, ctx: Any) -> dict[str, ToolsetTool[None]]:
        from app.chat.tool_runtime_turn import _ARGS_VALIDATOR

        tools = {"catalog": True, "artifact_publish": False}
        return {
            name: ToolsetTool(
                toolset=self,
                tool_def=ToolDefinition(
                    name=name, parameters_json_schema={"type": "object"}, metadata={"read_only": read_only}
                ),
                max_retries=1,
                args_validator=_ARGS_VALIDATOR,
            )
            for name, read_only in tools.items()
        }

    async def call_tool(self, name: str, tool_args: dict, ctx: Any, tool: ToolsetTool[None]) -> Any:
        self.calls.append(name)
        return "orders, customers, invoices"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(seeded_app_both, monkeypatch):
    from app.api import agent_runtime
    from app.chat import tool_runtime_turn
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    calls: list[str] = []
    monkeypatch.setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    monkeypatch.setattr(tool_runtime_turn, "AgnesToolset", lambda url, session_id: FakeAgnes(calls))
    return SimpleNamespace(client=seeded_app_both["client"], token=seeded_app_both["analyst_token"], calls=calls)


def _agent(env, **extra) -> dict:
    body = {"name": "Reporter", "system_prompt": "You report on the data.", "runtime": "tools", **extra}
    created = env.client.post("/api/v1/agents", json=body, headers=_auth(env.token))
    assert created.status_code == 201, created.text
    assert created.json()["effective_runtime"] == "tools"
    return created.json()


def _ask(env, agent: dict):
    return env.client.post(
        f"/api/v1/agents/{agent['slug']}/responses", json={"input": "Which tables are there?"}, headers=_auth(env.token)
    )


def _run(env, agent: dict) -> dict:
    listed = env.client.get(f"/api/v1/agents/{agent['slug']}/runs", headers=_auth(env.token))
    assert listed.status_code == 200, listed.text
    (row,) = listed.json()["data"]
    return row


def test_a_tools_agent_answers_in_process_and_leaves_its_run_and_transcript(env, monkeypatch):
    from src.repositories import chat_message_repo, llm_usage_repo

    requests = install_runtime_client(
        monkeypatch, [reply(tool("catalog", "t1")), reply(text("There are three tables."))]
    )
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    body = answered.json()
    assert body["answer"] == "There are three tables."
    assert env.calls == ["catalog"]
    assert len(requests) == 2
    assert "## How this run works" in requests[0]["system"][0]["text"]
    session = body["session_id"]
    roles = [m.role for m in chat_message_repo().list_messages(session)]
    assert roles == ["user", "assistant"]
    parts = chat_message_repo().list_messages(session)[-1].parts
    assert [p.get("tool") for p in parts if p["type"] == "tool"] == ["mcp__host__catalog"]
    assert len(llm_usage_repo().list_for_session(session, limit=10)) == 2
    run = _run(env, agent)
    assert (run["status"], run["session_id"], run["end_reason"]) == ("succeeded", session, "completed")


def test_a_write_tool_nobody_approved_is_refused_and_the_run_needs_its_owner(env, monkeypatch):
    install_runtime_client(
        monkeypatch,
        [reply(tool("artifact_publish", "t1", artifact_id="a1")), reply(text("I could not publish it."))],
    )
    agent = _agent(env)

    answered = _ask(env, agent)

    assert answered.status_code == 200, answered.text
    assert env.calls == []
    run = _run(env, agent)
    assert run["status"] == "needs_attention"
    assert "artifact_publish" in (run.get("attention_reason") or "")


def test_an_exhausted_monthly_budget_stops_the_run_before_any_model_call(env, monkeypatch):
    from src.repositories import llm_usage_repo

    requests = install_runtime_client(monkeypatch, [reply(text("unreachable"))])
    agent = _agent(env, token_budget_monthly=50)
    llm_usage_repo().insert_batch(
        [
            {
                "id": "u-prior",
                "agent_id": agent["id"],
                "user_id": "analyst1",
                "model": "claude-haiku-5-5",
                "input_tokens": 80,
            }
        ]
    )

    answered = _ask(env, agent)

    assert answered.status_code == 502, answered.text
    assert answered.json()["code"] == "budget_exhausted"
    assert requests == []
    run = _run(env, agent)
    assert (run["status"], run["end_reason"]) == ("failed", "budget_exhausted")
