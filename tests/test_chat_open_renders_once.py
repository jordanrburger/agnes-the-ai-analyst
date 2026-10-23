"""Opening a conversation paints its transcript ONCE, and the history list
shows only conversations that have something in them.

`openSession` renders history from REST, then arms `_historyRecheckPending`
so the first `ready` frame can reconcile a turn that finished in the
fetch-to-attach gap. That reconciliation used to be a bare
`loadAndRenderHistory`, which wipes `#chat-messages` synchronously and
rebuilds every bubble — so every click on a conversation, and every "+ New
chat", painted the panel twice a few hundred milliseconds apart. That is the
flicker reported against the chat UI. `reconcileHistory` asks first: it
fetches again, compares a fingerprint with what `loadAndRenderHistory` last
drew, and redraws only on a difference.

The second half of the same report — history rows that appear, vanish and
reappear — is the empty session. A row exists the moment "+ New chat" is
clicked, and both renderers drew it as "Untitled chat": it vanished when the
next click archived it, outlived a reload as a ghost, and disappeared minutes
later when the server's empty-session sweep caught up. Both renderers now wait
for the first message (`_showsInRail`), and the row is drawn in when the title
frame or the turn's `done` says there is one.

Static-source + node-executed guards against app/web/static/js/chat.js and
rail_history.js, the same contract style as tests/test_chat_reconnect_lifecycle.py
— there is no headless browser in CI.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
RAIL_JS = Path("app/web/static/js/rail_history.js")


def _chat() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _rail() -> str:
    return RAIL_JS.read_text(encoding="utf-8")


def _slice(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


def _ready_case() -> str:
    return _slice(_chat(), '    case "ready":', '    case "token":')


def _load_and_render_body() -> str:
    return _slice(
        _chat(), "async function loadAndRenderHistory(chatId, { prefetched = null, switching = false } = {}) {", "\n}\n"
    )


def _reconcile_block() -> str:
    """`_renderedHistory`, `_historyFingerprint` and `reconcileHistory` — the
    three declarations that sit directly above `loadAndRenderHistory`."""
    return _slice(_chat(), "let _renderedHistory = ", "/** Fetch persisted history for ``chatId``")


# --- One paint per open --------------------------------------------------------










def _run_reconcile(
    *,
    rendered: dict,
    fetched,
    fetch_throws: bool = False,
    bump_generation_during_fetch: bool = False,
) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = f"""
    "use strict";
    let _openGeneration = 7;
    let _submitCounter = 0;
    let _turnInFlight = false;
    let _localSubmitPending = false;
    const reconcileStillValid = (s) => s.genAtStart === s.genNow && s.markAtStart === s.markNow && !s.turnInFlight && !s.submitPending;
    const reloads = [];
    const handed = [];
    const expired = [];
    function loadAndRenderHistory(chatId, opts) {{
      reloads.push(chatId);
      handed.push(opts && opts.prefetched ? opts.prefetched : null);
      return Promise.resolve({{ ok: true, redrawn: true }});
    }}
    function handleExpiredSession(err) {{ expired.push(String(err && err.message)); return false; }}
    async function api(path) {{
      if ({json.dumps(bump_generation_during_fetch)}) _openGeneration += 1;
      if ({json.dumps(fetch_throws)}) throw new Error("503 Service Unavailable");
      return {json.dumps(fetched)};
    }}
    {_reconcile_block()}
    _renderedHistory = {json.dumps(rendered)};
    (async () => {{
      const res = await reconcileHistory("c1");
      process.stdout.write(JSON.stringify({{ res, reloads, handed, expired }}));
    }})();
    """
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_TRANSCRIPT = [
    {"id": "m1", "role": "user", "content": "hello", "tool_calls": None},
    {"id": "m2", "role": "assistant", "content": "Hi there.", "tool_calls": [{"name": "x"}]},
]


def _fingerprint_of(history) -> str:
    """Mirror of `_historyFingerprint` — computed through node so the test
    never re-derives the format by hand."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    block = _slice(_chat(), "function _historyFingerprint(history)", "/** The reconciliation `openSession` arms")
    out = subprocess.run(
        [node, "-e", block + f"\nprocess.stdout.write(_historyFingerprint({json.dumps(history)}));"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


















# --- Only conversations with a message get a row ---------------------------------




def test_rail_history_applies_the_same_rule():
    js = _rail()
    body = _slice(js, "function render(sessions) {", "\n  }\n")
    assert "const shown = sessions.filter((s) => s.message_count !== 0 && s.agent_is_default !== false);" in body
    assert "shown.filter((s) => s.pinned)" in body
    assert "shown.filter((s) => !s.pinned)" in body
    assert "emptyEl.hidden = shown.length > 0;" in body
    assert "sessions.filter((s) => s.pinned)" not in body




# --- "+ New chat" lands on the landing, without a detour ------------------------




def _new_chat_body() -> str:
    return _slice(_chat(), "async function newChat(agentSlug, artifactId", "\n}\n")






# --- `?agent=` and `?artifact=` deep links spawn ONE session, not two -----------


def _deep_link_init_body() -> str:
    return _slice(
        _chat(),
        "const _agentSlug = _takeAgentSlugFromUrl();",
        "// Chat-driven onboarding",
    )






