from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.chat import tool_approvals
from app.chat.artifact_chat import ARTIFACT_DISCUSS_SLUG
from src.agent_action_policy import ACTION_MODE_PROFILE
from src.repositories import audit_repo, mcp_sources_repo, tool_registry_repo
from src.repositories.tool_registry import PASSTHROUGH
from tests.test_agent_toolset_docker import _approval_world, _docker_view, _only_tool, _vault_key
from tests.test_chat_manager import _approval_decisions_written
from tests.test_chat_unattended_approvals import (
    _ALLOWED,
    _UNATTENDED,
    _api_live,
    _mcp_approval_frame,
    _pump_one_frame,
    _reset_coordination,
    _web_live,
    manager,
)

_reset_coordination = _reset_coordination
_vault_key = _vault_key
manager = manager

SWITCH = "chat_passthrough_read_only_autoallow"
TOOL_ID = "src_crm.crm_query"
QUALIFIED = "mcp__agnes__Keboola_CRM.crm_query"
FOUNDATION = "mcp__agnes-foundation__crm_query"
GRANT = f"read_only_tool:{TOOL_ID}"
SHARE_TOOL_ID = "src_crm.sharepoint_search"


def _register(tool_id: str, source_id: str, source_name: str, name: str = "crm_query", **fields) -> None:
    mcp_sources_repo().upsert(id=source_id, name=source_name, transport="http", url=f"https://{source_id}.example.com")
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=name,
        exposed_name=name,
        mode=PASSTHROUGH,
        **{"mutating": True, **fields},
    )


@pytest.fixture
def world(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("admin_read_only is stored only in Postgres")
    from app import switches

    flags = {SWITCH: True}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    _register(TOOL_ID, "src_crm", "Keboola_CRM")
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}

    def put(body: dict, tool_id: str = TOOL_ID) -> None:
        response = seeded_app_both["client"].put(f"/api/admin/mcp-tools/{tool_id}", json=body, headers=headers)
        assert response.status_code == 200, response.text

    def mark(mutating: bool, tool_id: str = TOOL_ID) -> None:
        put({"mutating": mutating}, tool_id)

    return {"flags": flags, "mark": mark, "put": put}


def _auto_allowed_grants() -> list[str]:
    rows, _ = audit_repo().query(action="chat.approval_auto_allowed", limit=10)
    params = [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]
    return [p["grant_key"] for p in params]


@pytest.mark.parametrize("tool", [QUALIFIED, FOUNDATION], ids=["source-qualified", "foundation"])
def test_a_tool_an_admin_marked_read_only_runs_without_a_card(manager, world, tool):
    world["mark"](False)

    async def _run():
        live = await _web_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(tool=tool))
        assert _approval_decisions_written(live.handle) == _ALLOWED
        assert live.pending_approvals == {}

    asyncio.run(_run())
    assert _auto_allowed_grants() == [GRANT]


def test_an_unattended_run_gets_allow_instead_of_the_unattended_deny(manager, world):
    world["mark"](False)

    async def _run():
        live = await _api_live(manager, agent_id=None)
        await _pump_one_frame(manager, live, _mcp_approval_frame(tool=QUALIFIED))
        assert _approval_decisions_written(live.handle) == _ALLOWED

    asyncio.run(_run())
    assert _auto_allowed_grants() == [GRANT]


def _share_named_tool_marked(world) -> None:
    _register(SHARE_TOOL_ID, "src_crm", "Keboola_CRM", name="sharepoint_search")
    world["mark"](False, SHARE_TOOL_ID)


def _second_source_marked(world) -> None:
    world["mark"](False)
    _register("src_other.crm_query", "src_other", "Other_CRM")
    world["mark"](False, "src_other.crm_query")


