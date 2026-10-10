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


def test_deleting_the_open_chat_closes_the_deck_pane() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    body = js[js.index("async function archiveSession(") : js.index("function markActiveSidebar(")]
    assert 'new CustomEvent("agnes:deck-preview-close")' in body


def test_opening_a_deck_keeps_the_shared_grid_track() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    assert "_teardownPreviewPane({ keepGrid: true })" in js


def test_every_app_preview_activation_closes_the_deck_pane() -> None:
    """A reused app pane must still close the deck, so the latest directive wins
    the slot — the close is dispatched before the existing-pane return."""
    js = CHAT_JS.read_text(encoding="utf-8")
    body = js[js.index("function _ensurePreviewPane(") : js.index("function _teardownPreviewPane(")]
    assert body.index('"agnes:deck-preview-close"') < body.index("if (previewPaneEl) return previewPaneEl;")


def test_app_preview_teardown_keeps_the_track_while_the_deck_holds_it() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    teardown = js[js.index("function _teardownPreviewPane(") :]
    teardown = teardown[: teardown.index("\n}\n")]
    assert "_deckPaneOpen()" in teardown
    close = js[js.index("function closeDataAppPreview(") :]
    close = close[: close.index("\n}\n")]
    # A late close directive after a deck took the slot is a no-op.
    assert "if (!previewPaneEl) return;" in close
    render = js[js.index("async function renderDataAppPreview(") :]
    render = render[: render.index("\n}\n")]
    # A render that awaited the cookie gives up if the pane was replaced meanwhile.
    assert "if (previewPaneEl !== pane) return;" in render


def test_a_reopened_chat_puts_file_chips_back_on_the_answers() -> None:
    """The transcript is redrawn without chips, so openSession announces the
    redraw and the files module re-attaches each deliverable to the FIRST
    answer that names it."""
    js = CHAT_JS.read_text(encoding="utf-8")
    # Announced by the redraw itself, so an open, a reconcile and a
    # `full_refresh` (all three redraw through it) each bring the chips back.
    render = js[js.index("async function loadAndRenderHistory(") :]
    render = render[: render.index("\n}\n")]
    assert 'new CustomEvent("agnes:history-rendered"' in render
    assert js.count('new CustomEvent("agnes:history-rendered"') == 1
    assert 'document.addEventListener("agnes:history-rendered"' in js
    # The open-time listing is reused only while in flight, never as a stale
    # snapshot after a reconnect.
    assert "if (_openListing === entry) _openListing = null;" in js

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    start = js.index("  function restoreFileChips(")
    fn = js[start : js.index("\n  }\n", start) + 4]
    start = js.index("  function mentionPattern(")
    fn += js[start : js.index("\n  }\n", start) + 4]
    script = (
        "const none = () => null;\n"
        "const bubbles = [{textContent: 'Here is the plan, like old-q3.pptx last year.', querySelector: none},"
        " {textContent: 'Saved as outputs/q3.pptx and outputs/notes.md, built by outputs/build.py.', querySelector: none},"
        " {textContent: 'I updated q3.pptx again.', querySelector: none},"
        " {textContent: 'Already chipped: q3.pptx.', querySelector: () => ({})}];\n"
        "const HELPER_SCRIPT_RE = /\\.(py|sh|bash|js|mjs|ts|rb|pl|ps1|bat)$/i;\n"
        "const document = { querySelectorAll: () => bubbles };\n"
        "function isDeliverable(f) { return f.path.startsWith('outputs/'); }\n"
        "const attached = [];\n"
        "function attachFileChips(b, chatId, files) {"
        " attached.push([bubbles.indexOf(b), files.map((f) => f.path)]); }\n" + fn + "\nrestoreFileChips('c1', ["
        "{path: 'outputs/q3.pptx', name: 'q3.pptx'},"
        "{path: 'outputs/notes.md', name: 'notes.md'},"
        "{path: 'outputs/never-named.csv', name: 'never-named.csv'},"
        "{path: 'outputs/build.py', name: 'build.py'},"
        "{path: 'scratch/tmp.pptx', name: 'tmp.pptx'}]);\n"
        "console.log(JSON.stringify(attached));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    # Both files on the answer that delivered them, q3 again on the answer that
    # saved it again (live delivery chips both); `old-q3.pptx` is not q3, the
    # file nobody named gets nothing, and a non-deliverable is never chipped.
    assert json.loads(out.stdout) == [
        [1, ["outputs/q3.pptx", "outputs/notes.md"]],
        [2, ["outputs/q3.pptx"]],
    ]


def test_history_replay_attaches_file_chips_via_the_shared_helper() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    assert 'if (typeof window !== "undefined") window.__agnesAttachFileChipsToBubble = attachFileChips;' in js

    start = js.index('if (m.role === "assistant" && Array.isArray(m.files)')
    block = js[start : js.index("\n\n", start)]
    assert "window.__agnesAttachFileChipsToBubble(tailBubble, currentChatId, m.files)" in block

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "const calls = [];\n"
        "const window = { __agnesAttachFileChipsToBubble: (b, c, f) => calls.push([b, c, f]) };\n"
        "const tailBubble = 'BUBBLE';\n"
        "const currentChatId = 'c1';\n"
        "function run(m) {\n" + block + "\n}\n"
        "run({ role: 'assistant', files: [{path: 'outputs/report.docx', name: 'report.docx', size_bytes: 1}] });\n"
        "run({ role: 'assistant', files: [] });\n"
        "run({ role: 'user', files: [{path: 'outputs/x', name: 'x', size_bytes: 1}] });\n"
        "console.log(JSON.stringify(calls));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        ["BUBBLE", "c1", [{"path": "outputs/report.docx", "name": "report.docx", "size_bytes": 1}]],
    ]


