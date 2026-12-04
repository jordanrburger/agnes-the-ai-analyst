from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_UNSIGNED_THOUGHT = "skip_thought_signature_validator"


def read_body(raw: bytes) -> tuple[dict[str, Any], str] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    model = body.get("model") if isinstance(body, dict) else None
    if not isinstance(model, str) or not model.strip():
        return None
    return body, model


def _prepare_completions(body: dict[str, Any]) -> bool:
    changed = False
    messages = body.get("messages")
    for message in messages if isinstance(messages, list) else ():
        if (
            isinstance(message, dict)
            and message.get("role") == "assistant"
            and message.get("content") is None
            and not (message.get("tool_calls") or message.get("function_call"))
        ):
            message["content"] = ""
            changed = True
    if body.get("stream") is True:
        options = body.get("stream_options")
        if not isinstance(options, dict) or options.get("include_usage") is not True:
            body["stream_options"] = {**(options if isinstance(options, dict) else {}), "include_usage": True}
            changed = True
    return changed


def _vertex_body(body: dict[str, Any], model: str) -> None:
    body["model"] = model
    messages = body.get("messages")
    for message in messages if isinstance(messages, list) and model.startswith("google/") else []:
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        first = calls[0] if isinstance(calls, list) and calls else None
        if not isinstance(first, dict):
            continue
        extra = first.get("extra_content")
        extra = extra if isinstance(extra, dict) else {}
        google = extra.get("google")
        google = google if isinstance(google, dict) else {}
        if not google.get("thought_signature"):
            first["extra_content"] = {**extra, "google": {**google, "thought_signature": _UNSIGNED_THOUGHT}}


def _tier_body(body: dict[str, Any], model: str, effort: str | None, responses: bool) -> None:
    body["model"] = model
    if responses:
        reasoning = body.get("reasoning")
        reasoning = {**reasoning} if isinstance(reasoning, dict) else {}
        reasoning.pop("effort", None)
        if effort is not None:
            reasoning["effort"] = effort
        body.pop("reasoning", None)
        if reasoning:
            body["reasoning"] = reasoning
    else:
        body.pop("reasoning_effort", None)
        if effort is not None:
            body["reasoning_effort"] = effort


def rewrite_body(
    body: dict[str, Any], responses: bool, override_model: str | None, effort: str | None, vertex_model: str | None
) -> bool:
    if responses:
        changed = body.get("store") is not False
        if changed:
            body["store"] = False
    else:
        changed = _prepare_completions(body)
    if override_model is not None:
        _tier_body(body, override_model, effort, responses)
        changed = True
    if vertex_model is not None:
        _vertex_body(body, vertex_model)
        changed = True
    return changed


def request_file_model(path: Path) -> str | None:
    parsed = read_body(path.read_bytes())
    return parsed[1] if parsed is not None else None


def rewrite_request_file(
    path: Path, responses: bool, override_model: str | None, effort: str | None, vertex_model: str | None
) -> bool:
    body = json.loads(path.read_bytes())
    changed = rewrite_body(body, responses, override_model, effort, vertex_model)
    if changed:
        path.write_bytes(json.dumps(body).encode())
    return changed
