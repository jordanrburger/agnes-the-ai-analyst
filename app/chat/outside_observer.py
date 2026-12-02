from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any, Literal

from app.chat.outside_content import Source, canonical_tool_name, classify_result
from app.chat.outside_values import MAX_SCAN_BYTES, extract_from_text, value_hash

logger = logging.getLogger(__name__)

Wire = Literal["anthropic", "openai_chat", "openai_responses"]

ELIGIBLE_TTL_SECONDS = 60.0
ELIGIBLE_CACHE_MAX = 4096
SEEN_MAX = 4096
MAX_BODY_BYTES = 32 * 1024 * 1024
MAX_RESULTS_PER_REQUEST = 64
MAX_RESULTS_FULL_SCAN = 1024
SERVER_RESULT_BLOCKS = frozenset({"web_search_tool_result", "web_fetch_tool_result"})
UNCLASSIFIED = Source(False, "unclassified", "unclassified")

_lock = threading.Lock()
_eligible: dict[str, float] = {}
_observed: set[str] = set()
_seen: collections.OrderedDict[tuple[str, str, str], None] = collections.OrderedDict()
_pending_calls: collections.Counter[str] = collections.Counter()


def begin_pending_call(session_id: str) -> None:
    with _lock:
        _pending_calls[session_id] += 1


def end_pending_call(session_id: str) -> None:
    with _lock:
        _pending_calls[session_id] -= 1
        if _pending_calls[session_id] <= 0:
            del _pending_calls[session_id]


def has_pending_call(session_id: str) -> bool:
    with _lock:
        return _pending_calls.get(session_id, 0) > 0


def _owner_id(session_id: str) -> str | None:
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(session_id)
    email = getattr(session, "user_email", None) if session is not None else None
    if not email:
        return None
    owner = users_repo().get_by_email(email)
    return str(owner["id"]) if owner is not None and owner.get("id") else None


def _compute_eligible(session_id: str) -> bool:
    from app.auth.admin_gate import chat_admin_writes_session_eligible

    user_id = _owner_id(session_id)
    return bool(user_id) and chat_admin_writes_session_eligible(session_id, user_id, ignore_admin_tools=True)


def outside_content_checks_on() -> bool:
    from app.auth.admin_gate import chat_admin_writes_on
    from app.switches import switch_value

    return bool(switch_value("chat_admin_outside_content")) and chat_admin_writes_on()


def _is_eligible(session_id: str) -> bool:
    if not outside_content_checks_on():
        return False
    now = time.monotonic()
    with _lock:
        expires = _eligible.get(session_id)
        if expires is not None and expires > now:
            return True
    if not _compute_eligible(session_id):
        with _lock:
            _eligible.pop(session_id, None)
        return False
    with _lock:
        if len(_eligible) >= ELIGIBLE_CACHE_MAX:
            _eligible.clear()
        _eligible[session_id] = now + ELIGIBLE_TTL_SECONDS
    return True


def _seen_key(session_id: str, call_id: str, text: str) -> tuple[str, str, str]:
    return session_id, call_id, hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _first_seen(session_id: str, call_id: str, text: str) -> bool:
    key = _seen_key(session_id, call_id, text)
    with _lock:
        if key in _seen:
            _seen.move_to_end(key)
            return False
        _seen[key] = None
        while len(_seen) > SEEN_MAX:
            _seen.popitem(last=False)
        return True


def _forget(session_id: str, call_id: str, text: str) -> None:
    with _lock:
        _seen.pop(_seen_key(session_id, call_id, text), None)


def _remember_observed(session_id: str) -> None:
    with _lock:
        if len(_observed) >= ELIGIBLE_CACHE_MAX:
            _observed.clear()
        _observed.add(session_id)


def _is_observed(session_id: str) -> bool:
    from src.repositories import chat_outside_content_repo

    with _lock:
        if session_id in _observed:
            return True
    if not chat_outside_content_repo().is_observed(session_id):
        return False
    _remember_observed(session_id)
    return True


def _mark_observed(session_id: str) -> None:
    from src.repositories import chat_outside_content_repo

    chat_outside_content_repo().mark_observed(session_id, datetime.now(UTC))
    _remember_observed(session_id)


