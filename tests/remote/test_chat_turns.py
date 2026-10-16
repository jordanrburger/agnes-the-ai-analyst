from __future__ import annotations

import re
import threading
import time
import uuid

import pytest

from tests._wait import wait_until
from tests.remote._chat import (
    CANCEL_AT_S,
    DROP_AFTER_S,
    EXPECTED_SHORT,
    LONG_PROMPT,
    LONG_TAIL,
    SHORT_PROMPT,
    WS_ACK_S,
    WsChat,
    assistant_rows_for,
    content_of,
    create_agent_session,
    create_chat,
    frame_brief,
    is_idle_frame,
    mentions_rate_limit,
    pace,
    resend_if_rate_limited,
    sse_turn,
    transcript,
    user_rows,
    wait_for_rows,
)
from tests.remote._client import brief

pytestmark = [pytest.mark.remote, pytest.mark.llm]

COUNTING = re.compile(r"\b1\s*\n\s*2\b")
QUIET_FRAME_TYPES = ("cancelled", "done", "error")


def _cmid(tag: str) -> str:
    return f"rcqa-{tag}-{uuid.uuid4().hex[:10]}"


@pytest.fixture
def agent_session(analyst_a, analyst_agent):
    pace()
    session_id = create_agent_session(analyst_a, analyst_agent.slug)
    yield session_id
    analyst_a.delete(f"/api/v1/sessions/{session_id}")


@pytest.fixture
def chat(analyst_a):
    pace()
    chat_id = create_chat(analyst_a)
    yield chat_id
    analyst_a.delete(f"/api/chat/sessions/{chat_id}")


def _skip_if_rate_limited(*turns) -> None:
    limited = [t.summary() for t in turns if t.rate_limited]
    if limited:
        pytest.skip(f"the engine's per-user burst limit refused a turn (429), not valid evidence; {limited}")


def _cancel_at(analyst_a, session_id: str, at_s: float, t0: float, into: dict) -> threading.Thread:
    def run() -> None:
        time.sleep(max(0.0, at_s - (time.monotonic() - t0)))
        into["response"] = analyst_a.post(f"/api/v1/sessions/{session_id}/cancel")

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_f1_answer_reaches_its_own_turn(analyst_a, personas, remote_config, agent_session):
    token = personas["analyst_a"].pat
    first = sse_turn(remote_config, token, agent_session, LONG_PROMPT, drop_after_s=DROP_AFTER_S * 2)
    second = sse_turn(remote_config, token, agent_session, SHORT_PROMPT)
    _skip_if_rate_limited(first, second)
    assert second.status == 200 and second.finished, f"F1/#2948: the second POST must finish; {second.summary()}"
    assert EXPECTED_SHORT in second.text and not COUNTING.search(second.text), (
        f"F1/#2948: the second stream must end with its own answer, not the dropped turn's counting; {second.summary()}"
    )
    rows = wait_for_rows(
        analyst_a, agent_session, lambda r: sum(1 for x in r if x.get("role") == "assistant") >= 2, remote_config
    )
    users = user_rows(rows)
    assert len(users) == 2, f"F1: two user rows expected, got {len(users)}"
    pong_rows = assistant_rows_for(rows, users[1].get("turn_id"))
    assert any(EXPECTED_SHORT in content_of(r) for r in pong_rows), (
        "F1/#2948: the PONG answer must be persisted under the second turn's turn_id"
    )


def test_f2_stop_with_queued_turn_still_answers_queued(analyst_a, personas, remote_config, agent_session):
    token = personas["analyst_a"].pat
    t0 = time.monotonic()
    first = sse_turn(remote_config, token, agent_session, LONG_PROMPT, drop_after_s=DROP_AFTER_S)
    result: dict = {}
    queued: dict = {}
    worker = threading.Thread(
        target=lambda: queued.update(turn=sse_turn(remote_config, token, agent_session, SHORT_PROMPT)), daemon=True
    )
    worker.start()
    canceller = _cancel_at(analyst_a, agent_session, CANCEL_AT_S, t0, result)
    canceller.join(remote_config.http_timeout_s + CANCEL_AT_S)
    worker.join(remote_config.stream_timeout_s)
    second = queued.get("turn")
    assert second is not None, "F2 setup: the queued turn's stream never ended"
    _skip_if_rate_limited(first, second)
    cancel = result.get("response")
    assert cancel is not None and cancel.status_code < 300, (
        f"F2 setup: Stop must be accepted; {cancel and brief(cancel)}"
    )
    assert second.finished and EXPECTED_SHORT in second.text, (
        "C5-001: after a Stop of the running turn, the turn queued behind it must still run and answer; "
        f"{second.summary()}"
    )


