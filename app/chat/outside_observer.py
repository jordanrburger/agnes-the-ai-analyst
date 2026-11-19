from __future__ import annotations

import asyncio
import collections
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
SERVER_RESULT_BLOCKS = frozenset({"web_search_tool_result", "web_fetch_tool_result"})
UNCLASSIFIED = Source(False, "unclassified", "unclassified")

_lock = threading.Lock()
_eligible: dict[str, tuple[float, bool]] = {}
_seen: collections.OrderedDict[str, None] = collections.OrderedDict()


def _owner_id(session_id: str) -> str | None:
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(session_id)
    email = getattr(session, "user_email", None) if session is not None else None
    if not email:
        return None
    owner = users_repo().get_by_email(email)
    return str(owner["id"]) if owner is not None and owner.get("id") else None


def _compute_eligible(session_id: str) -> bool:
    from app.auth.admin_gate import chat_admin_writes_on, chat_admin_writes_session_eligible

    if not chat_admin_writes_on():
        return False
    user_id = _owner_id(session_id)
    return bool(user_id) and chat_admin_writes_session_eligible(session_id, user_id)


def _is_eligible(session_id: str) -> bool:
    now = time.monotonic()
    with _lock:
        hit = _eligible.get(session_id)
        if hit is not None and hit[0] > now:
            return hit[1]
    answer = _compute_eligible(session_id)
    with _lock:
        if len(_eligible) >= ELIGIBLE_CACHE_MAX:
            _eligible.clear()
        _eligible[session_id] = (now + ELIGIBLE_TTL_SECONDS, answer)
    return answer


def _first_seen(call_id: str) -> bool:
    with _lock:
        if call_id in _seen:
            _seen.move_to_end(call_id)
            return False
        _seen[call_id] = None
        while len(_seen) > SEEN_MAX:
            _seen.popitem(last=False)
        return True


def _forget(call_id: str) -> None:
    with _lock:
        _seen.pop(call_id, None)


def _turn_id(session_id: str) -> str | None:
    from app.chat.turn_context import read_turn

    record = read_turn(session_id)
    return getattr(record, "turn_id", None) if record is not None else None


def _publish(session_id: str) -> None:
    from app.chat.inbound import publish_control

    try:
        asyncio.run(publish_control(session_id, "outside_content"))
    except Exception:
        logger.debug("outside_content control not published for session %s", session_id, exc_info=True)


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
    if not created:
        return
    log_safe(
        user_id=_owner_id(session_id),
        action="chat.outside_content.taint",
        params={"session_id": session_id, "source_kind": source.kind, "source_label": source.label},
        result="success",
        client_kind="broker",
    )
    _publish(session_id)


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


def _anthropic_results(body: dict) -> list[tuple[str, str, dict, str]]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return []
    last_assistant = -1
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, dict) and message.get("role") == "assistant":
            last_assistant = index
            break
    calls: dict[str, tuple[str, dict]] = {}
    out: list[tuple[str, str, dict, str]] = []
    if last_assistant >= 0:
        content = messages[last_assistant].get("content")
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
    for message in messages[last_assistant + 1 :]:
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


def _chat_results(body: dict) -> list[tuple[str, str, dict, str]]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return []
    last_assistant = -1
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, dict) and message.get("role") == "assistant":
            last_assistant = index
            break
    calls: dict[str, tuple[str, dict]] = {}
    if last_assistant >= 0:
        for call in messages[last_assistant].get("tool_calls") or []:
            if isinstance(call, dict) and isinstance(call.get("id"), str):
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                calls[call["id"]] = (str(function.get("name") or ""), _arguments(function.get("arguments")))
    out: list[tuple[str, str, dict, str]] = []
    for message in messages[last_assistant + 1 :]:
        if isinstance(message, dict) and message.get("role") == "tool":
            call_id = str(message.get("tool_call_id") or "")
            name, arguments = calls.get(call_id, ("", {}))
            out.append((call_id, name, arguments, _text_of(message.get("content"))))
    return out


def _responses_results(body: dict) -> list[tuple[str, str, dict, str]]:
    items = body.get("input")
    if not isinstance(items, list):
        return []
    last_assistant = -1
    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        if isinstance(item, dict) and item.get("role") == "assistant" and item.get("type", "message") == "message":
            last_assistant = index
            break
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
    results = _PARSERS[wire](parsed)[-MAX_RESULTS_PER_REQUEST:]
    turn_id: str | None = None
    turn_read = False
    now = datetime.now(UTC)
    for call_id, name, arguments, text in results:
        if call_id and not _first_seen(call_id):
            continue
        try:
            tool = canonical_tool_name(name, wire="anthropic" if wire == "anthropic" else "openai")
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
                _forget(call_id)
            raise


def observe_completion(*, session_id: str, wire: Wire, body: bytes) -> None:
    try:
        if not session_id or not _is_eligible(session_id):
            return
    except Exception:
        logger.warning("outside-content observer could not decide eligibility for %s", session_id, exc_info=True)
        return
    try:
        _observe(session_id, wire, body)
    except Exception:
        logger.warning("outside-content observer failed for session %s; marking tainted", session_id, exc_info=True)
        try:
            record_call_taint(session_id, None, UNCLASSIFIED)
        except Exception:
            logger.warning("outside-content fallback taint failed for session %s", session_id, exc_info=True)