def _turn_id(session_id: str) -> str | None:
    from app.chat.turn_context import read_turn

    record = read_turn(session_id)
    return getattr(record, "turn_id", None) if record is not None else None


def _publish(session_id: str) -> None:
    from app.chat.inbound import publish_control

    try:
        asyncio.run(publish_control(session_id, "outside_content"))
    except Exception:
        logger.warning("outside_content control not published for session %s", session_id, exc_info=True)


def record_call_taint(session_id: str, turn_id: str | None, source: Source) -> None:
    from src.audit_helpers import log_safe
    from src.repositories import chat_outside_content_repo

    created = chat_outside_content_repo().mark(
        session_id=session_id,
        source_kind=source.kind,
        source_label=source.label,
        turn_id=turn_id,
        now=datetime.now(UTC),
    )
    if created:
        log_safe(
            user_id=_owner_id(session_id),
            action="chat.outside_content.taint",
            params={"session_id": session_id, "source_kind": source.kind, "source_label": source.label},
            result="success",
            client_kind="broker",
        )
    _publish(session_id)


def taint_for_call(session_id: str, turn_id: str | None, tool: str, args: dict) -> None:
    from app.auth.admin_gate import chat_admin_writes_on
    from app.chat.outside_content import classify_call

    try:
        if not chat_admin_writes_on() or not _is_eligible(session_id):
            return
        source = classify_call(tool, args)
        if source is None or source.trusted:
            return
    except Exception:
        logger.warning(
            "outside content call could not be classified for %s; marking tainted", session_id, exc_info=True
        )
        source = UNCLASSIFIED
    record_call_taint(session_id, turn_id, source)


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content[:MAX_SCAN_BYTES]
    if isinstance(content, list):
        parts: list[str] = []
        used = 0
        for part in content:
            if used >= MAX_SCAN_BYTES:
                break
            if isinstance(part, dict):
                text = part.get("text")
                if not isinstance(text, str):
                    text = json.dumps(part, ensure_ascii=False)[:MAX_SCAN_BYTES] if part.get("type") != "image" else ""
            elif isinstance(part, str):
                text = part
            else:
                text = ""
            parts.append(text)
            used += len(text)
        return "\n".join(parts)[:MAX_SCAN_BYTES]
    return json.dumps(content, ensure_ascii=False)[:MAX_SCAN_BYTES]


def _arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _last_assistant_index(items: list, *, message_only: bool = False) -> int:
    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        if isinstance(item, dict) and item.get("role") == "assistant":
            if message_only and item.get("type", "message") != "message":
                continue
            return index
    return -1


def _anthropic_results(body: dict, full: bool = False) -> list[tuple[str, str, dict, str]]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return []
    last_assistant = _last_assistant_index(messages)
    calls: dict[str, tuple[str, dict]] = {}
    out: list[tuple[str, str, dict, str]] = []
    assistants = range(len(messages)) if full else ([last_assistant] if last_assistant >= 0 else [])
    for index in assistants:
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "tool_use" and isinstance(block.get("id"), str):
                calls[block["id"]] = (str(block.get("name") or ""), _arguments(block.get("input")))
            elif kind in SERVER_RESULT_BLOCKS:
                call_id = str(block.get("tool_use_id") or "")
                if call_id:
                    out.append((call_id, kind, {}, _text_of(block.get("content"))))
    start = 0 if full else last_assistant + 1
    for message in messages[start:]:
        if full and isinstance(message, dict) and message.get("role") == "assistant":
            continue
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") in SERVER_RESULT_BLOCKS:
                call_id = str(block.get("tool_use_id") or "")
                if call_id:
                    out.append((call_id, str(block["type"]), {}, _text_of(block.get("content"))))
            elif block.get("type") == "tool_result":
                call_id = str(block.get("tool_use_id") or "")
                name, arguments = calls.get(call_id, ("", {}))
                out.append((call_id, name, arguments, _text_of(block.get("content"))))
    return out