def test_c5_001_turn_right_after_stop_answers(analyst_a, personas, remote_config, agent_session):
    token = personas["analyst_a"].pat
    t0 = time.monotonic()
    result: dict = {}
    canceller = _cancel_at(analyst_a, agent_session, CANCEL_AT_S, t0, result)
    first = sse_turn(remote_config, token, agent_session, LONG_PROMPT)
    canceller.join(remote_config.http_timeout_s + CANCEL_AT_S)
    _skip_if_rate_limited(first)
    second = resend_if_rate_limited(
        sse_turn(remote_config, token, agent_session, SHORT_PROMPT),
        lambda: sse_turn(remote_config, token, agent_session, SHORT_PROMPT),
        remote_config.rate_limit_retry_max_s,
    )
    if second.rate_limited:
        pytest.skip(
            "the engine's per-user burst limit refused the follow-up turn again after one retry, "
            f"not valid evidence; {second.summary()}"
        )
    assert first.terminal, f"C5-001 setup: the stopped turn's stream must end; {first.summary()}"
    assert second.finished and EXPECTED_SHORT in second.text, (
        f"C5-001: a turn sent right after a Stop must answer, not fail with engine_error; {second.summary()}"
    )


def test_f3_targeted_cancel_drops_only_the_queued_turn(analyst_a, remote_config, chat):
    long_id, short_id = _cmid("t0"), _cmid("a")
    with WsChat(analyst_a, remote_config, chat) as ws:
        assert ws.wait_for(lambda f: f.get("type") == "ready", remote_config.stream_timeout_s), (
            "F3 setup: the chat runner never became ready"
        )
        ws.send({"type": "user_msg", "text": LONG_PROMPT, "client_msg_id": long_id})
        executing = ws.wait_for(
            lambda f: not is_idle_frame(f) and f.get("client_msg_id") != long_id,
            remote_config.stream_timeout_s,
        )
        assert executing, "F3 setup: the long turn never started executing"
        ws.send({"type": "user_msg", "text": SHORT_PROMPT, "client_msg_id": short_id})
        ack = ws.wait_for(
            lambda f: f.get("type") == "user_message_ack" and f.get("client_msg_id") == short_id, WS_ACK_S
        )
        assert ack, "F3 setup: the queued message was never acknowledged"
        target = next(
            (f.get("turn_id") for f in ws.frames if f.get("client_msg_id") == short_id and f.get("turn_id")),
            ack.get("message_id"),
        )
        ws.send({"type": "cancel", "turn_id": target})
        ws.wait_for(lambda f: f.get("type") == "done" and ws.count("done") >= 2, remote_config.stream_timeout_s)
        errors = [frame_brief(f) for f in ws.frames if f.get("type") == "error"]
    if any(mentions_rate_limit(f.get("message")) for f in errors):
        pytest.skip("the engine's per-user burst limit refused a turn (429); the run is not valid evidence")
    rows = transcript(analyst_a, chat)
    users = user_rows(rows)
    assert len(users) == 2, f"F3 setup: two user rows expected, got {len(users)}"
    long_answer = "".join(content_of(r) for r in assistant_rows_for(rows, users[0].get("turn_id")))
    queued_answer = [content_of(r) for r in assistant_rows_for(rows, users[1].get("turn_id")) if content_of(r)]
    assert long_answer.rstrip().endswith(LONG_TAIL) and not queued_answer, (
        "C5-002: a cancel naming the queued turn must drop that turn and leave the running one to finish; "
        f"long_answer_chars={len(long_answer)} queued_answered={bool(queued_answer)} errors={errors}"
    )


