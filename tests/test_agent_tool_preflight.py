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


def test_the_agent_detail_counts_the_withheld_tools_for_the_grantee_on_docker(seeded_app, monkeypatch):
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    seed = _seed()
    client = seeded_app["client"]
    as_grantee = client.get(
        f"/api/v1/agents/{seed['agent']['id']}", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert as_grantee.status_code == 200, as_grantee.text
    body = as_grantee.json()
    assert body["mine"] is False
    assert body["tools_check"] == "ok" and body["tools_engine"] == "docker"
    assert body["tools_unavailable"] == [] and body["tools_hidden_unavailable"] == 1


def test_the_persona_tells_the_model_up_front(seeded_app, monkeypatch):
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    from app.chat.agent_profile import build_profile
    from app.chat.types import Surface

    seed = _seed()
    users_repo().create(id="caller_persona", email="caller_persona@test.com", name="Caller")
    for_caller = build_profile(seed["agent"], surface=Surface.API, user_email="analyst@test.com")
    for_owner = build_profile(seed["agent"], surface=Surface.API, user_email=f"{seed['owner_id']}@test.com")
    assert for_caller is not None and for_owner is not None
    assert "## Passthrough tools, checked at run start" in for_caller.claude_md
    assert seed["exposed"] not in for_caller.claude_md
    assert "1 more tool is unavailable" in for_caller.claude_md
    assert "not this agent's owner" not in for_caller.claude_md
    assert "## Passthrough tools, checked at run start" in for_owner.claude_md
    assert seed["exposed"] in for_owner.claude_md
    assert "needs approval" in for_owner.claude_md


def test_the_durable_response_and_the_polled_job_carry_the_snapshot_from_the_worker_result():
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
    snapshot = {
        "tools_label": "Passthrough tools, checked at run start",
        "tools_check": "ok",
        "tools_checked_at": "2026-10-09T10:00:00+00:00",
        "tools_unavailable": withheld,
        "tools_limited": [{"tool_id": "u", "name": "n", "code": "approval_required"}],
        "tools_hidden_unavailable": 3,
    }
    job = {
        "id": "job-1",
        "status": "done",
        "payload_json": {"result": {"answer": "ok", "session_id": "c1", "usage": {}, **snapshot}},
        "error": None,
    }
    status, body = _durable_sync_response(job, {"id": "a", "slug": "x"}, "req", None, Response())
    assert status == 200
    assert {key: body[key] for key in snapshot} == snapshot
    assert {key: _serialize_job(job)["result"][key] for key in snapshot} == snapshot
    bare = {**job, "payload_json": {"result": {"answer": "ok", "session_id": "c1", "usage": {}}}}
    bare_body = _durable_sync_response(bare, {"id": "a", "slug": "x"}, "req", None, Response())[1]
    assert not any(key.startswith("tools_") for key in bare_body)


def _kai(monkeypatch):
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "kai")


def _toolset(**kwargs):
    from src.agent_tool_preflight import ToolsetOut

    base = {"engine": "kai", "surface": "api", "checked_at": "2026-10-09T10:00:00+00:00", "check": "ok"}
    return ToolsetOut(**{**base, **kwargs})


def _tool_row(status, code, name="t1"):
    from src.agent_tool_preflight import ToolRowOut

    return ToolRowOut(
        tool_id=f"s.{name}",
        name=name,
        source_id="s",
        source_name="Runner",
        mutating=True,
        status=status,
        code=code,
        message=f"message for {code}",
        remedy=f"remedy for {code}",
    )


def test_the_snapshot_separates_limited_from_unavailable_and_carries_the_hidden_count():
    from src.agent_tool_preflight import TOOLS_LABEL, snapshot_from_toolset

    snapshot = snapshot_from_toolset(
        _toolset(
            tools=[
                _tool_row("available", None, "ok_tool"),
                _tool_row("limited", "approval_required", "write_tool"),
                _tool_row("unavailable", "no_grant_for_you", "locked_tool"),
            ],
            hidden_unavailable=4,
        )
    )
    assert snapshot["tools_label"] == TOOLS_LABEL == "Passthrough tools, checked at run start"
    assert snapshot["tools_check"] == "ok" and snapshot["tools_checked_at"]
    assert [t["name"] for t in snapshot["tools_limited"]] == ["write_tool"]
    assert snapshot["tools_limited"][0]["code"] == "approval_required"
    assert [t["name"] for t in snapshot["tools_unavailable"]] == ["locked_tool"]
    assert snapshot["tools_unavailable"][0]["reason"] == "no_grant_for_you"
    assert "message for no_grant_for_you" in snapshot["tools_unavailable"][0]["detail"]
    assert snapshot["tools_hidden_unavailable"] == 4


