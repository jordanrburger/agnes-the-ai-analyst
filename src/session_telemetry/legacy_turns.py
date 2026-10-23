from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from src.session_telemetry.events import SessionEvent

_FILLABLE = (
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "agent",
    "tool_name",
    "ref",
    "is_error",
    "content",
)
_ANCHORED = {"response": "usage", "tool_result": "tool_call"}


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def rows_from_events(events: Sequence[SessionEvent], *, source: str) -> list[dict]:
    merged: dict[str, dict] = {}
    for event in events:
        row = dict(event.__dict__)
        row["attrs"] = dict(event.attrs)
        row["source"] = source
        current = merged.get(event.event_key)
        if current is None:
            merged[event.event_key] = row
            continue
        for column in _FILLABLE:
            if current.get(column) is None:
                current[column] = row[column]
        current["attrs"] = {**row["attrs"], **current["attrs"]}
    if source == "telemetry":
        parents = {(r["kind"], r["ref"]): r["occurred_at"] for r in merged.values() if r.get("ref")}
        for row in merged.values():
            parent = _ANCHORED.get(row["kind"])
            if parent and (parent, row.get("ref")) in parents:
                row["occurred_at"] = parents[(parent, row["ref"])]
    return sorted(merged.values(), key=lambda r: (r["occurred_at"], r["rank"], r["seq"], r["event_key"]))


def _tool_input(row: Mapping[str, Any]) -> dict:
    content = row.get("content")
    if content:
        try:
            value = json.loads(content)
        except ValueError:
            value = None
        if isinstance(value, dict):
            return value
    command = (row.get("attrs") or {}).get("command")
    if command is not None:
        return {"command": command}
    return {"arguments": content} if content else {}


def _usage(row: Mapping[str, Any]) -> dict[str, int]:
    return {
        "input_tokens": row.get("input_tokens") or 0,
        "output_tokens": row.get("output_tokens") or 0,
        "cache_read_input_tokens": row.get("cache_read_tokens") or 0,
        "cache_creation_input_tokens": row.get("cache_write_tokens") or 0,
    }


def _named_agents(rows: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    names: dict[str, str] = {}
    for row in rows:
        agent_id = (row.get("attrs") or {}).get("agent_id")
        if agent_id and row.get("agent") and row["agent"] != agent_id:
            names[agent_id] = row["agent"]
    if not names:
        return rows
    return [{**row, "agent": names[row["agent"]]} if row.get("agent") in names else row for row in rows]


def _cwd(row: Mapping[str, Any]) -> str | None:
    return (row.get("attrs") or {}).get("cwd")


def legacy_turns(
    rows: Sequence[Mapping[str, Any]],
    *,
    client_session_id: str,
    include_agents: bool = True,
    client: str = "claude_code",
) -> list[dict]:
    rows = _named_agents(rows)
    lines: list[dict] = []
    by_ref: dict[str, dict] = {}
    current: dict[str | None, dict] = {}
    cwds: dict[str | None, str] = {}
    for row in rows:
        if value := _cwd(row):
            cwds.setdefault(row.get("agent") or None, value)

    def base(kind: str, row: Mapping[str, Any]) -> dict:
        line = {
            "type": kind,
            "uuid": row["event_key"],
            "timestamp": _iso(row["occurred_at"]),
            "sessionId": client_session_id,
            "client": client,
        }
        cwd = cwds.get(row.get("agent") or None) or cwds.get(None)
        if cwd:
            line["cwd"] = cwd
        if row.get("agent"):
            line["agent"] = row["agent"]
        return line

    def assistant(row: Mapping[str, Any], message_id: str) -> dict:
        line = base("assistant", row)
        line["message"] = {"id": message_id, "role": "assistant", "model": row.get("model"), "content": []}
        lines.append(line)
        return line

    for row in rows:
        agent = row.get("agent")
        if value := _cwd(row):
            cwds[agent or None] = value
        if agent and not include_agents:
            continue
        kind = row["kind"]
        if kind == "prompt":
            line = base("user", row)
            line["promptId"] = row["event_key"][2:]
            command = (row.get("attrs") or {}).get("command_name")
            text = f"<command-name>/{command}</command-name>" if command else (row.get("content") or "")
            line["message"] = {"role": "user", "content": text}
            lines.append(line)
        elif kind == "usage":
            message_id = (row.get("attrs") or {}).get("message_id") or row.get("ref") or row["event_key"]
            line = assistant(row, message_id)
            line["message"]["usage"] = _usage(row)
            if row.get("ref"):
                by_ref[row["ref"]] = line
            current[agent] = line
        elif kind in ("response", "thinking"):
            target = by_ref.get(row.get("ref") or "") or current.get(agent) or assistant(row, row["event_key"])
            if kind == "response":
                block = {"type": "text", "text": row.get("content") or ""}
            else:
                block = {"type": "thinking", "thinking": row.get("content") or ""}
            target["message"]["content"].append(block)
        elif kind == "tool_call":
            target = current.get(agent) or assistant(row, row["event_key"])
            target["message"]["content"].append(
                {"type": "tool_use", "id": row.get("ref"), "name": row.get("tool_name"), "input": _tool_input(row)}
            )
        elif kind == "tool_result":
            line = base("user", row)
            line["message"] = {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": row.get("ref"),
                        "is_error": bool(row.get("is_error")),
                        "content": row.get("content"),
                    }
                ],
            }
            lines.append(line)
    return lines
