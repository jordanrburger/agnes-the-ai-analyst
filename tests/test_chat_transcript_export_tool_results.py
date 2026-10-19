from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cli.commands import chat as chat_mod

CHAT_JS = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat.js"

PARTS = [
    {"type": "text", "text": "Let me check."},
    {
        "type": "tool",
        "tool_use_id": "tu1",
        "tool": "wallet_purchase",
        "args": {"url": "https://m.example/data", "headers": {"X-PAYMENT": "pay-secret"}},
        "state": "output-available",
        "is_error": False,
        "result": {"status": 200, "response_headers": {"Set-Cookie": "sid=1"}, "rows": 3},
    },
    {"type": "text", "text": "It returned 3 rows."},
    {
        "type": "tool",
        "tool_use_id": "tu2",
        "tool": "Bash",
        "args": {"command": "ls"},
        "state": "output-error",
        "is_error": True,
        "result": "No such file ```x```",
    },
]
MESSAGES = [
    {"role": "user", "content": "How many rows?", "created_at": "t0"},
    {"role": "assistant", "content": "Let me check. It returned 3 rows.", "created_at": "t1", "parts": PARTS},
]


HOSTILE = [
    {
        "role": "assistant",
        "content": "",
        "created_at": "t",
        "parts": [
            {
                "type": "tool",
                "tool": "<img src=x onerror=alert(1)>",
                "args": {"command": "cat <<EOF\n```\nEOF"},
                "state": "output-available",
                "is_error": False,
                "result": "</details><script>alert(1)</script>",
            }
        ],
    }
]
INTERRUPTED = [
    {
        "role": "assistant",
        "content": "Working on it.\n\nThe question timed out.",
        "created_at": "t",
        "tool_calls": [{"interrupted": True, "reason": "timeout"}, {"tool": "Bash", "args": {"command": "ls"}}],
        "parts": [
            {"type": "text", "text": "Working on it."},
            {"type": "tool", "tool": "Bash", "args": {"command": "ls"}, "state": "input-available"},
        ],
    }
]


def _order(md: str, *needles: str) -> list[int]:
    return [md.index(n) for n in needles]


class TestCliExport:
    def test_tool_results_are_exported_in_order(self):
        md = chat_mod.render_transcript(MESSAGES)
        positions = _order(md, "Let me check.", "(wallet_purchase)", '"rows": 3', "It returned 3 rows.", "(Bash)")
        assert positions == sorted(positions)
        assert "Result:" in md
        assert "Error:" in md
        assert "No such file" in md

    def test_header_secrets_are_masked_in_args_and_results(self):
        md = chat_mod.render_transcript(MESSAGES)
        assert "pay-secret" not in md
        assert "sid=1" not in md
        assert "https://m.example/data" in md

    def test_a_result_with_backticks_gets_a_longer_fence(self):
        md = chat_mod.render_transcript(MESSAGES)
        assert "````\nNo such file ```x```\n````" in md

    def test_a_long_result_is_cut_with_a_marker(self):
        long_part = {**PARTS[3], "result": "r" * 9000}
        md = chat_mod.render_transcript([{"role": "assistant", "content": "", "created_at": "t", "parts": [long_part]}])
        assert "r" * 8001 not in md
        assert "… truncated (9000 chars)" in md

    def test_messages_without_parts_keep_the_old_layout(self):
        legacy = [
            {"role": "assistant", "content": "Done.", "created_at": "t", "tool_calls": [{"tool": "Bash", "args": {}}]}
        ]
        md = chat_mod.render_transcript(legacy)
        label = chat_mod._tool_label("Bash", {})
        assert md == (
            f"## Agnes · t\n\nDone.\n\n<details><summary>tool: {label} (Bash)</summary>\n\n```json\n{{}}\n```\n\n</details>\n"
        )

    def test_html_in_a_tool_name_or_result_is_never_raw_markup(self):
        md = chat_mod.render_transcript(HOSTILE)
        assert "<details>" not in md
        assert "**tool: &lt;img src=x onerror=alert(1)&gt;" in md
        assert "```\n</details><script>alert(1)</script>\n```" in md

    def test_argument_text_with_backticks_gets_a_longer_fence(self):
        md = chat_mod.render_transcript(HOSTILE)
        assert "````json\n" in md

    def test_an_interrupted_answer_keeps_its_notice(self):
        md = chat_mod.render_transcript(INTERRUPTED)
        assert _order(md, "Working on it.", "(Bash)", "The question timed out.") == sorted(
            _order(md, "Working on it.", "(Bash)", "The question timed out.")
        )

    def test_already_bounded_parts_keep_their_truncation_notes(self):
        part = {**PARTS[3], "result": "r" * 8000, "result_truncated": True, "original_chars": 9000}
        md = chat_mod.render_transcript([{"role": "assistant", "content": "", "created_at": "t", "parts": [part]}])
        assert "… truncated (9000 chars)" in md

    def test_parts_past_the_cap_are_counted(self):
        many = [{"type": "text", "text": f"p{i}"} for i in range(203)]
        md = chat_mod.render_transcript([{"role": "assistant", "content": "", "created_at": "t", "parts": many}])
        assert "… 3 more parts not shown" in md
        assert "p202" not in md


def _js_slice(js: str, start: str, end: str) -> str:
    return js[js.index(start) : js.index(end)]


