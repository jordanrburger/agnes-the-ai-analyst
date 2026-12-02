from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat import approval_policy
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeWS, _wait_until
from tests.test_chat_manager import (
    _approval_decisions_written,
    _attach_fake_live_with_fake_handle,
    _make_workdir_mgr,
)

OWNER = {"id": "u-owner", "email": "owner@example.com"}


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def default_visibility(monkeypatch):
    state = {"value": "instance"}
    import app.instance_config as ic

    monkeypatch.setattr(ic, "artifacts_config", lambda: {"default_visibility": state["value"]})
    return state


@pytest.fixture
def artifact(monkeypatch):
    from app.artifacts import access

    row = {
        "id": "art-1",
        "owner_user_id": OWNER["id"],
        "visibility": "instance",
        "instance_audience": "shared",
        "status": "draft",
    }
    shares: dict = {"groups": [], "users": [], "read": []}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda token: dict(row) if token == "art-1" else None)
    monkeypatch.setattr(access, "human_id", lambda user: user["id"])
    monkeypatch.setattr(
        approval_policy,
        "_shared_with_anyone",
        lambda artifact_id: bool(shares["groups"] or shares["users"] or shares["read"]),
    )
    row["_shares"] = shares
    return row


def test_only_a_create_nobody_else_can_open_skips_the_prompt(default_visibility):
    assert approval_policy.skips_prompt("artifact_create", {"title": "Deck"}, OWNER)
    assert approval_policy.skips_prompt("artifact_create", {"visibility": "instance"}, OWNER)
    assert not approval_policy.skips_prompt("artifact_create", {"visibility": "public"}, OWNER)
    assert not approval_policy.skips_prompt(
        "artifact_create", {"visibility": "instance", "data_settings": {"data_mode": "viewer"}}, OWNER
    )
    assert approval_policy.skips_prompt("artifact_create", {"visibility": "instance", "data_settings": {}}, OWNER)
    assert not approval_policy.skips_prompt("artifact_share", {"artifact_id": "art-1"}, OWNER)
    assert not approval_policy.skips_prompt("artifact_create", {"title": "Deck"}, object())
    assert not approval_policy.skips_prompt("artifact_create", {"title": "Deck"}, None)
    default_visibility["value"] = "public"
    assert not approval_policy.skips_prompt("artifact_create", {"title": "Deck"}, OWNER)


def test_only_a_version_of_your_own_unshared_artifact_skips_the_prompt(artifact):
    assert approval_policy.skips_prompt("artifact_update", {"artifact_id": "art-1", "base_version": 1}, OWNER)
    other = {"id": "u-other", "email": "other@example.com"}
    assert not approval_policy.skips_prompt("artifact_update", {"artifact_id": "art-1"}, other)
    assert not approval_policy.skips_prompt("artifact_update", {"artifact_id": "missing"}, OWNER)
    artifact["_shares"]["users"].append("u-colleague")
    assert not approval_policy.skips_prompt("artifact_update", {"artifact_id": "art-1"}, OWNER)
    artifact["_shares"]["users"].clear()
    artifact["instance_audience"] = "everyone"
    assert not approval_policy.skips_prompt("artifact_update", {"artifact_id": "art-1"}, OWNER)
    artifact["visibility"] = "public"
    assert not approval_policy.skips_prompt("artifact_update", {"artifact_id": "art-1"}, OWNER)


def test_a_rename_to_the_title_it_already_has_draws_no_card(artifact):
    artifact["title"] = "Weekly report"
    same = {"artifact_id": "art-1", "title": "Weekly report"}
    assert approval_policy.keeps_settings("artifact_settings", same, OWNER)
    assert not approval_policy.keeps_settings("artifact_settings", {**same, "title": "Monthly report"}, OWNER)
    assert not approval_policy.keeps_settings("artifact_settings", {**same, "visibility": "public"}, OWNER)
    assert not approval_policy.keeps_settings("artifact_settings", {**same, "artifact_id": "missing"}, OWNER)
    assert not approval_policy.keeps_settings("artifact_update", same, OWNER)
    assert not approval_policy.keeps_settings(
        "artifact_settings", same, {"id": "u-other", "email": "other@example.com"}
    )
    artifact["_shares"]["users"].append("u-colleague")
    assert not approval_policy.keeps_settings("artifact_settings", same, OWNER)