def test_the_owner_gets_a_snapshot_too_and_is_evaluated_as_the_owner(monkeypatch):
    from src.agent_tool_preflight import run_start_toolset

    seen = {}

    def fake(agent, **kwargs):
        seen.update(kwargs)
        return _toolset(tools=[_tool_row("limited", "approval_required")])

    monkeypatch.setattr("src.agent_tool_preflight.resolve_agent_toolset", fake)
    snapshot = run_start_toolset({"id": "a", "owner_user_id": "u1"}, "u1", "api")
    assert seen["viewer"] == "owner" and seen["surface"] == "api" and seen["evaluated_user_id"] == "u1"
    assert [t["code"] for t in snapshot["tools_limited"]] == ["approval_required"]
    run_start_toolset({"id": "a", "owner_user_id": "u1"}, "u2", "interactive")
    assert seen["viewer"] == "person"
    assert run_start_toolset({"id": "a", "owner_user_id": "u1"}, None) is None


def test_a_failed_check_is_a_failed_snapshot_in_every_consumer(seeded_app, monkeypatch):
    from app.chat.agent_profile import build_profile
    from app.chat.types import Surface
    from cli.tool_preflight_text import toolset_lines
    from src.agent_tool_preflight import run_start_toolset, toolset_prompt_section

    _kai(monkeypatch)
    monkeypatch.setattr("src.agent_tool_preflight._resolve_engine", lambda *_a: 1 / 0)
    seed = _seed()
    snapshot = run_start_toolset(seed["agent"], seed["owner_id"], "api")
    assert snapshot["tools_check"] == "failed"
    assert snapshot["tools_unavailable"] == [] and snapshot["tools_limited"] == []
    assert "check failed" in " ".join(toolset_lines(snapshot))
    assert "unknown" in toolset_prompt_section(snapshot)
    persona = build_profile(seed["agent"], surface=Surface.API, user_email=f"{seed['owner_id']}@test.com")
    assert persona is not None and "failed when this conversation started" in persona.claude_md


def test_the_docker_engine_snapshot_for_an_owner_is_a_real_check_naming_the_approval_it_needs(seeded_app, monkeypatch):
    from cli.tool_preflight_text import toolset_lines
    from src.agent_tool_preflight import run_start_toolset, toolset_prompt_section

    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    seed = _seed()
    snapshot = run_start_toolset(seed["agent"], seed["owner_id"], "api")
    assert snapshot["tools_check"] == "ok" and snapshot["tools_engine"] == "docker"
    assert [t["code"] for t in snapshot["tools_limited"]] == ["approval_required"]
    assert snapshot["tools_unavailable"] == []
    assert toolset_lines(snapshot)
    assert "needs approval" in toolset_prompt_section(snapshot)


def test_the_prompt_names_limited_and_unavailable_tools_apart():
    from src.agent_tool_preflight import snapshot_from_toolset, toolset_prompt_section

    text = toolset_prompt_section(
        snapshot_from_toolset(
            _toolset(
                tools=[
                    _tool_row("limited", "approval_required", "write_tool"),
                    _tool_row("unavailable", "no_grant_for_you", "locked_tool"),
                ],
                hidden_unavailable=2,
            )
        )
    )
    unavailable_part, limited_part = text.split("Limited (listed, but a call may be refused):")
    assert "locked_tool" in unavailable_part and "write_tool" not in unavailable_part
    assert "write_tool" in limited_part and "do not call them" not in limited_part
    assert "2 more tools are unavailable" in text
    assert "not this agent's owner" not in text


def test_the_section_is_empty_when_nothing_is_withheld():
    from src.agent_tool_preflight import snapshot_from_toolset, toolset_prompt_section

    assert toolset_prompt_section(None) == ""
    assert toolset_prompt_section(snapshot_from_toolset(_toolset())) == ""


def test_one_snapshot_is_taken_per_chat_and_reused(monkeypatch):
    from app.chat.toolset_snapshot import snapshot_for_chat

    calls = []

    def fake(agent, **kwargs):
        calls.append(kwargs)
        return _toolset(tools=[_tool_row("limited", "approval_required")])

    monkeypatch.setattr("src.agent_tool_preflight.resolve_agent_toolset", fake)
    chat_id = f"chat-{uuid.uuid4().hex}"
    agent = {"id": "a", "owner_user_id": "u1"}
    first = snapshot_for_chat(chat_id, agent, "u1", "api")
    second = snapshot_for_chat(chat_id, agent, "u1", "api")
    assert first == second and len(calls) == 1
    assert snapshot_for_chat(f"chat-{uuid.uuid4().hex}", None, "u1", "api") is None


