from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE_URL = (ROOT / "app" / "web" / "static" / "js" / "chat_ask_context.js").as_uri()
CHAT_JS = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text(encoding="utf-8")
ASK_CONTEXT_TS = (ROOT / "web" / "src" / "patterns" / "askContext.ts").read_text(encoding="utf-8")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _run(body: str):
    script = f'import {{ splitAskContext, askContextHref }} from "{MODULE_URL}";\n' + body
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_context_line_becomes_a_chip_and_the_question_stays():
    out = _run(
        """
console.log(JSON.stringify([
  splitAskContext("About the artifact “Q3 revenue review” (artifact id: TRq3)\\n\\nWhy did APAC drop?"),
  splitAskContext("About the table “x” (artifact id: t1)\\n\\nWhy?"),
  splitAskContext("About the artifact “Q3” (artifact id: a)\\n\\n"),
  splitAskContext("Why did APAC drop?"),
  askContextHref({kind: "metric", id: "revenue/arr"}),
  askContextHref({kind: "document", id: "cf_1"}),
]))
"""
    )
    assert out[0] == {
        "context": {"kind": "artifact", "label": "Q3 revenue review", "id": "TRq3"},
        "question": "Why did APAC drop?",
    }
    assert out[1] is None and out[2] is None and out[3] is None
    assert out[4] == "/metric-catalog/revenue/arr"
    assert out[5] == ""


def test_the_line_the_palette_sends_is_the_line_chat_reads():
    assert "`About the ${ASK_CONTEXT_NOUN[context.kind]} “${context.label}” (${context.kind} id: ${context.id})`" in (
        ASK_CONTEXT_TS
    )
    assert "const asked = splitAskContext(attachedRest);" in CHAT_JS
    assert "if (askContext) body.appendChild(_askContextChip(askContext));" in CHAT_JS