@pytest.mark.parametrize(
    "setup,tool",
    [
        (lambda w: None, FOUNDATION),
        (lambda w: _register(TOOL_ID, "src_crm", "Keboola_CRM", mutating=False, read_only_hint=True), QUALIFIED),
        (lambda w: _register(TOOL_ID, "src_crm", "Keboola_CRM", mutating=False, admin_read_only=False), FOUNDATION),
        (_second_source_marked, FOUNDATION),
        (lambda w: w["mark"](False), "mcp__workspace__crm_query"),
        (lambda w: w["mark"](False), "mcp__plugin_crm__Keboola_CRM.crm_query"),
        (lambda w: (w["mark"](False), w["flags"].update({SWITCH: False})), QUALIFIED),
        (_share_named_tool_marked, "mcp__agnes__Keboola_CRM.sharepoint_search"),
        (lambda w: (w["mark"](False), w["put"]({"admin_read_only": False})), QUALIFIED),
    ],
    ids=[
        "mutating",
        "read-only-only-by-its-own-server",
        "admin-mark-false",
        "two-sources-expose-the-name",
        "same-name-on-a-workspace-server",
        "same-name-on-a-plugin-server",
        "switch-off",
        "name-that-always-counts-as-sharing",
        "mark-taken-back-tool-still-non-mutating",
    ],
)
def test_anything_but_one_admin_marked_tool_keeps_the_card(manager, world, setup, tool):
    setup(world)
    assert tool_approvals.read_only_frame_resolver()(tool) is None

    async def _run():
        attended = await _web_live(manager)
        await _pump_one_frame(manager, attended, _mcp_approval_frame(tool=tool), expect_decision=False)
        assert "appr-1" in attended.pending_approvals
        assert _approval_decisions_written(attended.handle) == []
        unattended = await _api_live(manager, agent_id=None)
        await _pump_one_frame(manager, unattended, _mcp_approval_frame(tool=tool))
        assert _approval_decisions_written(unattended.handle) == _UNATTENDED

    asyncio.run(_run())
    assert _auto_allowed_grants() == []


@pytest.mark.parametrize(
    "profile,shadowed,extra,allowed",
    [
        (None, False, {}, True),
        (ACTION_MODE_PROFILE, False, {}, False),
        (None, True, {}, False),
        (None, False, {"plan": "1. read the pipeline"}, False),
        (ARTIFACT_DISCUSS_SLUG, False, {}, False),
        (None, False, {"arguments": {"query": "select 1", "visibility": "public"}}, False),
    ],
    ids=["positive-control", "action-mode", "shadowed-approvals", "plan-card", "artifact-profile", "critical-call"],
)
def test_the_existing_exclusions_keep_the_card_for_a_read_only_tool(manager, world, profile, shadowed, extra, allowed):
    world["mark"](False)

    async def _run():
        live = await _web_live(manager)
        live.profile = profile
        live.approvals_shadowed = shadowed
        assert await manager._allow_without_prompt(live, _mcp_approval_frame(tool=FOUNDATION, **extra)) is allowed
        assert _approval_decisions_written(live.handle) == (_ALLOWED if allowed else [])

    asyncio.run(_run())


def test_a_registry_change_between_two_calls_takes_effect_on_the_next_call(manager, world):
    async def _run():
        live = await _web_live(manager)
        decisions = []
        for request_id, mutating in (("appr-1", False), ("appr-2", True), ("appr-3", False)):
            world["mark"](mutating)
            frame = _mcp_approval_frame(tool=FOUNDATION, request_id=request_id)
            decisions.append(await manager._allow_without_prompt(live, frame))
        assert decisions == [True, False, True]
        assert [d["request_id"] for d in _approval_decisions_written(live.handle)] == ["appr-1", "appr-3"]

    asyncio.run(_run())


@pytest.mark.parametrize(
    "switch,expected", [(True, ("available", None, False)), (False, ("limited", "approval_required", False))]
)
def test_the_docker_tool_check_reports_an_admin_marked_tool_as_not_asking(world, _vault_key, switch, expected):
    owner, agent, tool_id, _ = _approval_world(mutating=True)
    world["mark"](False, tool_id)
    world["flags"][SWITCH] = switch
    tool = _only_tool(_docker_view(agent, owner, surface="api"))
    assert (tool.status, tool.code, tool.asks_approval) == expected
