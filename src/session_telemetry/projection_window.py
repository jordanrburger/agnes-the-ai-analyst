from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from services.session_processors.usage_lib import (
    SummaryFold,
    collect_error_map,
    iter_events,
    turn_usage_rows,
    usage_event_rows,
)
from src.session_telemetry.legacy_turns import OpenLine, TurnBuilder, agent_names, cwd_of, first_cwds, rename_agents

CHECKPOINT_MARGIN = timedelta(minutes=15)
STATE_VERSION = 3
_KEY_PREFIX = {"usage": "u:", "tool_call": "t:", "tool_result": "r:"}
_READ_INPUTS = ("skill", "name", "subagent_type")


class Fallback(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class ProjectionPass:
    lines: list[dict]
    event_rows: list[dict]
    summary: dict
    turns: list[dict]
    reopened: list[str]
    state: dict | None
    probe_keys: set[str]


def _tool_blocks(line: Mapping[str, Any], kind: str) -> list[dict]:
    content = (line.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [item for item in content if isinstance(item, dict) and item.get("type") == kind]


def _slim(line: dict) -> dict:
    blocks = [
        {**block, "input": {key: value for key, value in (block.get("input") or {}).items() if key in _READ_INPUTS}}
        for block in _tool_blocks(line, "tool_use")
    ]
    return copy.deepcopy({**line, "message": {**line["message"], "content": blocks}})


def _names(prior: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    names = dict(prior["names"])
    seen = set(prior["raw_agents"])
    for agent_id, name in agent_names(rows).items():
        if names.get(agent_id) != name:
            if agent_id in seen:
                raise Fallback("rename")
            names[agent_id] = name
    return names


def _check_shape(rows: Sequence[Mapping[str, Any]]) -> None:
    for row in rows:
        if row.get("source") == "file":
            raise Fallback("file_window")
        if row.get("source") != "telemetry" or (row.get("attrs") or {}).get("message_id"):
            raise Fallback("shape")
        prefix = _KEY_PREFIX.get(row["kind"])
        if prefix and row.get("ref") and row["event_key"] != prefix + row["ref"]:
            raise Fallback("shape")


def _probe_keys(
    rows: Sequence[Mapping[str, Any]], reopened: list[dict], lines: list[dict], missed: set[str]
) -> set[str]:
    keys = {"u:" + ref for ref in missed}
    for line in lines:
        if line["type"] == "assistant":
            keys.update((line["message"]["id"], "u:" + line["message"]["id"]))
    calls = {block.get("id") for line in reopened + lines for block in _tool_blocks(line, "tool_use")}
    for line in lines:
        for block in _tool_blocks(line, "tool_result"):
            if block.get("tool_use_id") and block["tool_use_id"] not in calls:
                keys.add("t:" + block["tool_use_id"])
    keys.update("r:" + row["ref"] for row in rows if row["kind"] == "tool_call" and row.get("ref"))
    return keys


def project_rows(
    session: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
    prior: Mapping[str, Any] | None = None,
    cut: datetime | None = None,
    carry_cwds: bool = False,
) -> ProjectionPass:
    if prior is None:
        names = agent_names(rows)
        seen: set[str] = set()
        open_lines: list[OpenLine] = []
        errors: dict[str, bool] = {}
        fold = SummaryFold()
    else:
        _check_shape(rows)
        names = _names(prior, rows)
        seen = set(prior["raw_agents"])
        open_lines = [(agent, ref, copy.deepcopy(line)) for agent, ref, line in prior["open"]]
        errors = dict.fromkeys(prior["errors"], True)
        fold = SummaryFold.from_state(prior["fold"])
    renamed = rename_agents(rows, names)
    if prior is not None and any(cwd_of(row) for row in renamed):
        raise Fallback("cwd")
    cwds = first_cwds(renamed) if prior is None else dict(prior.get("cwds") or [])
    builder = TurnBuilder(
        client_session_id=session["client_session_id"], client=session["client"], cwds=cwds, open_lines=open_lines
    )
    reopened = [line for _agent, _ref, line in open_lines]
    split = (
        len(rows) if cut is None else next((i for i, row in enumerate(rows) if row["occurred_at"] >= cut), len(rows))
    )
    for row in renamed[:split]:
        builder.feed(row)
    head_count = len(builder.lines)
    head_cwds = builder.cwds()
    frozen = [(open_line, _slim(open_line[2])) for open_line in builder.open_lines()]
    for row in renamed[split:]:
        builder.feed(row)
    lines = builder.lines
    event_rows = usage_event_rows(
        list(iter_events(reopened + lines, known_errors=errors)),
        session_id=session["client_session_id"],
        session_file=session_file,
        username=username,
        user_id=user_id,
        lookup=lookup,
    )
    unanswered = 0 if prior is None else prior["unanswered_prompts"]
    turns, _ = turn_usage_rows(lines, seen_prompts=fold.prompts, unanswered=unanswered)
    summary_fold = copy.deepcopy(fold)
    summary_fold.add_lines(lines)
    summary_fold.add_events(event_rows)
    state = None
    if cut is not None and (carry_cwds or not cwds):
        head = lines[:head_count]
        still_open = {id(line) for (_agent, _ref, line), _slimmed in frozen}
        closed = {line["uuid"] for line in reopened + head if id(line) not in still_open}
        _, head_unanswered = turn_usage_rows(head, seen_prompts=fold.prompts, unanswered=unanswered)
        fold.add_lines(head)
        fold.add_events([row for row in event_rows if row["event_uuid"] in closed])
        held = {block.get("id") for _open, slimmed in frozen for block in _tool_blocks(slimmed, "tool_use")}
        state = {
            "version": STATE_VERSION,
            "names": names,
            "raw_agents": sorted(seen | {row["agent"] for row in rows[:split] if row.get("agent")}),
            "open": [[agent, ref, slimmed] for (agent, ref, _line), slimmed in frozen],
            "errors": sorted((set(errors) | set(collect_error_map(head))) & held),
            "fold": fold.to_state(),
            "unanswered_prompts": head_unanswered,
            "cwds": [[agent, cwd] for agent, cwd in head_cwds.items()],
        }
    return ProjectionPass(
        lines=lines,
        event_rows=event_rows,
        summary={"session_id": session["client_session_id"], **summary_fold.finish()},
        turns=turns,
        reopened=[line["uuid"] for line in reopened],
        state=state,
        probe_keys=_probe_keys(rows, reopened, lines, builder.missed_refs) if prior is not None else set(),
    )
