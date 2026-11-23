from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import TypeAdapter

from app.chat.config import ChatConfig
from app.chat.frames import ClientFrame, DataAppDirective, ServerFrame, StatusStreamFrame
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from tests._system_db import migrated_system_db
from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
from tests.test_chat_parts_native_path import _workdir_mgr

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO_ROOT / "tests" / "snapshots" / "chat_frames.json"

server_frames = TypeAdapter(ServerFrame)
client_frames = TypeAdapter(ClientFrame)
status_frames = TypeAdapter(StatusStreamFrame)
data_app_directives = TypeAdapter(DataAppDirective)


def _generator():
    spec = importlib.util.spec_from_file_location(
        "generate_chat_frames_schema", REPO_ROOT / "scripts" / "generate_chat_frames_schema.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_frame_schema_is_current():
    assert _generator().build_document() == json.loads(SNAPSHOT.read_text()), (
        "tests/snapshots/chat_frames.json is stale. Run: make update-chat-frames (then commit both files)"
    )


_PREVIEW = {"render": "data_app_preview", "slug": "sales", "url": "https://apps.example.com/sales"}

_RUNNER_TURN = [
    {"type": "token", "text": "Checking. "},
    {
        "type": "tool_call",
        "id": "toolu_1",
        "tool_use_id": "toolu_1",
        "tool": "mcp__agnes__agnes_data_app_preview",
        "args": {"slug": "sales"},
        "emitted_at": 1.5,
    },
    {
        "type": "tool_result",
        "id": "toolu_1",
        "tool_use_id": "toolu_1",
        "tool": "mcp__agnes__agnes_data_app_preview",
        "result": json.dumps(_PREVIEW),
        "is_error": False,
        "emitted_at": 2.0,
    },
    {
        "type": "approval_request",
        "request_id": "appr-1-abc",
        "tool": "Bash",
        "command": "rm -rf /tmp/scratch",
        "reason": "Deletes files",
        "timeout_seconds": 300,
        "tool_use_id": "toolu_2",
        "arguments": {"command": "rm -rf /tmp/scratch"},
    },
    {"type": "approval_resolved", "request_id": "appr-1-abc", "decision": "allow", "tool_use_id": "toolu_2"},
    {
        "type": "question_request",
        "request_id": "ques-1-abc",
        "questions": [
            {
                "question": "Which region?",
                "header": "Region",
                "options": [{"label": "EU", "description": "Europe"}, {"label": "US"}],
                "multiSelect": False,
            }
        ],
        "timeout_seconds": 300,
    },
    {
        "type": "question_resolved",
        "request_id": "ques-1-abc",
        "decision": "answered",
        "answers": {"Which region?": "EU"},
    },
    {"type": "confirmation_required", "reason": "tool_call_budget", "budget": 50},
    {"type": "token", "text": "Done."},
    {
        "type": "assistant_message",
        "content": "Checking. Done.\n\n```sources\ntable: orders\n```",
        "tokens_in": 10,
        "tokens_out": 5,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "model": "claude-sonnet-5-5",
    },
    {"type": "done"},
]


async def _drive_a_turn(repo: ChatRepository, mgr: ChatManager) -> FakeWS:
    handle = FakeHandle()
    mgr._provider.spawn = AsyncMock(return_value=handle)
    session = await mgr.create_session(user_email="u@x.com", surface=Surface.WEB, title="First")
    ws = FakeWS()
    attach = asyncio.create_task(mgr.attach(session.id, ws))
    assert await _wait_until(lambda: session.id in mgr._live)
    await mgr.send_user_message(session.id, "hello", sender_email="u@x.com")
    for frame in _RUNNER_TURN:
        handle.emit(frame)
        if frame["type"] == "approval_request":
            assert await _wait_until(lambda: handle.pump_parked)
            await mgr.deliver_approval_decision(session.id, "appr-1-abc", "allow", sender_email="u@x.com")
        if frame["type"] == "question_request":
            assert await _wait_until(lambda: handle.pump_parked)
            await mgr.deliver_question_answer(
                session.id, "ques-1-abc", answers={"Which region?": "EU"}, sender_email="u@x.com"
            )
    assert await _wait_until(lambda: any(m.role == "assistant" for m in repo.list_messages(session.id)))
    assert await _wait_until(lambda: handle.pump_parked)
    await mgr.send_user_message(session.id, "again", sender_email="u@x.com")
    handle.emit({"type": "tool_call", "tool_use_id": "toolu_3", "tool": "Bash", "args": {"command": "sleep 9"}})
    assert await _wait_until(lambda: handle.pump_parked)
    await mgr.cancel(session.id)
    assert await _wait_until(lambda: any(f.get("type") == "cancelled" for f in ws.sent))
    repo.set_title(session.id, "Renamed")
    await mgr.announce_title(session.id)
    handle.emit_eof()
    attach.cancel()
    return ws


def test_every_frame_a_turn_broadcasts_matches_the_protocol(tmp_path):
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    mgr = ChatManager(
        provider=AsyncMock(),
        workdir_mgr=_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )
    ws = asyncio.run(_drive_a_turn(repo, mgr))

    for frame in ws.sent:
        server_frames.validate_python(frame)
    seen = {frame["type"] for frame in ws.sent}
    assert {
        "ready",
        "token",
        "tool_call",
        "tool_result",
        "approval_request",
        "approval_resolved",
        "question_request",
        "question_resolved",
        "confirmation_required",
        "assistant_message",
        "done",
        "cancelled",
        "session_renamed",
    } <= seen
    preview = next(f for f in ws.sent if f["type"] == "tool_result" and f.get("tool_use_id") == "toolu_1")
    data_app_directives.validate_python(json.loads(preview["result"]))


@pytest.fixture
def chat_client():
    from fastapi.testclient import TestClient

    from tests.test_chat_api import _make_app_with_fake_provider

    return TestClient(_make_app_with_fake_provider())


def _receive_until(ws, frame_type: str) -> list[dict]:
    frames = [ws.receive_json()]
    while frames[-1]["type"] != frame_type:
        frames.append(ws.receive_json())
    return frames


def test_every_answer_frame_the_stream_sends_matches_the_protocol(chat_client):
    chat_id = chat_client.post("/api/chat/sessions", json={"surface": "web"}).json()["id"]
    ws_url = chat_client.post(f"/api/chat/sessions/{chat_id}/ticket").json()["ws_url"]
    sent = [
        {"type": "ping"},
        {"type": "user_msg", "text": "hello", "client_msg_id": "submit-1"},
        {"type": "user_msg", "text": "see", "client_msg_id": "submit-2", "artifacts": [{"ref": "bad ref!"}]},
        {"type": "cancel"},
        {"type": "approval_decision", "request_id": "appr-unknown", "decision": "deny"},
        {"type": "question_answer", "request_id": "ques-unknown", "dismissed": True},
    ]
    received: list[dict] = []
    with chat_client.websocket_connect(ws_url) as ws:
        received += _receive_until(ws, "ready")
        ws.send_json(sent[0])
        received += _receive_until(ws, "pong")
        ws.send_json(sent[1])
        received += _receive_until(ws, "user_message_ack")
        ws.send_json(sent[2])
        received += _receive_until(ws, "user_message_nack")
        ws.send_json(sent[3])
        received += _receive_until(ws, "cancel_result")
        ws.send_json(sent[4])
        ws.send_json(sent[5])
        ws.send_json(sent[0])
        received += _receive_until(ws, "pong")

    assert {"ready", "pong", "user_message_ack", "user_message_nack", "cancel_result"} <= {f["type"] for f in received}
    for frame in sent:
        client_frames.validate_python(frame)
    for frame in received:
        server_frames.validate_python(frame)


def test_a_session_plugins_changed_refusal_matches_the_protocol():
    refusals = [
        {"type": "error", "kind": "session_plugins_changed", "message": "Plugin access changed.", "persisted": False},
        {
            "type": "error",
            "kind": "session_plugins_changed",
            "message": "Plugin access changed.",
            "persisted": True,
            "client_msg_id": "submit-1",
            "message_id": "msg_1",
        },
        {
            "type": "error",
            "kind": "session_plugins_unverifiable",
            "message": "Plugins can't be checked.",
            "persisted": False,
            "cause": "agent_owner_unavailable",
            "fixed_by": "admin",
            "actions": ["continue_without_plugins", "retry"],
        },
    ]

    for refusal in refusals:
        frame = server_frames.validate_python(refusal)
        assert frame.model_dump(exclude_unset=True) == refusal


def test_every_status_stream_frame_matches_the_protocol(chat_client):
    from app.chat.session_status import publish_session_status
    from app.coordination.factory import coordination

    ticket = chat_client.post("/api/chat/status/ticket").json()["ws_ticket"]
    with chat_client.websocket_connect(f"/api/chat/status/stream?ticket={ticket}") as ws:
        received = [ws.receive_json()]
        ws.send_json({"type": "ping"})
        received.append(ws.receive_json())
        publish_session_status(
            "alice@test.com",
            {
                "chat_id": "chat-a",
                "state": "idle",
                "outcome": "completed",
                "turn_id": "t1",
                "at": "2026-10-16T00:00:00+00:00",
            },
        )
        received.append(ws.receive_json())
        coordination().publish(
            "chat-status:alice@test.com",
            json.dumps(
                {
                    "type": "background_result_ready",
                    "chat_id": "chat-a",
                    "message_id": "result-a",
                    "run_id": "run-a",
                }
            ),
        )
        received.append(ws.receive_json())

    assert [frame["type"] for frame in received] == ["ready", "pong", "session_status", "background_result_ready"]
    for frame in received:
        status_frames.validate_python(frame)
