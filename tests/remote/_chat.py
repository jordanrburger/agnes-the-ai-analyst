from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Self

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from tests.remote._client import RemoteClient, brief, error_code, json_or_none
from tests.remote._config import RemoteConfig

LONG_PROMPT = "Count slowly from 1 to 150, one number per line, nothing else."
SHORT_PROMPT = "Reply with exactly the word PONG and nothing else."
EXPECTED_SHORT = "PONG"
LONG_TAIL = "150"
TERMINAL_EVENTS = ("RUN_FINISHED", "RUN_ERROR")
RATE_LIMIT_MARKERS = ("429", "rate_limit", "burst")
RATE_LIMITED_CODE = "rate_limited"
TERMINAL_KEYS = ("type", "code", "message", "retry_after_seconds")
IDLE_FRAME_TYPES = frozenset({"user_message_ack", "ready", "runner_ready", "user_msg", "status", "presence"})


def is_idle_frame(frame: dict) -> bool:
    if frame.get("type") == "activity":
        return frame.get("kind") == "starting"
    return frame.get("type") in IDLE_FRAME_TYPES


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    value = float(raw) if raw else default
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


CHAT_PAUSE_S = _seconds("AGNES_RC_CHAT_PAUSE_S", 25.0)
DROP_AFTER_S = _seconds("AGNES_RC_CHAT_DROP_AFTER_S", 1.0)
CANCEL_AT_S = _seconds("AGNES_RC_CHAT_CANCEL_AT_S", 4.0)
WS_ACK_S = _seconds("AGNES_RC_WS_ACK_S", 10.0)
LATE_CANCEL_WATCH_S = _seconds("AGNES_RC_LATE_CANCEL_WATCH_S", 5.0)
WS_POLL_S = _seconds("AGNES_RC_WS_POLL_S", 0.2)

_last_turn = [0.0]
_pace_lock = threading.Lock()


def pace() -> None:
    with _pace_lock:
        wait = _last_turn[0] + CHAT_PAUSE_S - time.monotonic()
        if _last_turn[0] and wait > 0:
            time.sleep(wait)
        _last_turn[0] = time.monotonic()


def mentions_rate_limit(text: object) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in RATE_LIMIT_MARKERS)


@dataclass
class Turn:
    status: int
    code: str | None = None
    event_types: list[str] = field(default_factory=list)
    text: str = ""
    terminal: dict = field(default_factory=dict)
    dropped: bool = False

    @property
    def finished(self) -> bool:
        return self.terminal.get("type") == "RUN_FINISHED"

    @property
    def rate_limited(self) -> bool:
        return (
            self.terminal.get("code") == RATE_LIMITED_CODE
            or mentions_rate_limit(self.terminal.get("message"))
            or self.status == 429
        )

    @property
    def retry_after_s(self) -> float | None:
        value = self.terminal.get("retry_after_seconds")
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            return None
        return float(value)

    def summary(self) -> str:
        return f"status={self.status} code={self.code} terminal={self.terminal} text_chars={len(self.text)}"


def sse_turn(
    cfg: RemoteConfig,
    token: str,
    session_id: str,
    text: str,
    *,
    drop_after_s: float | None = None,
    started: threading.Event | None = None,
) -> Turn:
    deadline = time.monotonic() + (drop_after_s if drop_after_s is not None else cfg.stream_timeout_s)
    with RemoteClient(cfg.base_url, token, cfg.stream_timeout_s, label="chat:pat") as client:
        try:
            with client.stream("POST", f"/api/v1/sessions/{session_id}/messages", json={"input": text}) as response:
                if started is not None:
                    started.set()
                if response.status_code != 200:
                    response.read()
                    return Turn(status=response.status_code, code=error_code(response))
                turn = Turn(status=200)
                for line in response.iter_lines():
                    if time.monotonic() > deadline:
                        turn.dropped = drop_after_s is not None
                        break
                    if not line.startswith("data:"):
                        continue
                    try:
                        event = json.loads(line[len("data:") :].strip())
                    except json.JSONDecodeError:
                        continue
                    turn.event_types.append(str(event.get("type")))
                    if event.get("type") == "TEXT_MESSAGE_CONTENT":
                        turn.text += str(event.get("delta") or "")
                    if event.get("type") in TERMINAL_EVENTS:
                        turn.terminal = {k: event.get(k) for k in TERMINAL_KEYS if k in event}
                        break
                return turn
        finally:
            if started is not None:
                started.set()


