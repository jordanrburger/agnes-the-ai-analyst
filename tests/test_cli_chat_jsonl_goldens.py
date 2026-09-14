"""Golden stdout transcripts for `agnes chat --jsonl`.

Each fixture under `tests/fixtures/chat_jsonl/*.jsonl` is a full recorded
stdout transcript of one real `--jsonl` subprocess session, generated (never
hand-written, `death_without_exit` excepted — see its docstring in
`tests/test_cli_chat_jsonl.py::TestGoldenTranscripts`) by the scenarios in
`TestGoldenTranscripts` via:

    AGNES_REGEN_GOLDENS=1 .venv/bin/pytest tests/test_cli_chat_jsonl.py -k Golden -q

They are shared with the macOS desktop's Swift parser tests (design doc
`docs/superpowers/specs/2026-09-14-cli-chat-jsonl-session-protocol-design.md`,
Testing section: "Golden transcripts ... The Swift parser test must accept
every file"). This file only checks that every fixture is well-formed on the
Python side: one JSON object per line, `HELLO` first, every record's `type`
in the closed vocabulary with an `op_id` key present, and — except
`death_without_exit`, which models the child dying (`kill -9`) without ever
writing a final record — `CLI_EXIT` last.

`FREE_FIELDS` and `_normalize` are the "modulo the documented free fields"
rule `tests/test_cli_chat_jsonl.py`'s `_record_transcript` helper uses to
compare a freshly recorded transcript against the committed fixture:
`cli_version` varies with the installed CLI, and an `EVENT`'s `sse_id` is an
opaque per-run SSE record id — neither is part of the protocol's observable
behavior. A `TURN_END.error.hint` (`transport_error` outcome only, see
`cli/client.py::_translate_transport_error`) always ends with
`Full traceback: <path under AGNES_CONFIG_DIR>/last-error.log`, which is a
fresh temp directory per test run — also normalized away, even though the
error's `message` field (what actually differs between failure kinds) is
stable and left untouched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chat_jsonl"

FREE_FIELDS = {"cli_version"}


def _normalize(rec: dict) -> dict:
    rec = dict(rec)
    for k in FREE_FIELDS:
        rec.pop(k, None)
    if rec.get("type") == "EVENT" and rec.get("sse_id"):
        rec["sse_id"] = "<id>"
    err = rec.get("error")
    if isinstance(err, dict) and isinstance(err.get("hint"), str):
        rec = {**rec, "error": {**err, "hint": "<hint>"}}
    return rec


@pytest.mark.parametrize(
    "name",
    [
        "success",
        "cancel_ack_first",
        "cancel_turn_end_first",
        "transport_uncertain",
        "rejected_409",
        "fatal_version_floor",
        "death_without_exit",
    ],
)
def test_golden_parses_and_matches_vocabularies(name):
    lines = (FIXTURES / f"{name}.jsonl").read_bytes().split(b"\n")
    recs = [json.loads(line) for line in lines if line]
    assert recs[0]["type"] == "HELLO"
    for r in recs:
        assert r["type"] in {"HELLO", "SESSION", "EVENT", "TURN_END", "OP_RESULT", "CLI_ERROR", "FATAL", "CLI_EXIT"}
        assert "op_id" in r
    if name != "death_without_exit":
        assert recs[-1]["type"] == "CLI_EXIT"
