from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat import approval_policy
from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.coordination.factory import reset_coordination_for_tests
from src.artifacts.working_copy_turns import turn_spans
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle
from tests.test_chat_artifact_bound_discuss import BINDING, DISCUSS, UNPINNED, _session, _written, world  # noqa: F401
from tests.test_chat_manager import _make_workdir_mgr

OWNER = {"id": "u-owner", "email": "owner@example.com"}
BOUND = {"id": "art-1", "owner_user_id": OWNER["id"], "status": "live"}
OTHER = {"id": "art-2", "owner_user_id": OWNER["id"], "status": "live"}


@pytest.fixture
def policy(monkeypatch):
    state = {"level": "manage", "on": True}
    rows = {"art-1": BOUND, "art-2": OTHER}
    monkeypatch.setattr("app.artifacts.access.resolve_agent_artifact", lambda token: rows.get(token))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: state["level"])
    monkeypatch.setattr("src.artifacts.html_working_copies.enabled", lambda: state["on"])
    return state


def _edit(**kw) -> dict:
    return {"artifact_id": "art-1", "to": "working_copy", **kw}


def test_a_working_copy_edit_by_a_manager_in_the_bound_artifact_skips_the_prompt(policy):
    assert approval_policy.skips_working_copy_edit(_edit(), OWNER, "art-1")


@pytest.mark.parametrize(
    ("arguments", "bound_ref", "level", "on"),
    [
        pytest.param({"artifact_id": "art-1"}, "art-1", "manage", True, id="default_target_is_a_version"),
        pytest.param({"artifact_id": "art-1", "to": "version"}, "art-1", "manage", True, id="version_target"),
        pytest.param(_edit(artifact_id="art-2"), "art-1", "manage", True, id="another_artifact"),
        pytest.param(_edit(artifact_id="missing"), "art-1", "manage", True, id="unknown_artifact"),
        pytest.param(_edit(), None, "manage", True, id="unbound_session"),
        pytest.param(_edit(), "art-1", "contribute", True, id="editor_without_manage"),
        pytest.param(_edit(), "art-1", None, True, id="no_access"),
        pytest.param(_edit(), "art-1", "manage", False, id="switch_off"),
        pytest.param(_edit(artifact_id=7), "art-1", "manage", True, id="malformed_id"),
    ],
)
def test_everything_else_keeps_its_card(policy, arguments, bound_ref, level, on):
    policy["level"], policy["on"] = level, on
    assert not approval_policy.skips_working_copy_edit(arguments, OWNER, bound_ref)


def test_a_failing_lookup_keeps_the_card(policy, monkeypatch):
    def boom(token):
        raise RuntimeError("down")

    monkeypatch.setattr("app.artifacts.access.resolve_agent_artifact", boom)
    assert not approval_policy.skips_working_copy_edit(_edit(), OWNER, "art-1")


@pytest.fixture
def manager(tmp_path: Path, monkeypatch):
    import app.chat.manager as manager_mod

    reset_coordination_for_tests()
    repo = ChatRepository(migrated_system_db())
    provider = MagicMock()
    provider.spawn = AsyncMock(return_value=FakeHandle())
    monkeypatch.setattr(manager_mod, "write_audit", lambda **kw: None)
    monkeypatch.setattr(manager_mod.approval_preview, "lookup_principal", lambda session, email: dict(OWNER))
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    mgr._repo.get_session = lambda chat_id: _session(
        user_email=OWNER["email"], profile_context={**UNPINNED, "artifact_id": "art-1"}
    )
    yield mgr
    reset_coordination_for_tests()


def _live(manager, *, profile: str = DISCUSS, bound: bool = True, surface: str = Surface.WEB.value) -> LiveSession:
    live = LiveSession(
        chat_id="chat_1",
        user_email=OWNER["email"],
        state=SessionState.ACTIVE,
        handle=FakeHandle(),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
        surface=surface,
        sinks=[],
        agent_id="reader-default",
        profile=profile,
        artifact_bound=bound,
    )
    manager._live[live.chat_id] = live
    return live


def _frame(tool: str = "mcp__agnes__artifact_edit", **arguments) -> dict:
    return {"type": "approval_request", "request_id": "appr-1", "tool": tool, "arguments": arguments}


