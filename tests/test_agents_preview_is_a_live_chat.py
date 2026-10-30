"""The agent builder's Preview is a real session, and says so honestly.

This file replaces ``test_agents_preview_is_not_a_chat.py``, whose whole
premise — "the builder page cannot run a turn" — this surface removed. That
file existed because the old Preview rendered a pill styled exactly like the
app's composer with no input behind it: people clicked it, typed, and watched
the text vanish. Its fix was to stop the mock *claiming* to be interactive.

The mock is gone. Preview now opens a chat session bound to the agent's own
slug and streams the answer back, so the honest thing is the opposite of what
that file asserted: it must be a REAL composer, and it must not promise a
turn it cannot run.

What is pinned here, on the shared Jinja builder shell (``builder_shell.js``;
the agent builder's own Preview is the React head's and its vitest suites):

- the composer is a real control, wired to a send path;
- model output reaches the DOM only through the app's one markdown
  sanitizer (``AgnesMarkdown.render``), and the owner's own words only
  through ``esc`` (see the security playbook on ``innerHTML``).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def shell_js() -> str:
    """The builder shell's markup, extracted so a second builder page renders
    the same thing. Assertions about what the SHELL emits read this."""
    return (
        Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"
    ).read_text(encoding="utf-8")


class TestPreviewRunsARealTurn:
    def test_the_preview_composer_is_a_real_control(self, shell_js):
        """The inverse of the old assertion, and the reason this file exists."""
        assert 'data-ag-comp="' in shell_js
        assert "<textarea" in shell_js
        assert 'data-ag-send="' in shell_js


class TestPreviewDoesNotPromiseWhatItCannotDo:

    def test_model_output_is_escaped_into_the_dom(self, shell_js):
        """Assistant text reaches the DOM only through `AgnesMarkdown.render`
        — the app's one markdown sanitizer, shared with /chat — and the
        owner's own text only through `esc()`. Never raw.

        Follows the renderer into builder_shell.js. This is the assertion that
        must NOT be allowed to quietly stop testing anything: it is the reason
        a model reply cannot put script in the page."""
        block = re.search(r"function message\(m\) \{(.*?)\n  \}", shell_js, re.DOTALL)
        assert block, "BuilderShell.message not found"
        body = block.group(1)
        assert body.count("m.text") == body.count("esc(m.text)") + body.count("window.AgnesMarkdown.render(m.text)"), (
            "an m.text reaches the DOM through neither the escaper nor the sanitizer"
        )
        user = body[: body.index("var md")]
        assert "esc(m.text)" in user and "AgnesMarkdown" not in user, "the owner's rows are escaped text, always"
        assert "(md ? window.AgnesMarkdown.render(m.text) : esc(m.text))" in body
        # ...and executed: a user row flagged markdown is still escaped; an
        # assistant row reaches the DOM through the sanitizer and nothing else.
        out = _shell_node(
            r"""
console.log(JSON.stringify({
  user: BuilderShell.message({ role: 'user', text: '<img src=x onerror=alert(1)>', markdown: true }),
  md: BuilderShell.message({ role: 'assistant', text: '<b>x</b>', markdown: true }),
  plain: BuilderShell.message({ role: 'assistant', text: '<b>x</b>' }),
  calls: RENDERED,
}));
"""
        )
        assert "&lt;img" in out["user"] and "<img" not in out["user"]
        assert out["calls"] == ["<b>x</b>"], "only the markdown assistant row goes through the sanitizer"
        assert "SANITIZED(<b>x</b>)" in out["md"] and "msg-body" in out["md"]
        assert "&lt;b&gt;x&lt;/b&gt;" in out["plain"] and "msg-body" not in out["plain"]

    def test_the_shell_escaper_covers_every_dangerous_character(self, shell_js):
        for ch in ("&", "<", ">", '"', "'"):
            assert f"'{ch}':" in shell_js or f'"{ch}":' in shell_js, f"{ch!r} missing from the escape table"


SHELL = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"

_SHELL_HARNESS = r"""
global.window = global;
global.document = { addEventListener() {} };
const RENDERED = [];
global.AgnesMarkdown = { render: (t) => { RENDERED.push(t); return 'SANITIZED(' + t + ')'; } };
const blankPv = () => ({ session: null, msgs: [], phase: null, busy: false, err: null, stream: '', draft: '' });
"""


def _shell_node(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _SHELL_HARNESS + SHELL.read_text(encoding="utf-8") + "\n" + body
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])
