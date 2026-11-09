from __future__ import annotations

from typing import Any

from app.chat import runner
from app.chat.types import Surface

SWITCH = "approval_ask_again"

REFUSED_STEP_TEXT = {
    "timeout": "Waited for your OK; not done.",
    "deny": "You said no; not done.",
    runner.UNATTENDED: "Needed an OK nobody could give here; not done.",
}


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def reply_mode(surface: Any) -> str:
    if not enabled():
        return ""
    return runner.TIMEOUT_REPLY_CARD if surface == Surface.WEB else runner.TIMEOUT_REPLY_SENTENCE


def action_of(request: dict | None) -> str:
    preview = request.get("preview") if isinstance(request, dict) else None
    sentence = preview.get("sentence") if isinstance(preview, dict) else None
    if not isinstance(sentence, list):
        return ""
    text = "".join(part["text"] for part in sentence if isinstance(part, dict) and isinstance(part.get("text"), str))
    return text.strip().removesuffix(".").strip()


def _buffered_call(turn_buffer: list, key: str) -> dict | None:
    if not key:
        return None
    for buffered in reversed(turn_buffer):
        if buffered.get("type") == "tool_call" and str(buffered.get("tool_use_id") or "") == key:
            return buffered
    return None


def stamp_action(turn_buffer: list, frame: dict, request: dict | None) -> None:
    if frame.get("decision") != "timeout" or not enabled():
        return
    action = action_of(request)
    call = _buffered_call(turn_buffer, str(frame.get("tool_use_id") or frame.get("request_id") or ""))
    if action and call is not None:
        call["approval_action"] = action


def plain_refused_result(turn_buffer: list, frame: dict) -> None:
    call = _buffered_call(turn_buffer, str(frame.get("tool_use_id") or ""))
    text = REFUSED_STEP_TEXT.get(str(call.get("approval") or "")) if call is not None else None
    if text:
        frame["result"] = text
        frame["is_error"] = True
