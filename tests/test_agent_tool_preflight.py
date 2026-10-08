from __future__ import annotations

import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.repositories import (
    agents_repo,
    mcp_sources_repo,
    per_user_secrets_repo,
    resource_grants_repo,
    tool_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.tool_registry import PASSTHROUGH


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


def _seed(*, caller_id: str = "analyst1", colleague_granted: bool = False, scope: str = "per_user") -> dict:
    tag = uuid.uuid4().hex[:8]
    owner_id = f"owner_{tag}"
    users_repo().create(id=owner_id, email=f"{owner_id}@test.com", name="Owner")
    tool_group = user_groups_repo().create(name=f"runners-{tag}", description="tool group")
    user_group_members_repo().add_member(owner_id, tool_group["id"], source="admin")
    if colleague_granted:
        user_group_members_repo().add_member(caller_id, tool_group["id"], source="admin")
    source_id = f"src_{tag}"
    mcp_sources_repo().upsert(
        id=source_id, name=f"Runner {tag}", transport="stdio", command="/bin/true", args=[], scope=scope
    )
    tool_id = f"{source_id}.create_run"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="create_run",
        exposed_name=f"runner_create_run_{tag}",
        mode=PASSTHROUGH,
    )
    tools.add_grant(tool_id, tool_group["id"])
    per_user_secrets_repo().upsert(source_id, owner_id, "owner-personal-token")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Hackathon Runner",
        slug=f"runner-{tag}",
        system_prompt="You launch images on the runner.",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    share = user_groups_repo().create(name=f"share-{tag}", description="agent share")
    user_group_members_repo().add_member(caller_id, share["id"], source="admin")
    resource_grants_repo().create(share["id"], "agent", agent_id, assigned_by=owner_id)
    return {
        "owner_id": owner_id,
        "caller_id": caller_id,
        "agent": agents_repo().get_by_id(agent_id),
        "tool_id": tool_id,
        "exposed": f"runner_create_run_{tag}",
        "source_id": source_id,
    }


def _modes(monkeypatch, modes: dict[str, str]) -> None:
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "agent_sign_in_modes", lambda agent_id: dict(modes))


def test_a_caller_without_the_tools_grant_is_told_which_tool_and_why(seeded_app):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed()
    (withheld,) = tools_unavailable_to_caller(seed["agent"], seed["caller_id"])
    assert withheld["name"] is None and withheld["tool_id"] is None
    assert withheld["source_id"] == seed["source_id"]
    assert withheld["source_name"].startswith("Runner ")
    assert withheld["reason"] == "no_grant"
    assert "ask an admin" in withheld["detail"]


def test_a_connection_kept_to_its_owner_reads_owner_only(seeded_app, monkeypatch):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed(colleague_granted=True)
    _modes(monkeypatch, {seed["source_id"]: "owner_only"})
    (withheld,) = tools_unavailable_to_caller(seed["agent"], seed["caller_id"])
    assert withheld["reason"] == "owner_only"
    assert withheld["name"] == seed["exposed"]


def test_a_connection_hidden_from_the_caller_is_not_named(seeded_app, monkeypatch):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed()
    monkeypatch.setattr("app.api.mcp_policy.mcp_source_is_visible_to", lambda user_id, source_id: False)
    (withheld,) = tools_unavailable_to_caller(seed["agent"], seed["caller_id"])
    assert withheld["reason"] == "source_hidden"
    assert withheld["name"] is None and withheld["source_name"] is None
    assert withheld["tool_id"] is None and withheld["source_id"] is None


def test_an_admin_reading_someone_elses_agent_sees_the_names(seeded_app):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed(caller_id="admin1")
    (withheld,) = tools_unavailable_to_caller(seed["agent"], "admin1")
    assert withheld["reason"] == "no_grant"
    assert withheld["name"] == seed["exposed"] and withheld["tool_id"] == seed["tool_id"]
    assert withheld["source_id"] == seed["source_id"]


def test_a_granted_colleague_and_the_owner_have_nothing_withheld(seeded_app):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed(colleague_granted=True)
    assert tools_unavailable_to_caller(seed["agent"], seed["caller_id"]) == []
    assert tools_unavailable_to_caller(seed["agent"], seed["owner_id"]) == []


def test_a_shared_login_connection_is_never_withheld(seeded_app):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed(scope="shared")
    assert tools_unavailable_to_caller(seed["agent"], seed["caller_id"]) == []


def test_a_resolver_failure_withholds_nothing_rather_than_failing_the_read(seeded_app, monkeypatch):
    from src.agent_tool_preflight import tools_unavailable_to_caller

    seed = _seed()
    monkeypatch.setattr("app.api.mcp_passthrough._visible_passthrough_tools", lambda *_a: 1 / 0)
    assert tools_unavailable_to_caller(seed["agent"], seed["caller_id"]) == []


