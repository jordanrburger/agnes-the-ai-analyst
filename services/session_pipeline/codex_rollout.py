from __future__ import annotations

import json
from typing import Any

_TOTAL_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")


def is_codex_rollout(first_record: Any) -> bool:
    return isinstance(first_record, dict) and first_record.get("type") == "session_meta"


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _totals(info: Any) -> dict[str, int] | None:
    if not isinstance(info, dict):
        return None
    total = info.get("total_token_usage")
    if not isinstance(total, dict):
        return None
    return {key: _int(total.get(key)) for key in _TOTAL_KEYS}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
    return "\n".join(p for p in parts if p)


def _tool_input(arguments: Any) -> Any:
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except ValueError:
            return {"arguments": arguments}
    return arguments if arguments is not None else {}


def _turn_usage(records: list[dict]) -> dict[int, dict[str, int]]:
    last_by_turn: dict[int, dict[str, int]] = {}
    turn = -1
    for rec in records:
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            continue
        if rtype == "turn_context":
            turn += 1
        elif rtype == "event_msg" and payload.get("type") == "token_count":
            totals = _totals(payload.get("info"))
            if totals is not None:
                last_by_turn[max(turn, 0)] = totals
    usage: dict[int, dict[str, int]] = {}
    previous = {key: 0 for key in _TOTAL_KEYS}
    for idx in sorted(last_by_turn):
        cur = last_by_turn[idx]
        reset = any(cur[key] < previous[key] for key in _TOTAL_KEYS)
        delta = {key: (cur[key] if reset else cur[key] - previous[key]) for key in _TOTAL_KEYS}
        cached = min(delta["cached_input_tokens"], delta["input_tokens"])
        usage[idx] = {
            "input_tokens": delta["input_tokens"] - cached,
            "output_tokens": delta["output_tokens"],
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": delta["cache_write_input_tokens"],
        }
        previous = cur
    return usage


_TURN_END_EVENTS = ("task_complete", "turn_complete", "turn_aborted")
_CALL_TYPES = ("function_call", "custom_tool_call")
_CALL_OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output")


def _output_text(output: Any) -> str:
    if isinstance(output, str):
        return output
    if output and isinstance(output, list):
        if all(isinstance(item, dict) and isinstance(item.get("text"), str) for item in output):
            return _text_of(output)
    return json.dumps(output)


def convert(records: list[dict]) -> list[dict]:
    records = [r for r in records if isinstance(r, dict)]
    meta: dict[str, Any] = {}
    for rec in records:
        if rec.get("type") == "session_meta" and isinstance(rec.get("payload"), dict):
            meta = rec["payload"]
            break
    sid = _str(meta.get("id")) or ""
    session_cwd = _str(meta.get("cwd"))
    version = _str(meta.get("cli_version"))
    usage_by_turn = _turn_usage(records)

    out: list[dict] = []
    prev_uuid: str | None = None
    turn = -1
    model: str | None = None
    cwd = session_cwd
    turn_rec: dict = {}
    turn_index = 0
    turn_reply: int | None = None
    turn_open = False

    def emit(rec: dict, index: int, kind: str, message: dict, suffix: str = "") -> None:
        nonlocal prev_uuid
        ordinal = rec.get("ordinal")
        uuid = f"{sid}:{ordinal if isinstance(ordinal, int) else index}{suffix}"
        record = {
            "type": kind,
            "uuid": uuid,
            "parentUuid": prev_uuid,
            "timestamp": rec.get("timestamp"),
            "sessionId": sid,
            "cwd": cwd,
            "client": "codex",
            "codex_cli_version": version,
            "message": message,
        }
        out.append(record)
        prev_uuid = uuid

    def assistant(rec: dict, index: int, content: list[dict]) -> None:
        nonlocal turn_reply
        emit(rec, index, "assistant", {"role": "assistant", "model": model, "content": content})
        if turn_open:
            turn_reply = len(out) - 1

    def close_turn() -> None:
        nonlocal turn_open
        if not turn_open:
            return
        turn_open = False
        usage = usage_by_turn.get(turn)
        if usage is None:
            return
        if turn_reply is not None:
            out[turn_reply]["message"]["usage"] = dict(usage)
            return
        message = {"role": "assistant", "model": model, "content": [], "usage": dict(usage)}
        emit(turn_rec, turn_index, "assistant", message, suffix=":usage")

    for index, rec in enumerate(records):
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            continue
        if rtype == "turn_context":
            close_turn()
            turn += 1
            turn_rec, turn_index, turn_reply, turn_open = rec, index, None, True
            model = _str(payload.get("model")) or model
            cwd = _str(payload.get("cwd")) or session_cwd
            continue
        if rtype == "event_msg" and payload.get("type") in _TURN_END_EVENTS:
            close_turn()
            continue
        if rtype != "response_item":
            continue
        ptype = payload.get("type")
        if ptype == "message":
            text = _text_of(payload.get("content"))
            if payload.get("role") == "user":
                emit(rec, index, "user", {"role": "user", "content": [{"type": "text", "text": text}]})
            elif payload.get("role") == "assistant":
                assistant(rec, index, [{"type": "text", "text": text}])
        elif ptype in _CALL_TYPES:
            arguments = payload.get("arguments") if ptype == "function_call" else payload.get("input")
            assistant(
                rec,
                index,
                [
                    {
                        "type": "tool_use",
                        "id": str(payload.get("call_id") or ""),
                        "name": str(payload.get("name") or ""),
                        "input": _tool_input(arguments),
                    }
                ],
            )
        elif ptype in _CALL_OUTPUT_TYPES:
            emit(
                rec,
                index,
                "user",
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": str(payload.get("call_id") or ""),
                            "content": _output_text(payload.get("output")),
                        }
                    ],
                },
            )
    return out
