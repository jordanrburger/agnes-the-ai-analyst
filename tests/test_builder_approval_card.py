"""The agent builder's approval card asks the same question, with the same
outcome-named buttons, as the chat's decision panel."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PREVIEW = ROOT / "app/web/static/js/components/approval_preview.js"
SHELL = ROOT / "app/web/static/js/components/builder_shell.js"

SCRIPT = r"""
const fs = require('fs');
const window = { document: null };
globalThis.window = window;
globalThis.document = { addEventListener() {} };
if (process.argv[1]) new Function('window', fs.readFileSync(process.argv[1], 'utf8'))(window);
new Function('window', fs.readFileSync(process.argv[2], 'utf8'))(window);
const shell = window.BuilderShell;
const cards = JSON.parse(process.argv[3]).map((frame) => {
  const html = shell.approval(frame);
  const question = /class="ag-appr-question">([^<]*)</.exec(html)[1];
  const buttons = [...html.matchAll(/data-ag-approve="(\w+)">([^<]*)</g)].map((m) => [m[1], m[2]]);
  return { question, buttons, danger: html.includes('cc-btn--danger') };
});
console.log(JSON.stringify(cards));
"""


def _cards(frames, *, shared=True):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run(
        [node, "-e", SCRIPT, str(PREVIEW) if shared else "", str(SHELL), json.dumps(frames)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_builder_cards_ask_a_question_with_named_buttons_and_no_session_grant():
    cards = _cards(
        [
            {"request_id": "r1", "tool": "Bash", "command": "ls"},
            {"request_id": "r2", "tool": "ExitPlanMode", "plan": "Step one"},
            {"request_id": "r3", "tool": "mcp__agnes__some_tool", "command": "{}"},
        ]
    )
    assert cards[0]["question"] == "Run this command?"
    assert cards[0]["buttons"][0] == ["allow", "Run"]
    assert cards[1]["question"] == "Start working from this plan?"
    assert [b[1] for b in cards[1]["buttons"]] == ["Approve plan", "Keep planning"]
    assert cards[2]["question"] == "Allow the assistant to use \u201csome_tool\u201d?"
    assert [b[0] for c in cards for b in c["buttons"]] == ["allow", "deny"] * 3


def test_destructive_buttons_are_shared_with_chat():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run(
        [
            node,
            "-e",
            "const a=require(process.argv[1]); console.log(JSON.stringify(a.buttons('artifact_purge')))",
            str(PREVIEW),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    assert json.loads(out.stdout) == {"allow": "Delete forever", "deny": "Keep it", "danger": True}
    chat = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
    assert "Delete forever" not in chat


def test_a_destructive_builder_card_uses_the_danger_button():
    cards = _cards([{"request_id": "d1", "tool": "mcp__agnes__artifact_purge", "command": "{}"}])
    assert cards[0]["danger"] is True
    assert [b[1] for b in cards[0]["buttons"]] == ["Delete forever", "Keep it"]


def test_builder_pages_without_the_shared_module_keep_a_plain_card():
    cards = _cards(
        [
            {"request_id": "p1", "tool": "Bash", "command": "ls"},
            {"request_id": "p2", "tool": "mcp__x__y", "command": "{}"},
        ],
        shared=False,
    )
    assert cards[0]["question"] == "Run this command?"
    assert [b[1] for b in cards[0]["buttons"]] == ["Allow", "Deny"]
    assert cards[1]["question"] == "Allow the assistant to use \u201cy\u201d?"
