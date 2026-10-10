from __future__ import annotations

import hashlib
import json
from pathlib import Path

from services.session_pipeline.lib import parse_jsonl
from services.session_processors.usage_lib import USAGE_PROCESSOR_VERSION, iter_events

FIXTURES_ROOT = Path(__file__).resolve().parent / "fixtures"
FIXTURES = sorted(
    [
        *(FIXTURES_ROOT / "sessions" / "usage").glob("*.jsonl"),
        *(FIXTURES_ROOT / "session_telemetry").glob("*/transcript.jsonl"),
        *(FIXTURES_ROOT / "codex").glob("*.jsonl"),
    ]
)


class _Lookup:
    def resolve(self, event):
        ident = event.skill_name or event.subagent_type or event.command_name or ""
        if ident.startswith("myplug:"):
            return ("curated", "myplug", ident.split(":", 1)[1], "skill")
        if ident.startswith("flea:"):
            return ("flea", "", ident.split(":", 1)[1], "skill")
        return ("builtin", "", None, None)


def _reference_rows(events, session_id, session_file, username, user_id, lookup):
    rows = []
    for e in events:
        source, parent_plugin, _local, _type = lookup.resolve(e)
        ref_id = parent_plugin or None
        id_input = (
            f"{session_id}|{e.event_uuid or ''}|{e.tool_id or ''}"
            f"|{e.event_type}|{e.tool_name or ''}"
            f"|{e.command_name or ''}"
        )
        rows.append(
            {
                "id": hashlib.sha256(id_input.encode()).hexdigest(),
                "session_id": session_id,
                "session_file": session_file,
                "username": username,
                "user_id": user_id,
                "event_uuid": e.event_uuid,
                "parent_uuid": e.parent_uuid,
                "event_type": e.event_type,
                "tool_name": e.tool_name,
                "skill_name": e.skill_name,
                "subagent_type": e.subagent_type,
                "command_name": e.command_name,
                "is_error": e.is_error,
                "source": source,
                "ref_id": ref_id,
                "model": e.model,
                "cwd": e.cwd,
                "occurred_at": e.occurred_at,
                "processor_version": USAGE_PROCESSOR_VERSION,
            }
        )
    return rows


def test_the_shared_helper_builds_the_rows_the_file_path_always_built():
    from services.session_processors.usage_lib import usage_event_rows

    built = 0
    for path in FIXTURES:
        events = list(iter_events(parse_jsonl(path)))
        expected = _reference_rows(events, "sess-1", "u1/x.jsonl", "alice@example.com", "u1", _Lookup())
        actual = usage_event_rows(
            events, session_id="sess-1", session_file="u1/x.jsonl", username="alice@example.com", user_id="u1",
            lookup=_Lookup(),
        )
        assert json.dumps(actual, default=str) == json.dumps(expected, default=str), path.name
        built += len(actual)
    assert built > 0


def test_the_rows_carry_the_lookup_source_and_ref_id():
    from services.session_processors.usage_lib import usage_event_rows

    rows = []
    for path in FIXTURES:
        events = list(iter_events(parse_jsonl(path)))
        rows += usage_event_rows(
            events, session_id="s", session_file="u1/x.jsonl", username="a", user_id="u1", lookup=_Lookup()
        )
    assert any(r["source"] == "curated" and r["ref_id"] == "myplug" for r in rows)
    assert any(r["source"] == "flea" and r["ref_id"] is None for r in rows)
    assert any(r["source"] == "builtin" and r["ref_id"] is None for r in rows)