def test_the_bound_conversation_applies_a_working_copy_edit_without_a_card(manager, policy):
    async def _run():
        live = _live(manager)
        assert await manager._allow_without_prompt(live, _frame(**_edit())) is True
        assert [f["decision"] for f in _written(live.handle)] == ["allow"]

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("tool", "arguments", "live_kw"),
    [
        pytest.param("mcp__agnes__artifact_edit", {"artifact_id": "art-1", "to": "version"}, {}, id="version_edit"),
        pytest.param("mcp__agnes__artifact_edit", {"artifact_id": "art-1"}, {}, id="default_edit"),
        pytest.param("mcp__agnes__artifact_update", _edit(base_version=1), {}, id="full_rewrite"),
        pytest.param("mcp__agnes__artifact_edit", _edit(artifact_id="art-2"), {}, id="other_artifact"),
        pytest.param("mcp__agnes__artifact_edit", _edit(), {"bound": False}, id="unbound_discuss"),
        pytest.param("mcp__agnes__artifact_edit", _edit(), {"profile": "artifact-companion"}, id="companion"),
        pytest.param("mcp__agnes__artifact_edit", _edit(), {"surface": Surface.API.value}, id="api_surface"),
    ],
)
def test_every_other_artifact_write_in_the_conversation_still_gets_a_card(manager, policy, tool, arguments, live_kw):
    async def _run():
        live = _live(manager, **live_kw)
        assert await manager._allow_without_prompt(live, _frame(tool, **arguments)) is False
        assert _written(live.handle) == []

    asyncio.run(_run())


def test_a_caller_without_manage_gets_a_card_even_for_a_working_copy_edit(manager, policy):
    policy["level"] = "contribute"

    async def _run():
        live = _live(manager)
        assert await manager._allow_without_prompt(live, _frame(**_edit())) is False

    asyncio.run(_run())


def _rev(number: int, session: str | None = "chat_1", turn: str | None = None) -> dict:
    return {"revision": number, "chat_session_id": session, "turn_id": turn}


def test_an_answer_maps_to_the_revisions_its_turn_wrote():
    revisions = [_rev(1), _rev(2, turn="t1"), _rev(3, turn="t1"), _rev(4, session=None), _rev(5, turn="t2")]
    assert turn_spans(revisions) == [
        {"chat_session_id": "chat_1", "turn_id": "t1", "before_revision": 1, "after_revision": 3, "clean": True},
        {"chat_session_id": "chat_1", "turn_id": "t2", "before_revision": 4, "after_revision": 5, "clean": True},
    ]


def test_a_turn_with_a_foreign_revision_inside_it_is_not_clean():
    revisions = [_rev(1, turn="t1"), _rev(2, session=None), _rev(3, turn="t1")]
    (span,) = turn_spans(revisions)
    assert (span["before_revision"], span["after_revision"], span["clean"]) == (0, 3, False)


def test_a_turn_that_edited_nothing_has_no_span():
    assert turn_spans([_rev(1), _rev(2, turn=None)]) == []


@pytest.mark.parametrize(
    ("level", "on", "expected"),
    [
        ("manage", True, True),
        ("owner", True, True),
        ("contribute", True, False),
        ("read", True, False),
        ("manage", False, False),
    ],
)
def test_the_persona_offers_editing_only_to_a_manager_with_the_switch_on(world, monkeypatch, level, on, expected):  # noqa: F811
    from app.chat.artifact_chat import EDITING_RULES, resolve_bound_session

    world["level"] = level
    monkeypatch.setattr("src.artifacts.html_working_copies.enabled", lambda: on)
    prof, res = resolve_bound_session(_session())
    assert res.can_edit is expected
    assert (EDITING_RULES in prof.claude_md) is expected


def test_an_edit_made_during_a_turn_is_stamped_with_the_turn_the_runner_executes():
    from types import SimpleNamespace

    from app.chat.edit_attribution import edit_attribution
    from app.chat.session_status import publish_executing_turn

    reset_coordination_for_tests()
    request = SimpleNamespace(state=SimpleNamespace(token_payload={"chat_session_id": "chat_1"}))
    publish_executing_turn("chat_1", "turn-a")
    assert edit_attribution(request, dict(OWNER)) == ("chat_1", "turn-a")
    publish_executing_turn("chat_1", "turn-b")
    assert edit_attribution(request, dict(OWNER)) == ("chat_1", "turn-b")
    outside = SimpleNamespace(state=SimpleNamespace(token_payload={}))
    assert edit_attribution(outside, dict(OWNER)) == (None, None)
    reset_coordination_for_tests()