def _chat_results(body: dict, full: bool = False) -> list[tuple[str, str, dict, str]]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return []
    last_assistant = _last_assistant_index(messages)
    calls: dict[str, tuple[str, dict]] = {}
    assistants = range(len(messages)) if full else ([last_assistant] if last_assistant >= 0 else [])
    for index in assistants:
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            if isinstance(call, dict) and isinstance(call.get("id"), str):
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                calls[call["id"]] = (str(function.get("name") or ""), _arguments(function.get("arguments")))
    out: list[tuple[str, str, dict, str]] = []
    start = 0 if full else last_assistant + 1
    for message in messages[start:]:
        if isinstance(message, dict) and message.get("role") == "tool":
            call_id = str(message.get("tool_call_id") or "")
            name, arguments = calls.get(call_id, ("", {}))
            out.append((call_id, name, arguments, _text_of(message.get("content"))))
    return out


def _responses_results(body: dict, full: bool = False) -> list[tuple[str, str, dict, str]]:
    items = body.get("input")
    if not isinstance(items, list):
        return []
    last_assistant = -1 if full else _last_assistant_index(items, message_only=True)
    tail = items[last_assistant + 1 :]
    calls: dict[str, tuple[str, dict]] = {}
    for item in tail:
        if isinstance(item, dict) and item.get("type") == "function_call" and isinstance(item.get("call_id"), str):
            calls[item["call_id"]] = (str(item.get("name") or ""), _arguments(item.get("arguments")))
    out: list[tuple[str, str, dict, str]] = []
    for item in tail:
        if isinstance(item, dict) and item.get("type") == "function_call_output":
            call_id = str(item.get("call_id") or "")
            name, arguments = calls.get(call_id, ("", {}))
            out.append((call_id, name, arguments, _text_of(item.get("output"))))
    return out


_PARSERS = {"anthropic": _anthropic_results, "openai_chat": _chat_results, "openai_responses": _responses_results}


def _observe(session_id: str, wire: Wire, body: bytes) -> None:
    from src.repositories import chat_outside_content_repo

    if len(body) > MAX_BODY_BYTES:
        record_call_taint(session_id, _turn_id(session_id), UNCLASSIFIED)
        return
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        return
    full = not _is_observed(session_id)
    results = _PARSERS[wire](parsed, full)
    limit = MAX_RESULTS_FULL_SCAN if full else MAX_RESULTS_PER_REQUEST
    turn_id: str | None = None
    turn_read = False
    now = datetime.now(UTC)
    if len(results) > limit:
        results = results[-limit:]
        turn_id, turn_read = _turn_id(session_id), True
        record_call_taint(session_id, turn_id, UNCLASSIFIED)
    for call_id, name, arguments, text in results:
        if call_id and not _first_seen(session_id, call_id, text):
            continue
        try:
            tool = canonical_tool_name(name)
            untrusted = [s for s in classify_result(tool, arguments, text) if not s.trusted]
            if not untrusted:
                continue
            if not turn_read:
                turn_id, turn_read = _turn_id(session_id), True
            for source in untrusted:
                record_call_taint(session_id, turn_id, source)
            first = untrusted[0]
            rows = [(value_hash(v), v.kind, first.kind, first.label) for v in extract_from_text(text)]
            chat_outside_content_repo().add_values(session_id, rows, now)
        except Exception:
            if call_id:
                _forget(session_id, call_id, text)
            raise
    if full:
        _mark_observed(session_id)


def _taint_fallback(session_id: str) -> None:
    try:
        record_call_taint(session_id, None, UNCLASSIFIED)
    except Exception:
        logger.warning("outside-content fallback taint failed for session %s", session_id, exc_info=True)


def observe_completion(*, session_id: str, wire: Wire, body: bytes) -> None:
    try:
        if not session_id or not _is_eligible(session_id):
            return
    except Exception:
        logger.warning("outside-content observer could not decide eligibility for %s", session_id, exc_info=True)
        if session_id:
            _taint_fallback(session_id)
        return
    try:
        _observe(session_id, wire, body)
    except Exception:
        logger.warning("outside-content observer failed for session %s; marking tainted", session_id, exc_info=True)
        _taint_fallback(session_id)
