"""Readable approval cards for artifact writes (Ask Agnes in Artifacts, #2983).

The approval card used to show a non-technical reader a dark block of raw
JSON. The server now derives a ``preview`` for every ``artifact_*`` tool call
parked on an approval — the artifact's title and reader link resolved AS THE
SESSION'S USER (never trusted from the model's arguments), the comment /
version text bounded, and the kind of write — in ONE place both providers
(native runner and kai engine) pass through: ``ChatManager._pump_frames``.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.artifacts import access
from app.chat import approval_preview as ap

ARTIFACT = {
    "id": "B2--MjhbConxTUNw5JPlEF1e",
    "share_id": "ShareTok_123",
    "title": "Infra cost review — September",
    "head_version": 3,
    "status": "draft",
    "visibility": "instance",
}

USER = {"id": "u-1", "email": "reader@example.com"}


@pytest.fixture
def readable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "agent_read_level", lambda user, artifact, ref: None)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})


# ---------------------------------------------------------------------------
# which tools get a preview
# ---------------------------------------------------------------------------


def test_only_artifact_tools_get_a_preview():
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment") == "comment"
    assert ap.artifact_write_kind("artifact_comment_reply") == "reply"
    assert ap.artifact_write_kind("mcp__agnes__artifact_update") == "version"
    assert ap.artifact_write_kind("mcp__agnes__artifact_share") == "other"
    assert ap.artifact_write_kind("mcp__agnes__artifact_trash") == "other"
    assert ap.artifact_write_kind("Bash") is None
    assert ap.artifact_write_kind("mcp__agnes__data_app_delete_draft") is None
    # A foreign server's tool that happens to be called artifact_* is not
    # ours: no artifact is resolved for it.
    assert ap.artifact_write_kind("mcp__othersrv__artifact_comment") is None


def test_non_artifact_tool_yields_no_preview(readable):
    assert ap.build_artifact_preview("Bash", {"command": "ls"}, USER) is None
    frame = {"type": "approval_request", "tool": "Bash", "command": "ls", "reason": "hook asked"}
    ap.attach_artifact_preview(frame, USER)
    assert "preview" not in frame
    assert frame["reason"] == "hook asked", "the generic copy stays for non-artifact tools"


# ---------------------------------------------------------------------------
# the artifact is resolved by the SERVER, as the session's user
# ---------------------------------------------------------------------------


def test_readable_artifact_resolves_title_and_link(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "Hello", "title": "Answers", "version": 1},
        USER,
    )
    assert preview["kind"] == "comment"
    assert preview["readable"] is True
    assert preview["artifact_title"] == "Infra cost review — September"
    assert preview["artifact_url"] == "https://hub.example.com/p/ShareTok_123"
    assert preview["version"] == 1
    assert preview["title"] == "Answers"
    assert preview["body"] == "Hello"
    assert preview["body_truncated"] is False


def test_unreadable_artifact_gets_no_title_and_no_link(unreadable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "Hello"}, USER
    )
    assert preview["readable"] is False
    assert preview["artifact_title"] is None
    assert preview["artifact_url"] is None
    # The comment text is still shown — it is what the user is deciding on.
    assert preview["body"] == "Hello"


def test_unknown_artifact_gets_no_title(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: None)
    monkeypatch.setattr(access, "agent_read_level", lambda *a: "read")
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": "nope", "body": "x"}, USER)
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_no_user_means_unreadable(readable):
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"]}, None)
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_a_title_in_the_arguments_never_becomes_the_artifact_title(unreadable):
    """The model can put any string in its arguments; the ARTIFACT title on
    the card comes from the registry or not at all."""
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 3, "markdown": "# x", "title": "Totally the real doc"},
        USER,
    )
    assert preview["artifact_title"] is None
    assert preview["title"] == "Totally the real doc"  # shown as the NEW title, labelled as such by the client


def test_the_artifact_may_be_addressed_by_reader_link(monkeypatch):
    seen: list[str] = []

    def _resolve(ref):
        seen.append(ref)
        return dict(ARTIFACT)

    monkeypatch.setattr(access, "resolve_agent_artifact", _resolve)
    monkeypatch.setattr(
        access, "agent_read_level", lambda user, artifact, ref: "read" if ref == "ShareTok_123" else None
    )
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": "https://hub.example.com/p/ShareTok_123/review", "body": "x"},
        USER,
    )
    assert seen == ["ShareTok_123"]
    assert preview["artifact_title"] == ARTIFACT["title"]


def test_a_malformed_reference_yields_an_unreadable_preview(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": "not a ref!", "body": "x"}, USER
    )
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_a_resolver_failure_never_breaks_the_preview(monkeypatch):
    def _boom(ref):
        raise RuntimeError("db down")

    monkeypatch.setattr(access, "resolve_agent_artifact", _boom)
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": "x", "body": "hi"}, USER)
    assert preview["readable"] is False and preview["body"] == "hi"


def test_no_reader_host_means_no_link(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "agent_read_level", lambda *a: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", dict)
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": "x", "body": "hi"}, USER)
    assert preview["artifact_title"] == ARTIFACT["title"] and preview["artifact_url"] is None


# ---------------------------------------------------------------------------
# per-kind fields
# ---------------------------------------------------------------------------


def test_comment_defaults_to_the_head_version_and_carries_the_quote(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "Wrong total", "quote": "EUR 12 400", "version": 2},
        USER,
    )
    assert preview["quote"] == "EUR 12 400" and preview["version"] == 2
    no_version = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"]}, USER)
    assert no_version["version"] == 3, "no version argument → the head the server knows"
    assert no_version["quote"] is None


def test_reply_names_the_thread(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply",
        {"artifact_id": ARTIFACT["id"], "thread_id": "pct_1", "body": "Agreed."},
        USER,
    )
    assert preview["kind"] == "reply" and preview["thread_id"] == "pct_1" and preview["body"] == "Agreed."


def test_version_carries_note_new_title_and_a_bounded_change_summary(readable, monkeypatch):
    repo = MagicMock()
    repo.get_version.return_value = {"number": 3, "source_bytes": 1200, "html_bytes": 4000}
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 3,
            "markdown": "# New\n\nline two\nline three",
            "note": "Added September numbers",
            "title": "Infra cost review — October",
        },
        USER,
    )
    assert preview["kind"] == "version"
    assert preview["version"] == 3 and preview["new_version"] == 4
    assert preview["note"] == "Added September numbers"
    assert preview["title"] == "Infra cost review — October" and preview["title_changed"] is True
    assert preview["body_format"] == "markdown" and preview["body"].startswith("# New")
    assert preview["change"] == {"new_chars": 26, "new_lines": 4, "base_bytes": 1200}
    repo.get_version.assert_called_once_with(ARTIFACT["id"], 3)


def test_version_with_html_only_is_not_rendered_as_markdown(readable, monkeypatch):
    repo = MagicMock()
    repo.get_version.return_value = None
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 3, "html": "<h1>x</h1>"},
        USER,
    )
    assert preview["body_format"] == "html" and preview["body"] == "<h1>x</h1>"
    assert preview["change"] == {"new_chars": 10, "new_lines": 1, "base_bytes": None}
    assert preview["title_changed"] is False


def test_version_same_title_is_not_a_rename(readable, monkeypatch):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 3, "markdown": "x", "title": ARTIFACT["title"]},
        USER,
    )
    assert preview["title_changed"] is False


def test_other_artifact_writes_get_the_generic_shape(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_share", {"artifact_id": ARTIFACT["id"], "group_id": "g1", "level": "read"}, USER
    )
    assert preview["kind"] == "other" and preview["tool"] == "artifact_share"
    assert preview["artifact_title"] == ARTIFACT["title"]
    assert preview["body"] is None


def test_text_fields_are_bounded(readable):
    long_body = "x" * (ap.PREVIEW_TEXT_MAX_CHARS + 10)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": long_body, "title": "t" * 500, "quote": "q" * 5000},
        USER,
    )
    assert len(preview["body"]) == ap.PREVIEW_TEXT_MAX_CHARS and preview["body_truncated"] is True
    assert len(preview["title"]) == 200
    assert len(preview["quote"]) == 1000


def test_non_string_arguments_are_ignored_not_crashed(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": 12, "body": {"nested": True}, "version": "two", "title": None},
        USER,
    )
    assert preview["body"] is None and preview["version"] is None and preview["title"] is None
    assert preview["readable"] is False


def test_missing_arguments_fall_back_to_the_command_json(readable):
    """A frame replayed without ``arguments`` (older provider) still gets a
    preview when its ``command`` is the pretty-printed JSON the engine
    provider sends."""
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_comment",
        "command": json.dumps({"artifact_id": ARTIFACT["id"], "body": "from command"}, indent=2),
        "reason": "engine copy",
    }
    ap.attach_artifact_preview(frame, USER)
    assert frame["preview"]["body"] == "from command"


# ---------------------------------------------------------------------------
# attaching to the frame
# ---------------------------------------------------------------------------


def test_attach_replaces_the_reason_and_drops_the_raw_arguments(readable):
    frame = {
        "type": "approval_request",
        "request_id": "call-1",
        "tool": "mcp__agnes__artifact_comment",
        "command": "{}",
        "reason": "This tool is not marked read-only, so the engine asks before running it.",
        "arguments": {"artifact_id": ARTIFACT["id"], "body": "Hello"},
    }
    ap.attach_artifact_preview(frame, USER)
    assert frame["preview"]["kind"] == "comment"
    assert frame["reason"] == ap.ARTIFACT_APPROVAL_REASON == "Nothing is posted until you allow it."
    assert "arguments" not in frame, "the bounded preview rides the wire, not a second copy of a 200 KB body"


def test_attach_drops_arguments_for_non_artifact_tools_too(readable):
    frame = {"type": "approval_request", "tool": "mcp__agnes__pull", "command": "pull({})", "arguments": {"x": 1}}
    ap.attach_artifact_preview(frame, USER)
    assert "arguments" not in frame and "preview" not in frame


# ---------------------------------------------------------------------------
# the manager stamps the preview for BOTH providers — one seam
# ---------------------------------------------------------------------------


def _manager(tmp_path):
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from tests._system_db import migrated_system_db
    from tests.test_chat_manager import _make_workdir_mgr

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


def test_pump_attaches_the_preview_before_fan_out(tmp_path, readable, monkeypatch):
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    monkeypatch.setattr(ap, "lookup_user", lambda email: {**USER, "email": email})
    mgr = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-1",
                "tool": "mcp__agnes__artifact_comment",
                "command": 'artifact_comment({"artifact_id": "B2--MjhbConxTUNw5JPlEF1e", "body": "Hello"})',
                "reason": "The MCP tool 'artifact_comment' is not declared read-only, so it can change state; confirm before it runs.",
                "timeout_seconds": 300,
                "arguments": {"artifact_id": ARTIFACT["id"], "body": "Hello", "title": "Answers"},
            }
        )
        for _ in range(200):
            if live.pending_approvals:
                break
            await asyncio.sleep(0.01)
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        sent = [json.loads(m) if isinstance(m, str) else m for m in ws.sent]
        cards = [f for f in sent if f.get("type") == "approval_request"]
        assert cards, "the card reached the web sink"
        card = cards[0]
        assert card["preview"]["artifact_title"] == ARTIFACT["title"]
        assert card["preview"]["title"] == "Answers"
        assert card["reason"] == ap.ARTIFACT_APPROVAL_REASON
        assert "arguments" not in card
        # The pending registry (what a reconnect replays) holds the same envelope.
        assert live.pending_approvals["appr-1"]["preview"]["kind"] == "comment"

    asyncio.run(_run())


def test_pump_survives_a_preview_failure(tmp_path, monkeypatch):
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    def _boom(frame, user):
        raise RuntimeError("preview exploded")

    monkeypatch.setattr(ap, "lookup_user", lambda email: USER)
    monkeypatch.setattr(ap, "attach_artifact_preview", _boom)
    mgr = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-2",
                "tool": "mcp__agnes__artifact_comment",
                "command": "artifact_comment({})",
                "reason": "r",
                "timeout_seconds": 300,
                "arguments": {"artifact_id": "x"},
            }
        )
        for _ in range(200):
            if live.pending_approvals:
                break
            await asyncio.sleep(0.01)
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        assert "appr-2" in live.pending_approvals, "a broken preview never loses the card"

    asyncio.run(_run())


def test_lookup_user_reads_the_session_owner(monkeypatch):
    repo = MagicMock()
    repo.get_by_email.return_value = {"id": "u-9", "email": "o@x"}
    monkeypatch.setattr("src.repositories.users_repo", lambda: repo)
    assert ap.lookup_user("o@x") == {"id": "u-9", "email": "o@x"}
    repo.get_by_email.side_effect = RuntimeError("no db")
    assert ap.lookup_user("o@x") is None


# ---------------------------------------------------------------------------
# both providers put the raw arguments on the request frame
# ---------------------------------------------------------------------------


def test_native_gate_puts_the_arguments_on_the_request(tmp_path):
    from tests.test_chat_approval_gate import ApprovalGate, _await_request, _mcp, _write_hook

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(
            gate.check(_mcp("mcp__agnes__artifact_comment", {"artifact_id": "a1", "body": "Hi"}), None, {})
        )
        for _ in range(100):
            if emitted:
                break
            await asyncio.sleep(0.01)
        req = _await_request(emitted)
        assert req["arguments"] == {"artifact_id": "a1", "body": "Hi"}
        gate.resolve(req["request_id"], "deny")
        await task

    asyncio.run(_run())


def test_engine_provider_puts_the_arguments_on_the_request():
    from tests.test_kai_engine_provider import (
        FakeEngine,
        KaiEngineProvider,
        _gated_call_turn,
        _mint_factory,
        _send,
        _spawn,
    )

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            _gated_call_turn(
                "call-a", "mcp__agnes__artifact_comment", {"artifact_id": "a1", "body": "Hi"}, asyncio.Event()
            )
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        await handle.kill()
        assert frame["arguments"] == {"artifact_id": "a1", "body": "Hi"}

    asyncio.run(_run())
