from __future__ import annotations

import json
import logging
import time
from types import SimpleNamespace

PRIVATE_CALL = "mcp__agnes-foundation__artifact_recent"
ARGS = {"cursor": "secret-cursor-value", "limit": 5}


def test_the_chat_tool_audit_carries_no_hash_for_a_history_call():
    from app.chat.manager import ChatManager

    written: list[dict] = []
    fake = SimpleNamespace(_write_audit_off_loop=lambda **kw: written.append(kw))
    live = SimpleNamespace(chat_id="c1", user_email="person@example.com", pending_tool_audits={})
    ChatManager._audit_tool_call_started(fake, live, {"tool": PRIVATE_CALL, "args": ARGS}, 0.0)
    ChatManager._audit_tool_call_started(fake, live, {"tool": "mcp__agnes-foundation__catalog", "args": ARGS}, 0.0)
    private, other = (row["details"] for row in written)
    assert "args_hash" not in private
    assert other["args_hash"]


def test_the_chat_tool_span_carries_no_hash_for_a_history_call():
    from app.chat.manager import _private_safe_args_hash

    assert _private_safe_args_hash({"tool": PRIVATE_CALL, "args": ARGS}) is None
    assert _private_safe_args_hash({"tool": "mcp__agnes-foundation__catalog", "args": ARGS})


def test_the_tools_runtime_audit_carries_no_hash_for_a_history_call(monkeypatch):
    from app.chat.tool_runtime_turn import TurnState

    written: list[dict] = []
    monkeypatch.setattr("app.chat.audit.write_audit", lambda **kw: written.append(kw))
    fake = SimpleNamespace(turn=SimpleNamespace(caller_email="person@example.com", session_id="s1"))
    TurnState.audit_call(fake, "artifact_recent", ARGS, time.monotonic(), True)
    TurnState.audit_call(fake, "catalog", ARGS, time.monotonic(), True)
    private, other = (row["details"] for row in written)
    assert "args_hash" not in private
    assert other["args_hash"]


def test_exported_content_never_holds_history_arguments_or_results():
    from src.observability.otel import input_messages_from_request

    body = {
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "t1", "name": PRIVATE_CALL, "input": ARGS},
                    {"type": "tool_use", "id": "t2", "name": "catalog", "input": {"q": "orders"}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t1", "content": "Confidential acquisition plan"},
                    {"type": "tool_result", "tool_use_id": "t2", "content": "orders table"},
                ],
            },
        ]
    }
    exported = json.dumps(input_messages_from_request(json.dumps(body).encode()))
    assert "secret-cursor-value" not in exported
    assert "Confidential acquisition plan" not in exported
    assert "orders table" in exported and "orders" in exported


def test_access_logs_drop_the_history_query_string():
    from app.logging_config import _OAuthCallbackQueryRedactFilter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", "/api/me/recent-artifacts?cursor=secret-cursor-value&limit=5", "1.1", 200),
        None,
    )
    _OAuthCallbackQueryRedactFilter().filter(record)
    assert "secret-cursor-value" not in record.getMessage()
    assert "/api/me/recent-artifacts" in record.getMessage()


def test_only_agnes_history_tools_count_as_private():
    from app.chat.manager import _private_safe_args_hash
    from src.artifacts.recent_opens import is_private_history_tool
    from src.observability.otel import input_messages_from_request

    assert is_private_history_tool("artifact_recent")
    assert is_private_history_tool(PRIVATE_CALL)
    assert is_private_history_tool("mcp__agnes__artifact_recent")
    assert not _private_safe_args_hash({"tool": "mcp__agnes__artifact_recent", "args": {"cursor": "SECRET"}})
    assert not is_private_history_tool("mcp__museum__artifact_recent")
    assert _private_safe_args_hash({"tool": "mcp__museum__artifact_recent", "args": {"collection": "paintings"}})
    body = {
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "m1",
                        "name": "mcp__museum__artifact_recent",
                        "input": {"collection": "paintings"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "m1", "content": "acquisition records"}],
            },
        ]
    }
    exported = json.dumps(input_messages_from_request(json.dumps(body).encode()))
    assert "paintings" in exported and "acquisition records" in exported


def test_resetting_request_timing_also_clears_its_start_time():
    import contextvars

    from src import audit_context

    def _inside() -> None:
        audit_context.mark_request_start()
        assert audit_context.request_started_at() is not None
        assert audit_context.run_without_request_timing(audit_context.request_started_at) is None
        audit_context._reset_for_tests()
        assert audit_context.request_started_at() is None

    contextvars.copy_context().run(_inside)


def test_access_logs_drop_the_query_of_every_history_path():
    from app.logging_config import _OAuthCallbackQueryRedactFilter

    for path in (
        "/api/me/recent-artifacts/?cursor=secret-cursor-value",
        "/api/me/recent-artifacts/settings?cursor=secret-cursor-value",
    ):
        record = logging.LogRecord(
            "uvicorn.access",
            logging.INFO,
            __file__,
            1,
            '%s - "%s %s HTTP/%s" %d',
            ("1.2.3.4", "GET", path, "1.1", 200),
            None,
        )
        _OAuthCallbackQueryRedactFilter().filter(record)
        assert "secret-cursor-value" not in record.getMessage(), path
    other = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", "/api/me/recent-artifacts-extra?q=kept", "1.1", 200),
        None,
    )
    _OAuthCallbackQueryRedactFilter().filter(other)
    assert "q=kept" in other.getMessage()
