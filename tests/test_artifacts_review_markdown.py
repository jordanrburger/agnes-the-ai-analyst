from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_artifacts_review_restart_retry import _HARNESS, REVIEW_JS
from tests.test_markdown_safe_shared import _node

_STUB = r"""
const renders = [];
window.AgnesMarkdown = {
  render(text, decorate, options) {
    const links = [new El('a'), new El('a')];
    decorate({ querySelectorAll: (sel) => (sel === 'a[href]' ? links : []) });
    renders.push({ text, options, links: links.map((a) => a.attrs) });
    return '<p>rendered:' + text + '</p>';
  },
};
"""

_THREADS = [
    {
        "id": "t1",
        "kind": "document",
        "body": "## Main\n\n- **one**",
        "status": "open",
        "version_number": 3,
        "replies": [{"id": "r1", "body": "Agreed on *step 1*."}],
    }
]


def _run(prelude: str, body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + prelude
        + f"stored = {json.dumps(_THREADS)};\n"
        + REVIEW_JS.read_text()
        + "\n(async () => {\n"
        + body
        + "\n})();\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


_COLLECT = """
await settle();
const card = nodes['rv-thread-t1'];
const bodies = [];
(function walk(n) { n.children.forEach((c) => {
  if (c.className && c.className.split(' ').includes('rv-text')) bodies.push({ tag: c.tagName, cls: c.className, html: c.innerHTML === undefined ? null : c.innerHTML, text: c.textContent });
  walk(c);
}); })(card);
console.log(JSON.stringify({ bodies, renders: typeof renders === 'undefined' ? null : renders }));
"""


def test_thread_and_reply_bodies_render_through_the_shared_sanitizer():
    result = _run(_STUB, _COLLECT)
    assert [b["html"] for b in result["bodies"]] == [
        "<p>rendered:## Main\n\n- **one**</p>",
        "<p>rendered:Agreed on *step 1*.</p>",
    ]
    assert all(b["tag"] == "DIV" and b["cls"] == "rv-text rv-md" for b in result["bodies"])
    assert [r["options"] for r in result["renders"]] == [{"breaks": True}, {"breaks": True}]
    for render in result["renders"]:
        for attrs in render["links"]:
            assert attrs == {"target": "_blank", "rel": "noopener noreferrer"}


def test_bodies_fall_back_to_plain_text_without_the_sanitizer():
    result = _run("", _COLLECT)
    assert [(b["tag"], b["cls"], b["html"], b["text"]) for b in result["bodies"]] == [
        ("P", "rv-text", None, "## Main\n\n- **one**"),
        ("P", "rv-text", None, "Agreed on *step 1*."),
    ]


def test_a_comment_body_renders_formatted_and_stripped():
    out = _node(
        "console.log(JSON.stringify({ html: AgnesMarkdown.render("
        + json.dumps("## Main\n\n**bold** line\nnext\n\n- item\n\n> quote\n\n`code` <img src=x onerror=alert(1)>")
        + ", null, { breaks: true }) }));"
    )
    html = out["html"]
    assert "<h2>Main</h2>" in html
    assert "<strong>bold</strong> line<br>next" in html
    assert "<li>item</li>" in html
    assert "<blockquote>" in html
    assert "<code>code</code>" in html
    assert "onerror" not in html
