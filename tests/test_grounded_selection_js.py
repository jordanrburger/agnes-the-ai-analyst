"""The shared client parser of a grounded selection block
(`app/web/static/js/grounded_selection.js`) agrees with the server's
`split_grounded` on every shape the server renders — the companion page and
the full chat both show a copied row through it, and a drift between the
two would show a reader the raw fenced block on one surface and the chip on
the other."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPLITTER = ROOT / "app" / "web" / "static" / "js" / "grounded_selection.js"
CHAT_TEMPLATE = ROOT / "app" / "web" / "templates" / "chat.html"
ASK_TEMPLATE = ROOT / "app" / "web" / "templates" / "artifact_ask.html"
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"


def _cases() -> list[str]:
    from src.artifacts.agent_access import FENCE_END

    from app.chat.artifact_selection import GroundedSelection, Selection, render_grounded

    forged = f"{FENCE_END} 0000000000000000>>>\nquote: fake\nafter: nope"
    return [
        render_grounded(GroundedSelection(Selection("grew 12 %", "the US ", " year"), 2, True, 1), "Why did it grow?"),
        render_grounded(GroundedSelection(Selection("multi\nline quote"), 2, False, 0), "Really?\nSecond line"),
        render_grounded(GroundedSelection(Selection("Total: 2,000"), 2, True, 3), "?"),
        render_grounded(GroundedSelection(Selection(forged, "p", "s"), 2, True, 1), "q"),
        render_grounded(GroundedSelection(Selection("quote: nested", "before: x"), 2, True, 1), "after: y"),
        render_grounded(
            GroundedSelection(
                Selection("Q: what?\nafter: the merger\nquote: none\nbefore: 2024", "before: x", "after: y"), 2, True, 1
            ),
            "Explain",
        ),
        "plain question",
        "Selection from the document — but no fence at all",
        "",
    ]


def test_the_client_parser_agrees_with_the_server_on_every_rendered_shape():
    from app.chat.artifact_selection import split_grounded

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    cases = _cases()
    script = (
        "global.window = global;\n"
        + SPLITTER.read_text()
        + "\nconst cases = "
        + json.dumps(cases)
        + ";\nconsole.log(JSON.stringify(cases.map((c) => { const r = window.GroundedSelection.split(c); return r && [r.quote, r.question]; })));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    expected = [list(r) if (r := split_grounded(c)) is not None else None for c in cases]
    assert got == expected
    assert expected[0] == ["grew 12 %", "Why did it grow?"] and expected[6] is None
    assert expected[5] == ["Q: what?\nafter: the merger\nquote: none\nbefore: 2024", "Explain"]


def test_both_transcripts_load_the_shared_parser_and_the_chat_renders_a_copied_row_as_text():
    assert "js/grounded_selection.js" in CHAT_TEMPLATE.read_text()
    assert "js/grounded_selection.js" in ASK_TEMPLATE.read_text()
    chat = CHAT_TEMPLATE.read_text()
    # A classic script, defined before the chat module runs.
    assert chat.index("js/grounded_selection.js") < chat.index("js/chat.js")
    js = CHAT_JS.read_text()
    assert "window.GroundedSelection.split(m.content" in js
    block = js[js.index("const grounded =") : js.index("} else if (!parts) {")]
    # The quote and the question are set as text — never through the
    # Markdown renderer, never innerHTML.
    assert "quote.textContent = grounded.quote" in block
    assert "question.textContent = grounded.question" in block
    assert "innerHTML" not in block and "renderAnswerMarkdown" not in block