def test_the_worker_attaches_the_snapshot_for_the_caller(seeded_app, monkeypatch):
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    from app.worker.kinds import _toolset_for_run

    seed = _seed()
    chat_id = f"chat-{uuid.uuid4().hex}"
    result = _toolset_for_run({"agent_id": seed["agent"]["id"], "owner_user_id": seed["caller_id"]}, chat_id)
    assert result["tools_check"] == "ok" and result["tools_engine"] == "docker"
    assert result["tools_unavailable"] == [] and result["tools_hidden_unavailable"] == 1
    assert _toolset_for_run({}, f"chat-{uuid.uuid4().hex}") == {}


def test_a_failing_agent_lookup_never_fails_the_finished_run_and_stays_visible(monkeypatch):
    from app.worker.kinds import _toolset_for_run

    class Broken:
        def get_by_id(self, agent_id):
            raise RuntimeError("database away")

    monkeypatch.setattr("src.repositories.agents_repo", lambda: Broken())
    result = _toolset_for_run({"agent_id": "a", "owner_user_id": "u"}, f"chat-{uuid.uuid4().hex}")
    assert result["tools_check"] == "failed"


def test_the_session_create_response_carries_the_snapshot(seeded_app, monkeypatch):
    monkeypatch.setattr("src.agent_tool_preflight.current_engine", lambda: "docker")
    from types import SimpleNamespace

    from app.api.chat import _run_start_toolset
    from app.chat.types import Surface

    seed = _seed()
    session = SimpleNamespace(
        id=f"chat-{uuid.uuid4().hex}", agent_id=seed["agent"]["id"], surface=Surface.WEB, user_email="analyst@test.com"
    )
    snapshot = _run_start_toolset(session, {"id": seed["caller_id"]})
    assert snapshot["tools_label"] == "Passthrough tools, checked at run start"
    assert snapshot["tools_check"] == "ok" and snapshot["tools_hidden_unavailable"] == 1
    assert _run_start_toolset(SimpleNamespace(id="c", agent_id=None, surface=Surface.WEB), {"id": "u"}) is None


def test_the_cli_prints_the_warning_with_the_label_and_the_hidden_count():
    import typer

    from cli.commands.agent import _print_toolset_warning
    from tests._cli import CliRunner

    app = typer.Typer()

    @app.command()
    def show():
        _print_toolset_warning(
            {
                "tools_label": "Passthrough tools, checked at run start",
                "tools_check": "ok",
                "tools_checked_at": "2026-10-09T10:00:00+00:00",
                "tools_unavailable": [
                    {"name": "runner_create_run", "source_name": "Runner", "reason": "no_grant", "detail": "no grant"}
                ],
                "tools_limited": [
                    {"name": "write_tool", "source_name": "Runner", "code": "approval_required", "message": "m", "remedy": "r"}
                ],
                "tools_hidden_unavailable": 2,
            }
        )

    out = CliRunner().invoke(app, []).output
    assert "Warning: Passthrough tools, checked at run start" in out
    assert "runner_create_run (Runner): no grant" in out
    assert "write_tool (Runner): m r" in out
    assert "2 more tools unavailable" in out


def test_the_cli_says_so_when_the_check_failed_and_stays_quiet_when_not_supported():
    from cli.tool_preflight_text import toolset_lines

    failed = toolset_lines({"tools_check": "failed", "tools_check_message": "The tools could not be checked"})
    assert failed and "check failed" in failed[0]
    assert toolset_lines({"tools_check": "not_supported"}) == ["Tool availability not checked for this engine"]
    assert toolset_lines({"tools_check": "ok"}) == []


def test_the_cli_names_neither_a_tool_nor_a_connection_the_caller_cannot_see():
    from cli.tool_preflight_text import toolset_lines

    lines = toolset_lines(
        {
            "tools_check": "ok",
            "tools_unavailable": [{"name": None, "source_name": None, "reason": "source_hidden", "detail": "hidden"}],
        }
    )
    assert "    - a tool (a connection you cannot see): hidden" in lines


def test_the_list_never_resolves_a_snapshot_per_row(seeded_app, monkeypatch):
    seed = _seed()
    calls = []
    monkeypatch.setattr("app.api.agents_admin.run_start_toolset", lambda *a, **k: calls.append(a) or {"tools_check": "ok"})
    client = seeded_app["client"]
    headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    listed = client.get("/api/v1/agents", headers=headers)
    row = next(r for r in listed.json()["data"] if r["id"] == seed["agent"]["id"])
    assert calls == [] and "tools_check" not in row
    assert [t["source_id"] for t in row["tools_unavailable"]] == [seed["source_id"]]
    detail = client.get(f"/api/v1/agents/{seed['agent']['id']}", headers=headers)
    assert detail.json()["tools_check"] == "ok" and len(calls) == 1
