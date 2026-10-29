"""Session files: per-conversation state and what a turn hands the reader.

Three guards, all for review findings on the drawer PR:

1. The freshness baseline is established when a conversation **opens**, not
   lazily on its first turn-end. Seeding it from a listing fetched after the
   turn ran put that turn's own deliverable into the baseline, so the first
   turn of any conversation — the commonest way to get a deliverable — went
   unannounced. What a fresh file now triggers is a CHIP on the answer that
   produced it (the drawer no longer opens itself); the freshness rule these
   scenarios exercise is unchanged, so they still guard the same seam.
2. Switching conversations resets the badge and reloads an open drawer.
   Nothing told the drawer the conversation had changed, so it kept showing
   the previous chat's count and rows (whose links carry a chat id).
3. The workspace prompt actually names ``outputs/``. The listing excludes the
   workspace-template trees (``.claude``, ``scaffolds``, …) at the top level
   and only ``outputs/`` is treated as a deliverable, and both of those rest
   on the agent being told where deliverables go.

The first two run the **shipped** drawer source under node against stubbed
collaborators (same ``_node_run`` pattern as tests/test_chat_tool_rendering_ui.py)
— there is no DOM harness in CI, so the stubs stand in for the document,
the fetch and the drawer chrome, and the assertions are about the handlers'
observable calls rather than rendered pixels.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
TEMPLATE = Path("config/claude_md_template.txt")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _drawer_slice() -> str:
    """The shipped auto-open block: the two event handlers plus their state,
    with the shipped ``loadSessionFiles`` (the manual open/refresh path, and
    the third writer of the same baseline) appended.

    Sliced from the source so the tests run the real handlers rather than a
    copy that can drift. Declaration order does not matter — the harness only
    calls into them after the whole script body has run.
    """
    js = _read(CHAT_JS)
    start = js.index('const OUTPUTS_PREFIX = "outputs/";')
    block = js[start : js.index("})();", start)]
    loader_start = js.index("async function loadSessionFiles")
    loader = js[loader_start : js.index("// ── drawer open/close", loader_start)]
    return block + "\n" + loader


#: Stubs for everything the sliced block reaches out to. ``fetchSessionFiles``
#: captures its listing at call time and only then honours a delay, so a test
#: can put two fetches in flight and land them out of order.
_HARNESS_PREAMBLE = r"""
let currentChatId = null;
const _whenPainted = () => Promise.resolve();
let _drawerIsOpen = false;
let _nextFiles = () => [];
let _delayNext = 0;
const badge = [];
const rendered = [];
const listStatus = [];
let opened = 0;
const _handlers = {};
// Enough DOM for `renderFileChips` to actually run: a deliverable is now
// delivered as a chip ON the answer, so stubbing that call out would leave
// these tests asserting nothing about the thing the user receives. `chipped`
// records the paths that reached the transcript.
const chipped = [];
let _chipRow = null;
function _mkEl() {
  const el = {
    className: "", textContent: "", title: "", href: "", type: "", disabled: false,
    dataset: {}, kids: [],
    // A deck chip's name is a button that marks itself (chat.js buildFileChip).
    classList: { add() {}, remove() {}, toggle() {} },
    setAttribute() {}, addEventListener() {}, replaceWith() {},
    appendChild(c) { el.kids.push(c); if (el === _chipRow && c.dataset.path) chipped.push(c.dataset.path); return c; },
    querySelector() { return null; },
  };
  return el;
}
const _bubble = {
  querySelector(sel) { return sel.indexOf("cloud-chat-file-chips") !== -1 ? _chipRow : null; },
  appendChild(c) { _chipRow = c; return c; },
  insertBefore(c) { _chipRow = c; return c; },
};
const _article = { querySelector: () => _bubble };
const document = {
  addEventListener(name, fn) { (_handlers[name] = _handlers[name] || []).push(fn); },
  // The turn-end handler tells an open deck pane about the chat's decks.
  dispatchEvent() { return true; },
  querySelectorAll(sel) { return sel.indexOf("msg-assistant") !== -1 ? [_article] : []; },
  createElement() { return _mkEl(); },
};
const CSS = { escape: (s) => s };
function fmtSize(n) { return String(n) + " B"; }
function showToast() {}
// Real predicate, duplicated here because it lives outside the sliced block
// (deck preview island, ADR-FE-7): buildFileChip calls it unconditionally.
function isDeck(f) { return /\.pptx$/i.test(f.name || f.path || ""); }
// Stubbed: the island's open call is exercised by tests/test_chat_file_preview_ui.py.
const deckOpens = [];
function openDeckPreview(chatId, f, auto) { deckOpens.push([chatId, f.path, !!auto]); return false; }
const filesListEl = { replaceChildren() { listStatus.push("cleared"); } };
const filesErrorEl = {};
const errors = [];
function setFilesStatus(s) { listStatus.push(s); }
function clearDialogError() {}
function showDialogError(el, msg) { errors.push(msg); }
function updateFilesBadge(n) { badge.push(n); }
function drawerOpen() { return _drawerIsOpen; }
function renderFileList(chatId, files) { rendered.push([chatId, files.map((f) => f.path)]); }
function openFilesDrawer() { opened += 1; _drawerIsOpen = true; }
let _failNext = false;
async function fetchSessionFiles(chatId, { quiet = false } = {}) {
  const paths = _nextFiles(chatId);
  const d = _delayNext; _delayNext = 0;
  const fail = _failNext; _failNext = false;
  if (d) await new Promise((r) => setTimeout(r, d));
  if (fail) {
    // Mirrors the shipped failure path: error surfaced unless quiet, empty
    // result, ok:false.
    if (!quiet) showDialogError(filesErrorEl, "Could not load session files");
    return { files: [], truncated: false, supported: true, ok: false };
  }
  return {
    // A listing entry is a path, or an object when a test needs `modified_at`.
    files: paths.map((p) => {
      const f = typeof p === "string" ? { path: p } : p;
      return { name: f.path.split("/").pop(), size_bytes: 1, ...f };
    }),
    truncated: false,
    supported: true,
    ok: true,
  };
}
"""

_HARNESS_FIRE = """
async function fire(name, detail) {
  for (const h of (_handlers[name] || [])) await h({ detail });
}
"""


def _run_scenario(body: str) -> dict:
    script = _HARNESS_PREAMBLE + _drawer_slice() + _HARNESS_FIRE + "\n(async () => {\n" + body + "\n})();\n"
    return json.loads(_node_run(script))




























def test_sandbox_prompt_tells_the_agent_where_deliverables_go():
    """The premise under two separate behaviours: the listing drops the
    workspace-template trees (``.claude`` included) at the top level, and the
    drawer only auto-opens for ``outputs/``. Both are only correct if the
    agent has been told to write deliverables there — and nothing said so.
    """
    from tests.test_chat_answer_provenance_and_charts import (  # local import: heavy fixture
        _rendered_server_default_claude_md,
    )

    rendered = re.sub(r"\s+", " ", _rendered_server_default_claude_md(is_sandbox=True))
    assert "outputs/" in rendered, "the sandbox prompt must name the directory the user can reach"
    assert "Files you produce" in rendered
    # And it must say what does NOT reach the user, since that is the half the
    # listing exclusion depends on.
    assert ".claude/" in rendered

    laptop = _rendered_server_default_claude_md(is_sandbox=False)
    assert "Files you produce" not in laptop, (
        "a laptop workspace IS the user's computer — the outputs/ hand-off is sandbox-only"
    )


def test_sandbox_prompt_no_longer_claims_files_cannot_reach_the_user():
    """The Charts section asserted 'you do not have any way to hand the user a
    file'. True when it was written; false since the Files panel shipped, and
    directly contradicted by the section above — the model would have had to
    pick one."""
    template = _read(TEMPLATE)
    assert "any way to hand the user a file" not in template


def _css_block(css: str, selector: str) -> str:
    """The declaration body of one rule, by exact selector."""
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert m, f"expected a rule for {selector}"
    return m.group(1)












