from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    name: str
    ordinal: int
    arguments: dict[str, Any] | None = None


class MalformedTranscript(ValueError):
    pass


def _arguments(raw: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("args", "input"):
        value = raw.get(key)
        if isinstance(value, dict):
            return value
    return None


def extract_tool_calls(messages: Iterable[dict[str, Any]]) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for message in messages:
        if not isinstance(message, dict):
            raise MalformedTranscript(f"transcript row is {type(message).__name__}, not an object")
        parts = message.get("parts")
        if parts is not None and not isinstance(parts, list):
            raise MalformedTranscript(f"`parts` is {type(parts).__name__}, not a list")
        if parts:
            for part in parts:
                if not isinstance(part, dict) or part.get("type") != "tool":
                    continue
                name = part.get("tool") or part.get("name")
                if not name:
                    continue
                calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(part)))
            continue
        raw_calls = message.get("tool_calls")
        if raw_calls is not None and not isinstance(raw_calls, list):
            raise MalformedTranscript(f"`tool_calls` is {type(raw_calls).__name__}, not a list")
        for raw in raw_calls or []:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name") or raw.get("tool")
            if not name:
                continue
            calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(raw)))
    return calls


AGNES_TOOL_PREFIX = "mcp__agnes__"


def bare_tool_name(name: str) -> str:
    return name.removeprefix(AGNES_TOOL_PREFIX)


def extract_tool_parts(messages: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise MalformedTranscript(f"transcript row is {type(message).__name__}, not an object")
        parts = message.get("parts")
        if parts is not None and not isinstance(parts, list):
            raise MalformedTranscript(f"`parts` is {type(parts).__name__}, not a list")
        for part in parts or []:
            if not isinstance(part, dict) or part.get("type") != "tool":
                continue
            name = part.get("tool") or part.get("name")
            if not name:
                continue
            found.append(
                {
                    "tool": str(name),
                    "args": _arguments(part) or {},
                    "ok": part.get("state") == "output-available" and not part.get("is_error"),
                    "result": part.get("result"),
                }
            )
    return found


def extract_tool_results(messages: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"tool": part["tool"], "result": part["result"], "is_error": False}
        for part in extract_tool_parts(messages)
        if part["ok"]
    ]