def test_the_agent_detail_names_the_withheld_tools_for_the_grantee_only(seeded_app):
    seed = _seed()
    client = seeded_app["client"]
    as_grantee = client.get(
        f"/api/v1/agents/{seed['agent']['id']}", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert as_grantee.status_code == 200, as_grantee.text
    body = as_grantee.json()
    assert body["mine"] is False
    assert [t["source_id"] for t in body["tools_unavailable"]] == [seed["source_id"]]
    assert body["tools_unavailable"][0]["reason"] == "no_grant"
    assert body["tools_unavailable"][0]["name"] is None and body["tools_unavailable"][0]["tool_id"] is None

    listed = client.get("/api/v1/agents", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
    row = next(r for r in listed.json()["data"] if r["id"] == seed["agent"]["id"])
    assert [t["source_id"] for t in row["tools_unavailable"]] == [seed["source_id"]]


def test_the_persona_tells_the_model_up_front(seeded_app):
    from app.chat.agent_profile import build_profile
    from app.chat.types import Surface

    seed = _seed()
    users_repo().create(id="caller_persona", email="caller_persona@test.com", name="Caller")
    for_caller = build_profile(seed["agent"], surface=Surface.API, user_email="analyst@test.com")
    for_owner = build_profile(seed["agent"], surface=Surface.API, user_email=f"{seed['owner_id']}@test.com")
    assert for_caller is not None and for_owner is not None
    assert "Tools this agent lists that the current user cannot use" in for_caller.claude_md
    assert seed["exposed"] not in for_caller.claude_md
    assert "- a tool (Runner " in for_caller.claude_md
    assert "Do not call them" in for_caller.claude_md
    assert "cannot use" not in for_owner.claude_md


def test_the_durable_response_and_the_polled_job_carry_the_list_from_the_worker_result():
    from fastapi import Response

    from app.api.agent_runtime import _durable_sync_response, _serialize_job

    withheld = [
        {
            "tool_id": "t",
            "name": "runner_create_run",
            "source_id": "s",
            "source_name": "Runner",
            "reason": "no_grant",
            "detail": "d",
        }
    ]
    job = {
        "id": "job-1",
        "status": "done",
        "payload_json": {"result": {"answer": "ok", "session_id": "c1", "usage": {}, "tools_unavailable": withheld}},
        "error": None,
    }
    status, body = _durable_sync_response(job, {"id": "a", "slug": "x"}, "req", None, Response())
    assert status == 200 and body["tools_unavailable"] == withheld
    assert _serialize_job(job)["result"]["tools_unavailable"] == withheld
    bare = {**job, "payload_json": {"result": {"answer": "ok", "session_id": "c1", "usage": {}}}}
    assert "tools_unavailable" not in _durable_sync_response(bare, {"id": "a", "slug": "x"}, "req", None, Response())[1]


def test_the_worker_attaches_the_list_for_the_caller(seeded_app):
    from app.worker.kinds import _tools_unavailable_for_run

    seed = _seed()
    (withheld,) = _tools_unavailable_for_run({"agent_id": seed["agent"]["id"], "owner_user_id": seed["caller_id"]})
    assert withheld["source_id"] == seed["source_id"]
    assert _tools_unavailable_for_run({"agent_id": seed["agent"]["id"], "owner_user_id": seed["owner_id"]}) == []
    assert _tools_unavailable_for_run({}) == []


def test_a_failing_agent_lookup_never_fails_the_finished_run(monkeypatch):
    from app.worker.kinds import _tools_unavailable_for_run

    class Broken:
        def get_by_id(self, agent_id):
            raise RuntimeError("database away")

    monkeypatch.setattr("src.repositories.agents_repo", lambda: Broken())
    assert _tools_unavailable_for_run({"agent_id": "a", "owner_user_id": "u"}) == []


def test_the_section_is_empty_when_nothing_is_withheld():
    from src.agent_tool_preflight import unavailable_tools_section

    assert unavailable_tools_section([]) == ""


def test_the_cli_prints_the_warning_for_the_caller():
    from typer.testing import CliRunner

    from cli.commands.agent import _print_tools_unavailable

    runner = CliRunner()
    import typer

    app = typer.Typer()

    @app.command()
    def show():
        _print_tools_unavailable(
            {
                "tools_unavailable": [
                    {"name": "runner_create_run", "source_name": "Runner", "reason": "no_grant", "detail": "no grant"}
                ]
            }
        )

    out = runner.invoke(app, []).output
    assert "Warning: 1 tool of this agent is not available to you:" in out
    assert "runner_create_run (Runner): no grant" in out


def test_the_cli_names_neither_a_tool_nor_a_connection_the_caller_cannot_see():
    from cli.tool_preflight_text import unavailable_tools_lines

    (_, line) = unavailable_tools_lines(
        [{"name": None, "source_name": None, "reason": "source_hidden", "detail": "hidden"}]
    )
    assert line == "  - a tool (a connection you cannot see): hidden"