def _node_or_skip() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_helper_scripts_get_no_chip_beside_a_deliverable() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("  const HELPER_SCRIPT_RE")
    end = js.index("  function attachFileChips(")
    helper = js[start:end]
    script = (
        helper + "\n"
        "const f = (n) => ({path: 'outputs/' + n, name: n});\n"
        "const names = (l) => withoutHelperScripts(l).map(x => x.name);\n"
        "console.log(JSON.stringify([\n"
        "  names([f('report.docx'), f('build.py'), f('fix.SH'), f('chart.png')]),\n"
        "  names([f('scrape.py'), f('run.sh')]),\n"
        "]));"
    )
    out = subprocess.run([_node_or_skip(), "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [["report.docx", "chart.png"], ["scrape.py", "run.sh"]]


def test_history_fingerprint_changes_when_a_message_gains_files() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("function _historyFingerprint(")
    end = js.index("/** 32-bit FNV-1a")
    fnv = js[js.index("function _fnv1a(") : js.index("/** The reconciliation")]
    script = (
        js[start:end] + fnv + "\n"
        "const base = {id: 1, role: 'assistant', content: 'done'};\n"
        "const withFile = {...base, files: [{path: 'outputs/a.docx', size_bytes: 3}]};\n"
        "console.log(_historyFingerprint([base]) !== _historyFingerprint([withFile]));"
    )
    out = subprocess.run([_node_or_skip(), "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "true"


def test_deck_chips_open_the_preview_from_their_name_and_mark_the_open_deck() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    chip = js[js.index("  function buildFileChip(") :]
    chip = chip[: chip.index("\n  }\n")]
    assert 'document.createElement(isDeck(f) ? "button" : "span")' in chip
    assert 'label.addEventListener("click", () => openPreview(chatId, f))' in chip
    assert 'document.addEventListener("agnes:deck-preview-shown"' in js
    assert 'chip.classList.toggle("is-previewing", on)' in js
    assert 'open.setAttribute("aria-current", "true")' in js
    # An open pane's switcher hears about decks a turn wrote.
    assert 'new CustomEvent("agnes:deck-list"' in js
