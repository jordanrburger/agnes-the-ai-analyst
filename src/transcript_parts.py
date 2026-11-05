from __future__ import annotations

import json
from typing import Any

from src.secret_masking import mask_secret_headers

TEXT_PART_MAX_CHARS = 32_000
TOOL_ARGS_MAX_CHARS = 8_000
TOOL_RESULT_MAX_CHARS = 8_000
MAX_JSON_DEPTH = 20
MAX_PARTS_PER_MESSAGE = 200
PAGE_CHAR_BUDGET = 1_000_000
MAX_PURCHASES = 200
DEPTH_MARKER = "[truncated: depth]"

STATE_INPUT_AVAILABLE = "input-available"


def serialized_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


INTERRUPTION_NOTICES = {
    "turn_paused": (
        "This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. "
        "Any background tasks it had started were stopped. "
        'Send "continue" to pick up where it left off.'
    ),
    "subprocess_crashed": "The sandbox stopped at this point. Everything above is what ran before it stopped.",
    "server_restarting": "The server restarted at this point. Everything above is what ran before it restarted.",
}
TURN_FAILED_REASON = "turn_failed"
TURN_FAILED_NOTICE = "The agent could not finish this answer."


def fixed_interruption_notice(content: str | None, tool_calls: Any) -> str:
    fixed = _fixed_notice(_interruption_marker(tool_calls))
    return "" if not fixed or _compact(fixed) in _compact(content or "") else fixed


def _fixed_notice(marker: dict[str, Any] | None) -> str:
    if marker is None:
        return ""
    reason = str(marker.get("reason") or "")
    if reason != TURN_FAILED_REASON:
        return INTERRUPTION_NOTICES.get(reason, "")
    message = marker.get("error_message")
    message = message.strip() if isinstance(message, str) else ""
    return message if message and message != marker.get("error_kind") else TURN_FAILED_NOTICE


def _interruption_marker(tool_calls: Any) -> dict[str, Any] | None:
    if not isinstance(tool_calls, list):
        return None
    for call in tool_calls:
        if isinstance(call, dict) and call.get("interrupted"):
            return call
    return None


def _interruption_reason(tool_calls: Any) -> str | None:
    marker = _interruption_marker(tool_calls)
    return None if marker is None else str(marker.get("reason") or "")


def _compact(text: str) -> str:
    return "".join(text.split())


def _after_compact_prefix(text: str, length: int) -> str:
    seen = 0
    for index, char in enumerate(text):
        if seen == length:
            return text[index:]
        if not char.isspace():
            seen += 1
    return ""


def interruption_notice(content: str | None, parts: list[dict[str, Any]]) -> str:
    text = (content or "").strip()
    written = _compact(
        "".join(p.get("text") or "" for p in parts if p.get("type") == "text" and isinstance(p.get("text"), str))
    )
    compact = _compact(text)
    if written and compact.startswith(written):
        text = _after_compact_prefix(text, len(written)).strip()
        compact = _compact(text)
    return "" if not compact or compact in written else text


def synthesize_parts(*, content: str | None, parts: Any, tool_calls: Any) -> list[dict[str, Any]]:
    if isinstance(parts, list) and parts:
        stored = [p for p in parts if isinstance(p, dict)]
        reason = _interruption_reason(tool_calls)
        if reason is None:
            notice = ""
        elif reason == TURN_FAILED_REASON:
            notice = fixed_interruption_notice(content, tool_calls)
        else:
            notice = interruption_notice(content, stored) or INTERRUPTION_NOTICES.get(reason, "")
        return [*stored, {"type": "text", "text": notice, "notice": True}] if notice else stored
    out: list[dict[str, Any]] = []
    if content:
        out.append({"type": "text", "text": content})
    for call in tool_calls if isinstance(tool_calls, list) else []:
        if not isinstance(call, dict) or not isinstance(call.get("tool"), str):
            continue
        out.append(
            {
                "type": "tool",
                "tool_use_id": call.get("tool_use_id"),
                "tool": call["tool"],
                "args": call.get("args") if isinstance(call.get("args"), dict) else {},
                "state": STATE_INPUT_AVAILABLE,
            }
        )
    notice = fixed_interruption_notice(content, tool_calls)
    if notice:
        out.append({"type": "text", "text": notice, "notice": True})
    return out


