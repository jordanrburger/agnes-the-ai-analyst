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


def _js_slice(js: str, start: str, end: str) -> str:
    return js[js.index(start) : js.index(end)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_web_copy_transcript_exports_tool_results_masked_and_in_order():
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
function stripNextActionsFence(s) {{ return s; }}
function formatToolCall(tc) {{ return tc && tc.tool ? {{ label: tc.tool, tool: tc.tool, argsJson: "{{}}" }} : null; }}
global.fetch = async () => ({{ ok: true, json: async () => {json.dumps(MESSAGES)} }});
{source}
fetchTranscriptMarkdown("c1", "T").then((md) => process.stdout.write(JSON.stringify({{ md }})));
"""
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    md = json.loads(out.stdout)["md"]
    positions = _order(md, "Let me check.", "(wallet_purchase)", '"rows": 3', "It returned 3 rows.", "(Bash)")
    assert positions == sorted(positions)
    assert "pay-secret" not in md
    assert "sid=1" not in md
    assert "Error:" in md
    assert "````\nNo such file ```x```\n````" in md