def _web_markdown(messages: list) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    source = "\n".join(
        [
            _js_slice(js, "const _HEADER_CONTAINER_RE", "/** A labeled, syntax-highlighted JSON block"),
            _js_slice(js, "const _TRANSCRIPT_TOOL_TEXT_MAX_CHARS", "function wireCopyTranscript("),
        ]
    )
    harness = f"""
"use strict";
function _toolLabel(tool) {{ return tool; }}
function _brandName() {{ return "Agnes"; }}
function _speakerName() {{ return "Agnes"; }}
function stripNextActionsFence(s) {{ return s; }}
function formatToolCall(tc) {{ return tc && tc.tool ? {{ label: tc.tool, tool: tc.tool, argsJson: "{{}}" }} : null; }}
global.fetch = async () => ({{ ok: true, json: async () => {json.dumps(messages)} }});
{source}
fetchTranscriptMarkdown("c1", "T").then((md) => process.stdout.write(JSON.stringify({{ md }})));
"""
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["md"]


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@needs_node
def test_web_copy_transcript_exports_tool_results_masked_and_in_order():
    md = _web_markdown(MESSAGES)
    positions = _order(md, "Let me check.", "(wallet_purchase)", '"rows": 3', "It returned 3 rows.", "(Bash)")
    assert positions == sorted(positions)
    assert "pay-secret" not in md
    assert "sid=1" not in md
    assert "Error:" in md
    assert "````\nNo such file ```x```\n````" in md


@needs_node
def test_web_export_escapes_html_and_fences_arguments():
    md = _web_markdown(HOSTILE)
    assert "<details>" not in md
    assert "**tool: &lt;img src=x onerror=alert(1)&gt;" in md
    assert "```\n</details><script>alert(1)</script>\n```" in md
    assert "````json\n" in md


@needs_node
def test_web_export_keeps_the_interruption_notice_and_applies_the_cli_limits():
    md = _web_markdown(INTERRUPTED)
    assert "The question timed out." in md
    many = [{"type": "text", "text": f"p{i}"} for i in range(203)] + [{"type": "text", "text": "z" * 33000}]
    md = _web_markdown([{"role": "assistant", "content": "", "created_at": "t", "parts": many}])
    assert "… 4 more parts not shown" in md
    long_text = _web_markdown(
        [{"role": "assistant", "content": "", "created_at": "t", "parts": [{"type": "text", "text": "z" * 33000}]}]
    )
    assert "z" * 32001 not in long_text
    assert "… truncated (33000 chars)" in long_text


SPLIT_INTERRUPTED = [
    {
        "role": "assistant",
        "content": "First part.\n\nSecond part.\n\nStopped: the turn timed out.",
        "created_at": "t",
        "tool_calls": [{"interrupted": True, "reason": "timeout"}],
        "parts": [
            {"type": "text", "text": "First part."},
            {"type": "tool", "tool": "Bash", "args": {"command": "ls"}, "state": "input-available"},
            {"type": "text", "text": "Second part."},
        ],
    }
]


def test_cli_notice_after_split_text_is_not_a_repeat_of_the_answer():
    md = chat_mod.render_transcript(SPLIT_INTERRUPTED)
    assert md.count("First part.") == 1
    assert md.count("Second part.") == 1
    assert "Stopped: the turn timed out." in md


@needs_node
def test_web_notice_after_split_text_is_not_a_repeat_and_survives_the_cap():
    md = _web_markdown(SPLIT_INTERRUPTED)
    assert md.count("First part.") == 1
    assert "Stopped: the turn timed out." in md
    many = [{"type": "text", "text": f"p{i}"} for i in range(205)]
    capped = _web_markdown(
        [
            {
                "role": "assistant",
                "content": "Cut off.",
                "created_at": "t",
                "tool_calls": [{"interrupted": True}],
                "parts": many,
            }
        ]
    )
    assert "Cut off." in capped
    assert "… 6 more parts not shown" in capped


PAUSED = [
    {
        "role": "assistant",
        "content": "Paused; background tasks were stopped.",
        "created_at": "t",
        "tool_calls": [{"interrupted": True, "reason": "turn_paused"}],
        "parts": [{"type": "text", "text": "Halfway."}],
    }
]
PAUSED_WORDING = "This answer was paused to prevent runaway spend"


PAUSED_EMPTY = [{**PAUSED[0], "content": ""}]


def test_cli_export_keeps_a_paused_turns_message_and_falls_back_when_empty():
    assert "Paused; background tasks were stopped." in chat_mod.render_transcript(PAUSED)
    assert PAUSED_WORDING in chat_mod.render_transcript(PAUSED_EMPTY)


@needs_node
def test_web_export_keeps_a_paused_turns_message_and_falls_back_when_empty():
    assert "Paused; background tasks were stopped." in _web_markdown(PAUSED)
    assert PAUSED_WORDING in _web_markdown(PAUSED_EMPTY)


PAUSED_ANSWER_ROW = [
    {
        "role": "assistant",
        "content": "Halfway through the analysis.",
        "created_at": "t",
        "tool_calls": [{"interrupted": True, "reason": "turn_paused"}],
        "parts": [{"type": "text", "text": "Halfway through the analysis."}],
    }
]
PAUSED_ANSWER_ROW_NO_PARTS = [{**PAUSED_ANSWER_ROW[0], "parts": None}]
ENGINE_PAUSED = "Any background tasks it had started were stopped."


def test_cli_export_shows_one_paused_notice_for_the_durable_row():
    for messages in (PAUSED_ANSWER_ROW, PAUSED_ANSWER_ROW_NO_PARTS):
        md = chat_mod.render_transcript(messages)
        assert md.count(ENGINE_PAUSED) == 1
        assert md.count("Halfway through the analysis.") == 1


@needs_node
def test_web_export_shows_one_paused_notice_for_the_durable_row():
    for messages in (PAUSED_ANSWER_ROW, PAUSED_ANSWER_ROW_NO_PARTS):
        md = _web_markdown(messages)
        assert md.count(ENGINE_PAUSED) == 1
        assert md.count("Halfway through the analysis.") == 1