def rate_limit_wait_s(turn: Turn, max_wait_s: float) -> float:
    retry_after = turn.retry_after_s
    return max_wait_s if retry_after is None else min(retry_after, max_wait_s)


def resend_if_rate_limited(
    turn: Turn,
    send: Callable[[], Turn],
    max_wait_s: float,
    sleep: Callable[[float], None] = time.sleep,
) -> Turn:
    if not turn.rate_limited:
        return turn
    sleep(rate_limit_wait_s(turn, max_wait_s))
    return send()


def create_agent_session(client: RemoteClient, slug: str) -> str:
    response = client.post(f"/api/v1/agents/{slug}/sessions", json={})
    assert response.status_code == 201, f"setup: agent session create must be 201; {brief(response)}"
    return (json_or_none(response) or {})["session_id"]


def create_chat(client: RemoteClient) -> str:
    response = client.post("/api/chat/sessions", json={})
    assert response.status_code in (200, 201), f"setup: chat session create; {brief(response)}"
    chat_id = (json_or_none(response) or {}).get("id")
    assert chat_id, "setup: chat session create returned no id"
    return chat_id


def transcript(client: RemoteClient, chat_id: str) -> list[dict]:
    response = client.get(f"/api/chat/sessions/{chat_id}/messages")
    assert response.status_code == 200, f"transcript read must be 200; {brief(response)}"
    body = json_or_none(response)
    rows = body.get("messages", []) if isinstance(body, dict) else body or []
    return [row for row in rows if isinstance(row, dict)]


def wait_for_rows(
    client: RemoteClient, chat_id: str, done: Callable[[list[dict]], bool], cfg: RemoteConfig
) -> list[dict]:
    deadline = time.monotonic() + cfg.stream_timeout_s
    while True:
        rows = transcript(client, chat_id)
        if done(rows) or time.monotonic() > deadline:
            return rows
        time.sleep(cfg.poll_interval_s)


def assistant_rows_for(rows: list[dict], turn_id: object) -> list[dict]:
    return [r for r in rows if r.get("role") == "assistant" and turn_id and r.get("turn_id") == turn_id]


def user_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("role") == "user"]


def content_of(row: dict) -> str:
    content = row.get("content") or row.get("text") or ""
    return content if isinstance(content, str) else json.dumps(content)


def ws_url(base_url: str, ws_path: str) -> str:
    return base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + ws_path


class WsChat:
    def __init__(self, client: RemoteClient, cfg: RemoteConfig, chat_id: str) -> None:
        ticket = client.post(f"/api/chat/sessions/{chat_id}/ticket")
        assert ticket.status_code in (200, 201), f"setup: WS ticket failed; {brief(ticket)}"
        self.t0 = time.monotonic()
        self.frames: list[dict] = []
        self._ws = connect(
            ws_url(cfg.base_url, (json_or_none(ticket) or {})["ws_url"]),
            max_size=None,
            open_timeout=cfg.http_timeout_s,
        )
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        while not self._stop.is_set():
            try:
                raw = self._ws.recv(timeout=WS_POLL_S)
            except TimeoutError:
                continue
            except ConnectionClosed:
                return
            try:
                frame = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(frame, dict):
                frame["_t"] = time.monotonic() - self.t0
                self.frames.append(frame)

    def send(self, frame: dict) -> float:
        self._ws.send(json.dumps(frame))
        return time.monotonic() - self.t0

    def wait_for(self, predicate: Callable[[dict], bool], timeout_s: float, *, after: int = 0) -> dict | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for frame in list(self.frames[after:]):
                if predicate(frame):
                    return frame
            if not self._reader.is_alive():
                return None
            time.sleep(WS_POLL_S)
        return None

    @property
    def connected(self) -> bool:
        return self._reader.is_alive()

    def count(self, frame_type: str) -> int:
        return sum(1 for f in list(self.frames) if f.get("type") == frame_type)

    def close(self) -> None:
        self._stop.set()
        self._ws.close()
        self._reader.join(timeout=WS_ACK_S)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def frame_brief(frame: dict | None) -> dict:
    if not frame:
        return {}
    return {k: frame.get(k) for k in ("type", "kind", "code", "duplicate") if k in frame}