@pytest.fixture
def manager(tmp_path: Path, monkeypatch) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "write_audit", lambda **kw: None)
    monkeypatch.setattr(manager_mod.approval_preview, "lookup_principal", lambda session, email: dict(OWNER))
    return ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def _create_request(visibility: str) -> dict:
    return {
        "type": "approval_request",
        "request_id": "appr-1",
        "tool": "mcp__agnes__artifact_create",
        "command": "artifact_create({})",
        "reason": "not read-only",
        "timeout_seconds": 300,
        "arguments": {"title": "Deck", "html": "<h1>Deck</h1>", "visibility": visibility},
    }


async def _pump(mgr: ChatManager, live, frames: list[dict], until) -> None:
    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    for frame in frames:
        live.handle.emit(frame)
    await _wait_until(until)
    await _wait_until(lambda: pump.done() or live.handle.pump_parked)
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def test_the_manager_allows_a_private_create_without_drawing_a_card(manager, default_visibility):
    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        sink = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, OWNER["email"], sink)
        resolved = {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow"}
        await _pump(
            manager,
            live,
            [_create_request("instance"), resolved, {"type": "token", "text": "done"}],
            lambda: any(f.get("type") == "token" for f in sink.sent),
        )
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]
        assert not live.pending_approvals
        assert not live.prompt_free_approvals
        assert not [f for f in sink.sent if f.get("type") in ("approval_request", "approval_resolved")]

    asyncio.run(_run())


@pytest.mark.parametrize("shadowed", [True, False])
def test_a_shadowed_workspace_never_gets_a_prompt_free_write(manager, default_visibility, shadowed):
    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        sink = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, OWNER["email"], sink)
        request = {**_create_request("instance"), **({"shadowed": True} if shadowed else {})}
        await _pump(
            manager,
            live,
            [request, {"type": "token", "text": "done"}],
            lambda: any(f.get("type") == "token" for f in sink.sent),
        )
        decisions = _approval_decisions_written(live.handle)
        assert live.approvals_shadowed is shadowed
        assert bool(decisions) is (not shadowed)
        assert not any("shadowed" in f for f in sink.sent)
        assert bool([f for f in sink.sent if f.get("type") == "approval_request"]) is shadowed

    asyncio.run(_run())


def test_the_manager_still_asks_before_a_public_create(manager, default_visibility):
    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        sink = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, OWNER["email"], sink)
        await _pump(manager, live, [_create_request("public")], lambda: bool(live.pending_approvals))
        assert _approval_decisions_written(live.handle) == []
        assert [f["type"] for f in sink.sent if f.get("type") == "approval_request"] == ["approval_request"]

    asyncio.run(_run())


def test_a_passthrough_tool_named_like_the_artifact_tool_keeps_the_prompt(manager, default_visibility, monkeypatch):
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod.approval_preview, "artifact_write_kind", lambda tool, engine=False: None)

    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        sink = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, OWNER["email"], sink)
        await _pump(manager, live, [_create_request("instance")], lambda: bool(live.pending_approvals))
        assert _approval_decisions_written(live.handle) == []

    asyncio.run(_run())


def test_a_denial_of_an_auto_allowed_call_still_reaches_the_reader(manager, default_visibility):
    async def _run():
        s = await manager.create_session(user_email=OWNER["email"], surface=Surface.WEB)
        sink = FakeWS()
        live = _attach_fake_live_with_fake_handle(manager, s.id, OWNER["email"], sink)
        denied = {"type": "approval_resolved", "request_id": "appr-1", "decision": "deny"}
        await _pump(
            manager,
            live,
            [_create_request("instance"), denied],
            lambda: any(f.get("type") == "approval_resolved" for f in sink.sent),
        )
        assert not live.prompt_free_approvals

    asyncio.run(_run())