def test_c5_003_late_cancel_after_answer_is_silent(analyst_a, remote_config, chat):
    short_id = _cmid("late")
    with WsChat(analyst_a, remote_config, chat) as ws:
        assert ws.wait_for(lambda f: f.get("type") == "ready", remote_config.stream_timeout_s), (
            "C5-003 setup: the chat runner never became ready"
        )
        ws.send({"type": "user_msg", "text": SHORT_PROMPT, "client_msg_id": short_id})
        ack = ws.wait_for(
            lambda f: f.get("type") == "user_message_ack" and f.get("client_msg_id") == short_id, WS_ACK_S
        )
        done = ws.wait_for(lambda f: f.get("type") == "done", remote_config.stream_timeout_s)
        assert ack and done, "C5-003 setup: the short turn must be acknowledged and finish"
        before_rows = len(transcript(analyst_a, chat))
        seen = len(ws.frames)
        ws.send({"type": "cancel", "turn_id": ack.get("message_id")})
        ws.send({"type": "cancel"})

        def both_cancel_results() -> list[dict] | None:
            results = [f for f in list(ws.frames[seen:]) if f.get("type") == "cancel_result"]
            return results if len(results) >= 2 else None

        outcomes = [f.get("outcome") for f in wait_until(both_cancel_results, timeout=WS_ACK_S)]
        after = [frame_brief(f) for f in ws.frames[seen:] if f.get("type") in QUIET_FRAME_TYPES]
    assert set(outcomes) <= {"not_running", "no_runner"}, (
        f"C5-003: a Stop after the answer must reach no running turn; outcomes={outcomes}"
    )
    after_rows = len(transcript(analyst_a, chat))
    assert not after and after_rows == before_rows, (
        "C5-003: a Stop after the answer must produce no cancelled/done frame and persist no row; "
        f"frames={after} rows_before={before_rows} rows_after={after_rows}"
    )


def test_f6_resend_after_closed_send_is_acknowledged(analyst_a, remote_config, chat):
    message_id = _cmid("f6")
    with WsChat(analyst_a, remote_config, chat) as first:
        assert first.wait_for(lambda f: f.get("type") == "ready", remote_config.stream_timeout_s), (
            "F6 setup: the chat runner never became ready"
        )
        first.send({"type": "user_msg", "text": SHORT_PROMPT, "client_msg_id": message_id})
    with WsChat(analyst_a, remote_config, chat) as second:
        started = time.monotonic()
        second.send({"type": "user_msg", "text": SHORT_PROMPT, "client_msg_id": message_id})
        answer = second.wait_for(
            lambda f: f.get("client_msg_id") == message_id or f.get("type") == "error",
            remote_config.stream_timeout_s,
        )
        answered_s = time.monotonic() - started
        second.wait_for(lambda f: f.get("type") == "done", remote_config.stream_timeout_s)
    rows = [r for r in user_rows(transcript(analyst_a, chat)) if r.get("client_msg_id") == message_id]
    assert answer and answer.get("type") == "user_message_ack", (
        f"F6/#2944: a resend after a closed send must be acknowledged; got {frame_brief(answer)}"
    )
    assert answered_s < WS_ACK_S, f"F6/#2944: the resend ack took {answered_s:.1f}s (orphaned claim?)"
    assert len(rows) == 1, f"F6/#2944: exactly one user row may carry the client_msg_id, got {len(rows)}"


BURST_SESSIONS = 2
BURST_TURNS_PER_SESSION = 2


def test_w2c_003_burst_refusal_is_named_rate_limit(analyst_a, remote_config):
    pace()
    chats = [create_chat(analyst_a) for _ in range(BURST_SESSIONS)]
    sockets = [WsChat(analyst_a, remote_config, chat_id) for chat_id in chats]
    try:
        for ws in sockets:
            assert ws.wait_for(lambda f: f.get("type") == "ready", remote_config.stream_timeout_s), (
                "W2C-003 setup: a chat runner never became ready"
            )
        for _ in range(BURST_TURNS_PER_SESSION):
            for ws in sockets:
                ws.send({"type": "user_msg", "text": SHORT_PROMPT, "client_msg_id": _cmid("burst")})
        for ws in sockets:
            ws.wait_for(lambda f, ws=ws: ws.count("done") >= BURST_TURNS_PER_SESSION, remote_config.stream_timeout_s)
        refusals = [f for ws in sockets for f in ws.frames if f.get("type") == "error" and mentions_rate_limit(f)]
    finally:
        for ws in sockets:
            ws.close()
        for chat_id in chats:
            analyst_a.delete(f"/api/chat/sessions/{chat_id}")
    if not refusals:
        pytest.skip("W2C-003: the per-user burst limit was not reached in this run")
    kinds = sorted({str(f.get("kind")) for f in refusals})
    assert "engine_error" not in kinds, (
        f"W2C-003: a burst-limit refusal must reach the client as a named rate-limit error, got kinds={kinds}"
    )
