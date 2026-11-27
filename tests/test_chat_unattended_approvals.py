"""Unattended tool approvals at the manager seam — §B of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.

An owner may pre-approve tools for an agent's unattended runs;
``ChatManager._resolve_if_unattended`` then answers such a card ``allow``
instead of ``unattended``. Everything else about the unattended path is
unchanged: plan cards and questions are never auto-approved, an attended
session never reaches this branch, and on the frozen DuckDB backend the
lookup quietly finds nothing.

Both chat providers go through the one insertion point, so both are driven
here: the native runner via ``FakeHandle``, the kai engine via a real
``KaiEngineHandle`` over the ``FakeEngine`` transport.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager, LiveSession, SinkEntry
from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from app.coordination.factory import reset_coordination_for_tests
from tests.chat_fakes import _wait_until
from tests.test_chat_manager import (
    _approval_decisions_written,
    _attach_fake_live_with_fake_handle,
    _make_workdir_mgr,
    _question_answers_written,
)

_APPROVED_TOOL = "mcp__agnes__github.create_pr"

from app.chat import tool_approvals as _ta
from tests._system_db import migrated_system_db

#: The unpatched lookup, for the one test that drives the real factory.
_REAL_APPROVED_KEYS = _ta._approved_keys


@pytest.fixture(autouse=True)
def _reset_coordination():
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def manager(tmp_path: Path) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


@pytest.fixture
def approvals(monkeypatch):
    """An in-memory approved-key set plus one passthrough tool, and the audit
    rows the manager writes."""
    from app.chat import tool_approvals as ta

    state: dict = {"keys": {"tool:t_gh_pr"}, "audits": []}
    monkeypatch.setattr(ta, "_approved_keys", lambda agent_id: set(state["keys"]))
    monkeypatch.setattr(
        ta,
        "_passthrough_index",
        lambda: [
            {
                "tool_id": "t_gh_pr",
                "source_id": "src_gh",
                "source_name": "github",
                "exposed_name": "create_pr",
                "mutating": True,
            }
        ],
    )
    import app.chat.manager as manager_mod

    monkeypatch.setattr(manager_mod, "write_audit", lambda **kw: state["audits"].append(kw))
    return state


async def _pump_one_frame(mgr: ChatManager, live, frame: dict, *, expect_decision: bool = True):
    """Pump one frame; with ``expect_decision`` wait until the manager has
    written its answer (the approval lookup runs off-loop, so the card being
    pending is not yet the end of the resolution)."""
    pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
    live.handle.emit(frame)
    await _wait_until(
        lambda: (
            bool(live.pending_approvals)
            or bool(live.pending_questions)
            or bool(_approval_decisions_written(live.handle))
        )
    )
    if expect_decision:
        await _wait_until(
            lambda: bool(_approval_decisions_written(live.handle) or _question_answers_written(live.handle))
        )
    pump.cancel()
    try:
        await pump
    except asyncio.CancelledError:
        pass


def _mcp_approval_frame(tool: str = _APPROVED_TOOL, **extra) -> dict:
    return {
        "type": "approval_request",
        "request_id": "appr-1",
        "tool": tool,
        "command": "github.create_pr({})",
        "reason": "not read-only",
        "timeout_seconds": 300,
        **extra,
    }


async def _api_live(manager: ChatManager, sink=None, *, agent_id: str | None = "ag_1", email: str = "u@x"):
    from app.chat.headless import HeadlessSink

    s = await manager.create_session(user_email=email, surface=Surface.API)
    live = _attach_fake_live_with_fake_handle(
        manager, s.id, email, sink if sink is not None else HeadlessSink(), surface=Surface.API.value
    )
    live.agent_id = agent_id
    return live


_UNATTENDED = [{"type": "approval_decision", "request_id": "appr-1", "decision": "unattended"}]


def test_an_approved_tool_in_an_unattended_run_is_allowed(manager, approvals):
    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())

        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}
        ]
        auto = [a for a in approvals["audits"] if a["action"] == "chat.approval_auto_allowed"]
        assert auto == [
            {
                "user_email": "u@x",
                "action": "chat.approval_auto_allowed",
                "details": {
                    "session_id": live.chat_id,
                    "request_id": "appr-1",
                    "agent_id": "ag_1",
                    "tool": _APPROVED_TOOL,
                    "grant_key": "tool:t_gh_pr",
                },
            }
        ]
        # One event, one row: the auto-allow is not ALSO recorded as an
        # unattended decision.
        assert not [a for a in approvals["audits"] if a["action"] == "chat.approval_decision"]

    asyncio.run(_run())


@pytest.mark.parametrize("shadowed,decision", [(True, "unattended"), (False, "allow")])
def test_a_shadowed_frame_never_gets_a_standing_approval(manager, approvals, shadowed, decision):
    extra = {"shadowed": True} if shadowed else {}

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(**extra))
        assert _approval_decisions_written(live.handle)[0]["decision"] == decision
        assert live.approvals_shadowed is shadowed

    asyncio.run(_run())


def test_a_source_approval_covers_the_tool(manager, approvals):
    approvals["keys"] = {"source:src_gh"}

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle)[0]["decision"] == "allow"

    asyncio.run(_run())


def test_an_unapproved_tool_is_still_denied_unattended(manager, approvals):
    approvals["keys"] = {"tool:some_other_tool"}

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle) == _UNATTENDED
        assert not [a for a in approvals["audits"] if a["action"] == "chat.approval_auto_allowed"]

    asyncio.run(_run())


def test_a_plan_card_is_never_auto_approved(manager, approvals):
    """A plan exists to be read by a person — an approval must not turn it
    into a yes nobody gave, even under a tool name that is approved."""

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(plan="1. do it"))
        assert _approval_decisions_written(live.handle) == _UNATTENDED

    asyncio.run(_run())


def test_the_plan_exit_tool_is_never_auto_approved(manager, approvals, monkeypatch):
    from app.chat import tool_approvals as ta

    # Even if the mapping were ever to produce a key for it.
    monkeypatch.setattr(ta, "tool_approval_keys_for_frame", lambda *a, **k: ["tool:t_gh_pr"])

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(tool="ExitPlanMode"))
        assert _approval_decisions_written(live.handle) == _UNATTENDED

    asyncio.run(_run())


def test_a_question_is_never_auto_approved(manager, approvals):
    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(
            manager,
            live,
            {
                "type": "question_request",
                "request_id": "ques-1",
                "tool": _APPROVED_TOOL,
                "questions": [{"question": "Which?", "header": "H", "options": [{"label": "A"}]}],
                "timeout_seconds": 300,
            },
        )
        assert _question_answers_written(live.handle) == [
            {"type": "question_answer", "request_id": "ques-1", "unattended": True}
        ]
        assert _approval_decisions_written(live.handle) == []

    asyncio.run(_run())


def test_a_session_without_an_agent_is_denied_unattended(manager, approvals):
    async def _run():
        live = await _api_live(manager, agent_id=None)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle) == _UNATTENDED

    asyncio.run(_run())


def test_an_attended_api_session_is_unaffected_by_approvals(manager, approvals):
    """An interactive streaming caller answers its own cards — approvals
    apply only to genuinely unattended runs."""

    async def _run():
        from app.chat.streaming_sink import StreamingSink

        live = await _api_live(manager, StreamingSink(supports_approvals=True))
        await _pump_one_frame(manager, live, _mcp_approval_frame(), expect_decision=False)
        assert _approval_decisions_written(live.handle) == []

    asyncio.run(_run())


def test_a_web_session_is_unaffected_by_approvals(manager, approvals):
    async def _run():
        from tests.chat_fakes import FakeWS

        s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
        live = _attach_fake_live_with_fake_handle(manager, s.id, "u@x", FakeWS())
        live.agent_id = "ag_1"
        await _pump_one_frame(manager, live, _mcp_approval_frame(), expect_decision=False)
        assert _approval_decisions_written(live.handle) == []

    asyncio.run(_run())


def test_the_duckdb_backend_silently_keeps_the_unattended_deny(manager, approvals, monkeypatch):
    """`agent_tool_approvals` is Postgres-only. On the frozen DuckDB backend
    the lookup must quietly find nothing — never crash the turn."""
    from app.chat import tool_approvals as ta
    from src.repositories import RequiresPostgresBackend

    def _raise(agent_id):
        raise RequiresPostgresBackend("agent_tool_approvals")

    monkeypatch.setattr(ta, "_approved_keys", _raise)

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle) == _UNATTENDED

    asyncio.run(_run())


def test_the_real_duckdb_factory_never_crashes_the_turn(manager, approvals, tmp_path, monkeypatch):
    """Same, through the real repository factory rather than a stub."""
    from app.chat import tool_approvals as ta

    monkeypatch.setattr(ta, "_approved_keys", _REAL_APPROVED_KEYS)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle) == _UNATTENDED

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# kai engine provider — same insertion point, engine naming.
# ---------------------------------------------------------------------------


def test_the_kai_engine_forwards_an_auto_allow_as_approved(manager, approvals):
    """The engine exposes the raw ``exposed_name`` behind its own server
    prefix; the manager matches the last segment and the handle turns the
    ``allow`` into ``approved: true`` upstream."""
    from app.chat.kai_engine_provider import KaiEngineProvider
    from tests.test_kai_engine_provider import FakeEngine, _mint_factory, _spawn

    manager._provider.provides_own_credentials = True

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-1",
                        "toolName": "mcp__host__create_pr",
                        "input": {"title": "fix"},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-1"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        from app.chat.headless import HeadlessSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        from datetime import UTC, datetime

        live = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=handle,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=Surface.API.value,
            sinks=[SinkEntry(participant_email="u@x", sink=HeadlessSink())],
            agent_id="ag_1",
        )
        manager._live[s.id] = live
        try:
            handle.stdin.write((json.dumps({"type": "user_msg", "text": "hi"}) + "\n").encode())
            await handle.stdin.drain()
            while True:
                frame = json.loads(await handle.stdout.readline())
                if frame.get("type") == "approval_request":
                    break
            assert frame["tool"] == "mcp__host__create_pr"
            live.pending_approvals[frame["request_id"]] = frame
            await manager._resolve_if_unattended(live, frame)
            await _wait_until(lambda: bool(engine.approvals))
            assert engine.approvals == [{"toolUseId": "call-1", "approved": True}]
            auto = [a for a in approvals["audits"] if a["action"] == "chat.approval_auto_allowed"]
            assert auto and auto[0]["details"]["grant_key"] == "tool:t_gh_pr"
        finally:
            gate.set()
            await handle.kill()

    asyncio.run(_run())


def test_the_kai_engine_refuses_an_unapproved_tool(manager, approvals):
    from app.chat.kai_engine_provider import KaiEngineProvider
    from tests.test_kai_engine_provider import FakeEngine, _mint_factory, _spawn

    approvals["keys"] = set()
    manager._provider.provides_own_credentials = True

    async def _run():
        engine = FakeEngine()
        gate = asyncio.Event()
        engine.turns = [
            {
                "pre": [
                    {
                        "type": "tool-input-available",
                        "toolCallId": "call-2",
                        "toolName": "mcp__host__create_pr",
                        "input": {},
                    },
                    {"type": "tool-approval-request", "toolCallId": "call-2"},
                ],
                "gate": gate,
                "post": [{"type": "finish"}],
            }
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        from datetime import UTC, datetime

        from app.chat.headless import HeadlessSink

        s = await manager.create_session(user_email="u@x", surface=Surface.API)
        live = LiveSession(
            chat_id=s.id,
            user_email="u@x",
            state=SessionState.ACTIVE,
            handle=handle,
            started_at=datetime.now(UTC),
            last_activity=datetime.now(UTC),
            surface=Surface.API.value,
            sinks=[SinkEntry(participant_email="u@x", sink=HeadlessSink())],
            agent_id="ag_1",
        )
        manager._live[s.id] = live
        try:
            handle.stdin.write((json.dumps({"type": "user_msg", "text": "hi"}) + "\n").encode())
            await handle.stdin.drain()
            while True:
                frame = json.loads(await handle.stdout.readline())
                if frame.get("type") == "approval_request":
                    break
            live.pending_approvals[frame["request_id"]] = frame
            await manager._resolve_if_unattended(live, frame)
            await _wait_until(lambda: bool(engine.approvals))
            assert engine.approvals[0]["approved"] is False
        finally:
            gate.set()
            await handle.kill()

    asyncio.run(_run())


@pytest.fixture
def levels(monkeypatch):
    from app.chat import approval_level

    state = {"level": "ask", "human": True, "owner": True, "limit": "everything"}
    monkeypatch.setattr(approval_level, "enabled", lambda: True)
    monkeypatch.setattr(approval_level, "instance_limit", lambda: state["limit"])
    monkeypatch.setattr(
        approval_level, "effective_level", lambda email, agent_id: approval_level.capped(state["level"])
    )
    monkeypatch.setattr(approval_level, "is_human_turn", lambda email, session_id, agent_id: state["human"])
    monkeypatch.setattr(approval_level, "owns_agent", lambda email, agent_id: state["owner"])
    monkeypatch.setattr(approval_level, "_everyone_names", lambda: {"everyone", "g_everyone"})
    return state


async def _web_live(manager: ChatManager, *, email: str = "u@x"):
    from tests.chat_fakes import FakeWS

    s = await manager.create_session(user_email=email, surface=Surface.WEB)
    live = _attach_fake_live_with_fake_handle(manager, s.id, email, FakeWS())
    live.agent_id = "ag_1"
    return live


_ALLOWED = [{"type": "approval_decision", "request_id": "appr-1", "decision": "allow"}]
_SHARE_EVERYONE = {"arguments": {"slug": "sales", "everyone": True}}


_SHARE_CALL = {"tool": "mcp__agnes__data_app_share", **_SHARE_EVERYONE}
_DELETE_AGENT_CALL = {"tool": "Bash", "command": "agnes agent delete pipeline-watch --yes"}
_CLEAR_PASSWORD_CALL = {"tool": "mcp__agnes__artifact_password", "arguments": {"artifact_id": "a1", "clear": True}}


@pytest.mark.parametrize(
    "call,by_person,by_agent,decision,permits,delivered",
    [
        (_SHARE_CALL, False, True, "allow", None, []),
        (_DELETE_AGENT_CALL, False, True, "deny", None, []),
        (_SHARE_CALL, False, False, "allow", None, ["allow"]),
        (_SHARE_CALL, True, False, "allow_session", "1", ["allow"]),
        (_DELETE_AGENT_CALL, True, False, "allow", None, ["allow"]),
    ],
    ids=[
        "an-agent-credential-cannot-answer-its-own-critical-card",
        "an-agent-credential-cannot-answer-any-card",
        "a-non-person-allow-opens-no-share-with-everyone",
        "a-person-allows-one-critical-call-only",
        "an-approved-card-that-shares-nothing-opens-no-share-with-everyone",
    ],
)
def test_only_a_persons_allow_on_a_critical_card_lets_the_server_through(
    manager, approvals, levels, call, by_person, by_agent, decision, permits, delivered
):
    from app.coordination.factory import coordination

    levels.update(level="everything")

    async def _run():
        live = await _web_live(manager)
        frame = _mcp_approval_frame(**call)
        await _pump_one_frame(manager, live, frame, expect_decision=False)
        assert live.pending_approvals["appr-1"]["allow_session"] is False
        result = await manager.deliver_approval_decision(
            live.chat_id, "appr-1", decision, by_person=by_person, by_agent=by_agent
        )
        assert (result.reason == "person_required") is by_agent
        assert coordination().kv_get(f"chat:critical_ok:{live.chat_id}:{live.turn_id}") == permits
        assert [d["decision"] for d in _approval_decisions_written(live.handle)] == delivered
        assert "appr-1" in live.pending_approvals

    asyncio.run(_run())


@pytest.mark.parametrize("scenario", ["attended", "unattended", "catalog_failure"])
def test_slack_reply_approval_requires_a_person_even_with_automatic_approvals(
    manager, approvals, levels, monkeypatch, request, scenario
):
    from datetime import UTC, datetime

    from app.chat import slack_post_approval
    from app.chat.turn_context import TurnRecord, publish_turn
    from src.repositories import mcp_sources_repo, tool_registry_repo, users_repo
    from src.repositories.tool_registry import PASSTHROUGH

    user_id = f"slack-approver-{scenario}"
    email = f"{user_id}@test.example"
    users = users_repo()
    users.create(id=user_id, email=email, name="Approver")
    request.addfinalizer(lambda: users.delete(user_id))
    source_id = "slack-approval-source"
    sources = mcp_sources_repo()
    sources.upsert(
        id=source_id,
        name="slackapproval",
        transport="http",
        url="https://mcp.slack.com/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    request.addfinalizer(lambda: sources.delete(source_id))
    source = sources.get(source_id)
    row = {
        "tool_id": "slackapproval.reply",
        "source_id": source_id,
        "original_name": "slack_send_message",
        "exposed_name": "reply",
        "mutating": True,
        "mode": PASSTHROUGH,
    }
    tools = tool_registry_repo()
    tools.upsert(**row)
    request.addfinalizer(lambda: tools.delete(row["tool_id"]))
    monkeypatch.setattr(_ta, "_passthrough_index", lambda: [{**row, "source_name": "slackapproval"}])
    approvals["keys"] = {"tool:slackapproval.reply"}
    levels.update(level="ask" if scenario == "unattended" else "everything")
    if scenario == "catalog_failure":

        def unavailable():
            raise RuntimeError("registry unavailable")

        monkeypatch.setattr("src.repositories.mcp_sources_repo", unavailable)

    args = {"channel_id": "C123", "thread_ts": "1700000000.123456", "message": "Exact reply"}
    frame = _mcp_approval_frame(tool="mcp__agnes__slackapproval.reply", command=json.dumps(args), arguments=args)

    async def _run():
        use_surface = _api_live if scenario == "unattended" else _web_live
        live = await use_surface(manager, email=email)
        live.turn_id = "slack-turn"
        publish_turn(
            live.chat_id,
            TurnRecord(live.turn_id, None, None, datetime.now(UTC).isoformat(), user_id, None, live.surface, None),
        )
        await _pump_one_frame(manager, live, frame, expect_decision=scenario != "attended")
        if scenario == "catalog_failure":
            assert [d["decision"] for d in _approval_decisions_written(live.handle)] == ["deny"]
            assert "appr-1" not in live.pending_approvals
            return
        if scenario == "unattended":
            assert _approval_decisions_written(live.handle) == _UNATTENDED
            return

        assert live.pending_approvals["appr-1"]["allow_session"] is False
        assert live.pending_approvals["appr-1"]["always_asks"] is True
        assert _approval_decisions_written(live.handle) == []
        refused = await manager.deliver_approval_decision(
            live.chat_id, "appr-1", "allow", by_agent=True, sender_email=email
        )
        assert refused.reason == "person_required"
        assert _approval_decisions_written(live.handle) == []
        await manager.deliver_approval_decision(
            live.chat_id, "appr-1", "allow_session", by_person=True, sender_email=email
        )
        assert _approval_decisions_written(live.handle) == _ALLOWED
        assert slack_post_approval.take(
            source, row, args, session_id=live.chat_id, user_id=user_id, actor_user_id=user_id
        )
        assert not slack_post_approval.take(
            source, row, args, session_id=live.chat_id, user_id=user_id, actor_user_id=user_id
        )

    asyncio.run(_run())


def test_a_shell_command_never_gets_allow_for_this_chat(manager, approvals):
    async def _run():
        live = await _web_live(manager)
        frame = _mcp_approval_frame(tool="Bash", command="rm -rf data/")
        await _pump_one_frame(manager, live, frame, expect_decision=False)
        assert live.pending_approvals["appr-1"]["allow_session"] is False
        await manager.deliver_approval_decision(live.chat_id, "appr-1", "allow_session", by_person=True)
        assert [d["decision"] for d in _approval_decisions_written(live.handle)] == ["allow"]

    asyncio.run(_run())


def test_approval_levels_never_offer_or_honour_allow_for_this_chat(manager, approvals, levels):
    levels.update(owner=False)

    async def _run():
        live = await _web_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(), expect_decision=False)
        assert live.pending_approvals["appr-1"]["allow_session"] is False
        await manager.deliver_approval_decision(live.chat_id, "appr-1", "allow_session", by_person=True)
        assert [d["decision"] for d in _approval_decisions_written(live.handle)] == ["allow"]

    asyncio.run(_run())


@pytest.mark.parametrize(
    "level,human,owner,frame,allowed",
    [
        ("except_critical", True, False, {}, True),
        ("except_critical", False, True, {}, False),
        ("everything", False, False, {}, True),
        ("everything", True, True, {"tool": "mcp__agnes__data_app_share", **_SHARE_EVERYONE}, False),
        ("ask", True, True, {}, True),
        ("ask", True, False, {}, False),
        ("everything", True, True, _CLEAR_PASSWORD_CALL, False),
        ("everything", True, True, {"tool": "Bash", "command": "agnes artifact password a1 --clear"}, False),
        ("everything", True, True, {**_CLEAR_PASSWORD_CALL, "arguments": {"artifact_id": "a1", "password": "x"}}, True),
    ],
    ids=[
        "except-critical-on-a-human-turn",
        "except-critical-never-covers-the-agents-own-turn",
        "everything-covers-a-turn-nobody-typed",
        "sharing-with-everyone-always-asks",
        "the-owners-pre-approval-skips-the-card-in-their-own-chat",
        "on-a-shared-agent-the-owners-pre-approval-does-not-count",
        "clearing-a-public-links-password-always-asks",
        "clearing-it-from-the-shell-always-asks",
        "setting-a-password-follows-the-level",
    ],
)
def test_the_approval_level_decides_whether_a_live_chat_card_asks(
    manager, approvals, levels, level, human, owner, frame, allowed
):
    levels.update(level=level, human=human, owner=owner)

    async def _run():
        live = await _web_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(**frame), expect_decision=allowed)
        assert _approval_decisions_written(live.handle) == (_ALLOWED if allowed else [])

    asyncio.run(_run())


@pytest.mark.parametrize(
    "level,limit,owner,keys,decision",
    [
        ("everything", "everything", False, set(), "allow"),
        ("everything", "except_critical", False, set(), "unattended"),
        ("except_critical", "everything", True, set(), "unattended"),
        ("ask", "everything", False, {"tool:t_gh_pr"}, "unattended"),
        ("ask", "everything", True, {"tool:t_gh_pr"}, "allow"),
    ],
    ids=[
        "everything",
        "everything-held-by-the-instance-limit-asks",
        "except-critical-asks",
        "shared-agent-ignores-owner-pre-approval",
        "owner-pre-approval",
    ],
)
def test_only_everything_or_the_owners_pre_approval_answers_an_unattended_card(
    manager, approvals, levels, level, limit, owner, keys, decision
):
    approvals["keys"] = keys
    levels.update(level=level, limit=limit, owner=owner, human=False)

    async def _run():
        live = await _api_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame())
        assert _approval_decisions_written(live.handle) == [
            {"type": "approval_decision", "request_id": "appr-1", "decision": decision}
        ]

    asyncio.run(_run())


@pytest.mark.parametrize(
    "switch,human,tool,arguments,allowed",
    [
        (True, True, "artifact_share", {"users": ["pavel.d@x.com"], "level": "manage"}, True),
        (True, True, "artifact_unshare", {"group_id": "g_sales"}, True),
        (True, False, "artifact_share", {"users": ["pavel.d@x.com"]}, False),
        (True, True, "artifact_share", {"group_id": "Everyone"}, False),
        (False, True, "artifact_share", {"users": ["pavel.d@x.com"]}, False),
    ],
    ids=[
        "a-share-in-the-persons-live-turn",
        "an-unshare-in-the-persons-live-turn",
        "a-turn-nobody-typed-asks",
        "sharing-with-everyone-asks",
        "switch-off-asks",
    ],
)
def test_a_share_in_the_persons_live_turn_skips_the_card(
    manager, approvals, levels, monkeypatch, switch, human, tool, arguments, allowed
):
    from app.chat import share_request

    levels.update(human=human)
    monkeypatch.setattr(share_request, "enabled", lambda: switch)
    frame = {"tool": f"mcp__agnes__{tool}", "arguments": {"artifact_id": "a1", **arguments}}

    async def _run():
        live = await _web_live(manager)
        await _pump_one_frame(manager, live, _mcp_approval_frame(**frame), expect_decision=allowed)
        assert _approval_decisions_written(live.handle) == (_ALLOWED if allowed else [])

    asyncio.run(_run())