def _limit_depth(value: Any, depth: int = 0) -> Any:
    if isinstance(value, dict):
        if depth >= MAX_JSON_DEPTH:
            return DEPTH_MARKER
        return {k: _limit_depth(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        if depth >= MAX_JSON_DEPTH:
            return DEPTH_MARKER
        return [_limit_depth(v, depth + 1) for v in value]
    return value


def _bounded_value(value: Any, limit: int) -> tuple[Any, int | None]:
    masked = _limit_depth(mask_secret_headers(value))
    text = masked if isinstance(masked, str) else json.dumps(masked, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return masked, None
    return text[:limit], len(text)


def _bound_text(part: dict[str, Any]) -> dict[str, Any]:
    text = part.get("text")
    text = text if isinstance(text, str) else ""
    out: dict[str, Any] = {"type": "text", "text": text}
    if len(text) > TEXT_PART_MAX_CHARS:
        out["text"] = text[:TEXT_PART_MAX_CHARS]
        out["truncated"] = True
        out["original_chars"] = len(text)
    elif part.get("truncated"):
        out["truncated"] = True
        out["original_chars"] = part.get("original_chars")
    if part.get("notice"):
        out["notice"] = True
    return out


def _bound_tool(part: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": "tool",
        "tool_use_id": part.get("tool_use_id"),
        "tool": part.get("tool"),
        "state": part.get("state") or STATE_INPUT_AVAILABLE,
    }
    if "is_error" in part:
        out["is_error"] = bool(part.get("is_error"))
    if part.get("approval") is not None:
        out["approval"] = part.get("approval")
    args, args_chars = _bounded_value(part.get("args") if part.get("args") is not None else {}, TOOL_ARGS_MAX_CHARS)
    out["args"] = args
    if args_chars is not None:
        out["args_truncated"] = True
        out["args_original_chars"] = args_chars
    elif part.get("args_truncated"):
        out["args_truncated"] = True
        out["args_original_chars"] = part.get("args_original_chars")
    if "result" in part:
        result, result_chars = _bounded_value(part.get("result"), TOOL_RESULT_MAX_CHARS)
        out["result"] = result
        if result_chars is not None:
            out["result_truncated"] = True
            out["original_chars"] = result_chars
        elif part.get("result_truncated"):
            out["result_truncated"] = True
            out["original_chars"] = part.get("original_chars")
    return out


def bound_parts(parts: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    notices = [p for p in parts if p.get("notice")][:MAX_PARTS_PER_MESSAGE]
    others = [p for p in parts if not p.get("notice")]
    kept = others[: MAX_PARTS_PER_MESSAGE - len(notices)] + notices
    out = [_bound_tool(p) if p.get("type") == "tool" else _bound_text(p) for p in kept]
    return out, len(others) - (len(kept) - len(notices))


def transcript_message(message: dict[str, Any]) -> dict[str, Any]:
    parts = synthesize_parts(
        content=message.get("content"), parts=message.get("parts"), tool_calls=message.get("tool_calls")
    )
    bounded, omitted = bound_parts(parts)
    out: dict[str, Any] = {
        "id": message.get("id"),
        "role": message.get("role"),
        "created_at": message.get("created_at"),
        "parts": bounded,
    }
    if omitted:
        out["parts_omitted"] = omitted
    return out


def fit_message(message: dict[str, Any], budget: int) -> dict[str, Any]:
    if serialized_size(message) <= budget:
        return message
    all_parts = list(message.get("parts") or [])
    notices = [p for p in all_parts if p.get("notice")]
    body = [p for p in all_parts if not p.get("notice")]
    omitted = int(message.get("parts_omitted") or 0)
    fitted = dict(message)
    while body and len(body) + len(notices) > 1:
        body.pop()
        omitted += 1
        fitted = {**message, "parts": body + notices, "parts_omitted": omitted}
        if serialized_size(fitted) <= budget:
            break
    return fitted
