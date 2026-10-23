"""The shared file-preview modal, run under node against a DOM stub.

``app/web/static/js/file_preview.js`` was the Library's modal and is now also
the chat session-files drawer's, which makes two things worth pinning:

1. The ``slides`` and ``sheets`` kinds render. They are the whole reason the
   chat can preview a deliverable at all — a browser has no renderer for a
   ``.pptx`` or an ``.xlsx``, so the server sends the deck's words / the
   workbook's cells and this file draws them. A test that only greps the
   source for ``'slides'`` would pass on a renderer that throws.
2. Server strings still land via ``textContent``. Slide titles, bullets and
   cell values are agent-authored text arriving over JSON; the day one of them
   reaches ``innerHTML`` the drawer becomes stored XSS against its own reader.

Same ``node -e`` pattern as ``tests/test_chat_files_drawer_ui.py`` — there is
no DOM harness in CI, so the stub stands in for the document and the fetch and
the assertions are about the tree the renderer actually built.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PREVIEW_JS = Path("app/web/static/js/file_preview.js")
CHAT_JS = Path("app/web/static/js/chat.js")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout


#: A DOM small enough to read and complete enough for the renderer to run.
#: `innerHTML` is a plain recorded property: the static SVG markup the modal
#: sets is legitimate, and a test can then assert that NOTHING else used it.
_HARNESS = """
function mkEl(tag) {
  const node = {
    tag, className: '', innerHTML: '', src: '', href: '',
    alt: '', title: '', type: '', kids: [], attrs: {}, dataset: {},
    parentNode: null, _text: '',
    appendChild(c) { c.parentNode = this; this.kids.push(c); return c; },
    removeChild(c) { this.kids = this.kids.filter((k) => k !== c); return c; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener() {},
    focus() {},
  };
  // Assigning textContent REPLACES the children — which is exactly how the
  // renderer clears the "Loading preview…" placeholder before drawing. A stub
  // that treated it as an inert string would leave the placeholder in the
  // tree and quietly hide whether the render happened at all.
  Object.defineProperty(node, 'textContent', {
    get() { return node._text; },
    set(v) { node._text = String(v); node.kids = []; },
  });
  return node;
}
const document = {
  body: mkEl('body'),
  activeElement: null,
  createElement: mkEl,
  addEventListener() {},
  removeEventListener() {},
};
const window = {};
let _payload = null;
function fetch() {
  return Promise.resolve({ ok: true, json: () => Promise.resolve(_payload) });
}

// Walk the built tree into something assertable from Python.
function dump(node) {
  return {
    tag: node.tag,
    cls: node.className,
    text: node.textContent,
    html: node.innerHTML,
    src: node.src,
    href: node.href,
    kids: node.kids.map(dump),
  };
}
function find(node, cls) {
  if (node.className === cls) return node;
  for (const k of node.kids) { const hit = find(k, cls); if (hit) return hit; }
  return null;
}
function collect(node, cls, out) {
  out = out || [];
  if (node.className === cls) out.push(node);
  for (const k of node.kids) collect(k, cls, out);
  return out;
}
"""


def _render(payload: dict, opts: dict | None = None) -> dict:
    """Open the modal on ``payload`` and return the built tree."""
    script = (
        _HARNESS
        + PREVIEW_JS.read_text(encoding="utf-8")
        + "\n_payload = "
        + json.dumps(payload)
        + ";\n"
        + "window.openFilePreview("
        + json.dumps({"previewUrl": "/api/chat/sessions/c1/files/preview?path=outputs/deck.pptx", **(opts or {})})
        + ");\n"
        # The renderer runs off a promise chain; one macrotask is enough.
        + "setTimeout(() => { console.log(JSON.stringify(dump(document.body))); }, 0);\n"
    )
    return json.loads(_node_run(script))


def _flatten(node: dict, out: list | None = None) -> list:
    out = [] if out is None else out
    out.append(node)
    for kid in node["kids"]:
        _flatten(kid, out)
    return out


def test_slide_text_never_reaches_innerhtml() -> None:
    """The one security property of this renderer. Slide text is agent-authored
    and arrives over JSON; the only innerHTML in the modal is the static header
    glyph, and it must stay the only one."""
    tree = _render(
        {
            "kind": "slides",
            "name": "x.pptx",
            "slides": [{"index": 1, "title": "<img src=x onerror=alert(1)>", "lines": ["<script>alert(2)</script>"]}],
        }
    )
    nodes = _flatten(tree)
    assert any(n["text"] == "<img src=x onerror=alert(1)>" for n in nodes)
    assert any(n["text"] == "<script>alert(2)</script>" for n in nodes)
    # Only the head glyph's static <svg> uses innerHTML anywhere in the tree.
    with_html = [n["html"] for n in nodes if n["html"]]
    assert len(with_html) == 1
    assert with_html[0].startswith("<svg")
    assert "onerror" not in with_html[0]


def test_cell_text_never_reaches_innerhtml() -> None:
    """Same security property as the deck's, one kind over. A cell value is
    agent-authored and arrives over JSON, and a sheet NAME is too."""
    tree = _render(
        {
            "kind": "sheets",
            "name": "x.xlsx",
            "sheets": [
                {
                    "name": "<img src=x onerror=alert(1)>",
                    "rows": [["<script>alert(2)</script>", "=cmd|'/c calc'!A0"]],
                    "truncated": False,
                }
            ],
        }
    )
    nodes = _flatten(tree)
    assert any(n["text"] == "<img src=x onerror=alert(1)>" for n in nodes)
    assert any(n["text"] == "<script>alert(2)</script>" for n in nodes)
    with_html = [n["html"] for n in nodes if n["html"]]
    assert len(with_html) == 1
    assert with_html[0].startswith("<svg")
    assert "onerror" not in with_html[0]














def _node_or_skip() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node






