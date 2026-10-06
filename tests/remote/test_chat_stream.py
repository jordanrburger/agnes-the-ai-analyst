from __future__ import annotations

import json
import time
import uuid

import pytest

from tests.remote._client import brief, json_or_none

pytestmark = [pytest.mark.remote, pytest.mark.llm]

LONG_ANSWER_PROMPT = "Write the numbers from 1 to 500 as English words, one per line. No tools."
EXPECTED_TAIL = "five hundred"


def _ws_url(base_url: str, ws_path: str) -> str:
    return base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + ws_path


def test_long_answer_turn_completes(analyst_a, remote_config):
    ws_sync = pytest.importorskip("websockets.sync.client")
    created = analyst_a.post("/api/chat/sessions", json={})
    assert created.status_code in (200, 201), f"C4-001 setup: chat session create failed; {brief(created)}"
    chat_id = (json_or_none(created) or {}).get("id")
    assert chat_id, "C4-001 setup: chat session create returned no id"
    frames: list[dict] = []
    try:
        ticket = analyst_a.post(f"/api/chat/sessions/{chat_id}/ticket")
        assert ticket.status_code in (200, 201), f"C4-001 setup: WS ticket failed; {brief(ticket)}"
        url = _ws_url(remote_config.base_url, ticket.json()["ws_url"])
        deadline = time.monotonic() + remote_config.stream_timeout_s
        with ws_sync.connect(url, max_size=None, open_timeout=remote_config.http_timeout_s) as ws:
            sent = False
            while time.monotonic() < deadline:
                try:
                    raw = ws.recv(timeout=max(0.1, deadline - time.monotonic()))
                except TimeoutError:
                    break
                try:
                    frame = json.loads(raw)
                except (TypeError, json.JSONDecodeError):
                    continue
                frames.append(frame)
                if not sent and frame.get("type") == "runner_ready":
                    ws.send(
                        json.dumps(
                            {
                                "type": "user_msg",
                                "text": LONG_ANSWER_PROMPT,
                                "client_msg_id": f"rc-regression-{uuid.uuid4().hex[:8]}",
                            }
                        )
                    )
                    sent = True
                if sent and frame.get("type") == "done":
                    break
    finally:
        analyst_a.delete(f"/api/chat/sessions/{chat_id}")
    types = [f.get("type") for f in frames]
    errors = [{k: f.get(k) for k in ("kind", "message")} for f in frames if f.get("type") == "error"]
    answer = next((f.get("content") or "" for f in reversed(frames) if f.get("type") == "assistant_message"), "")
    assert "runner_ready" in types, f"C4-001: the chat runner never became ready; frame_types={sorted(set(types))}"
    assert "done" in types, f"C4-001: the turn did not finish within {remote_config.stream_timeout_s}s"
    completed = not errors and EXPECTED_TAIL in answer.lower()
    assert completed, (
        "C4-001: a long streamed answer must complete (up to 'five hundred') without engine_error; "
        f"errors={errors} answer_chars={len(answer)}"
    )
