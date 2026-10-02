"""Convert an OpenAI Codex CLI rollout into the Claude-shaped records every
session processor already consumes.

A rollout line is ``{"ordinal", "timestamp", "type", "payload"}``; the types
this converter reads are ``session_meta``, ``turn_context``, ``response_item``
(``message`` / ``function_call`` / ``function_call_output``) and
``event_msg`` / ``token_count``. Anything else (``reasoning``, ``task_complete``,
future types) is ignored, so a newer CLI never breaks the reader.

Token usage is the one place the two formats disagree in kind: a rollout
reports CUMULATIVE totals on each ``token_count``, where a Claude record
carries the usage of one call. Summing the snapshots would count the early
turns again on every later line, so a turn's usage is the difference between
the last total seen in it and the last total of the turn before. Codex's
``input_tokens`` includes the cached part, Claude's does not, hence the
subtraction; reasoning tokens are already inside ``output_tokens``.

Pure: no DB, no I/O.
"""

from __future__ import annotations

import json
from typing import Any

_TOTAL_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")


def is_codex_rollout(first_record: Any) -> bool:
    return isinstance(first_record, dict) and first_record.get("type") == "session_meta"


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
    """``{turn index: Claude-keyed usage}`` from the cumulative totals."""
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


def convert(records: list[dict]) -> list[dict]:
    """Claude-shaped records for one rollout. Never raises on odd records."""
    records = [r for r in records if isinstance(r, dict)]
    meta: dict[str, Any] = {}
    for rec in records:
        if rec.get("type") == "session_meta" and isinstance(rec.get("payload"), dict):
            meta = rec["payload"]
            break
    sid = str(meta.get("id") or "")
    session_cwd = meta.get("cwd")
    version = meta.get("cli_version")
    usage_by_turn = _turn_usage(records)

    out: list[dict] = []
    prev_uuid: str | None = None
    turn = -1
    model: str | None = None
    cwd = session_cwd
    usage_pending = True

    def emit(rec: dict, index: int, kind: str, message: dict) -> None:
        nonlocal prev_uuid
        ordinal = rec.get("ordinal")
        uuid = f"{sid}:{ordinal if isinstance(ordinal, int) else index}"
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
        nonlocal usage_pending
        message: dict[str, Any] = {"role": "assistant", "model": model, "content": content}
        if usage_pending and max(turn, 0) in usage_by_turn:
            message["usage"] = dict(usage_by_turn[max(turn, 0)])
            usage_pending = False
        emit(rec, index, "assistant", message)

    for index, rec in enumerate(records):
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            continue
        if rtype == "turn_context":
            turn += 1
            usage_pending = True
            model = payload.get("model") or model
            cwd = payload.get("cwd") or session_cwd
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
        elif ptype == "function_call":
            assistant(
                rec,
                index,
                [
                    {
                        "type": "tool_use",
                        "id": str(payload.get("call_id") or ""),
                        "name": str(payload.get("name") or ""),
                        "input": _tool_input(payload.get("arguments")),
                    }
                ],
            )
        elif ptype == "function_call_output":
            output = payload.get("output")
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
                            "content": output if isinstance(output, str) else json.dumps(output),
                        }
                    ],
                },
            )
    return out
