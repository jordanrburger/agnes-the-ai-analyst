"""The decision rules behind the conversation-row status dot, run as shipped.

`app/web/static/js/chat_session_status.js` keeps its four pure helpers between
two comment markers, `// ── pure: begin ──` / `// ── pure: end ──`, precisely so
this file can slice that region out and execute it under node with NO stubs at
all — no DOM, no storage, no fetch. What gets tested is therefore the code that
ships, not a Python re-description of it (same harness pattern as
tests/test_chat_onboarding_gap_resolver_resubmit.py, which slices a runtime
region of chat_onboarding.js).

The four rules, and why each one is worth pinning:

* `deriveIndicator` — "running" and "attention" are states of the world;
  "done" and "error" are NEWS, so they are relative to what the reader has
  already seen. A "cancelled" turn is never news: the reader cancelled it.
* `shouldNotify` — every suppression here is the difference between a useful
  notification and a nuisance. The conversation you are reading in a focused
  tab must never raise one, and the snapshot taken on connect (`prev == null`)
  is not a change anybody missed.
* `notificationCopy` — the two lines a desktop notification gets, and the
  fallback that stops an untitled conversation rendering an empty body.
* `attentionCount` — the number the tab title carries.

Skips (does not fail) without node, as the existing JS harnesses do.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE = Path("app/web/static/js/chat_session_status.js")
PURE_BEGIN = "// ── pure: begin ──"
PURE_END = "// ── pure: end ──"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the status-rule harness needs a runtime")
    return node


def _pure_region() -> str:
    """The sliced pure region, verbatim.

    Deliberately unmodified: a helper that grew a `document.` reference would
    fail here with a ReferenceError rather than quietly drifting out of test
    coverage.
    """
    src = MODULE.read_text(encoding="utf-8")
    assert src.count(PURE_BEGIN) == 1, "the pure region needs exactly one begin marker"
    assert src.count(PURE_END) == 1, "the pure region needs exactly one end marker"
    start = src.index(PURE_BEGIN) + len(PURE_BEGIN)
    end = src.index(PURE_END)
    assert start < end, "the begin marker must precede the end marker"
    return src[start:end]


#: Two instants every table below shares: `AT` is what the reader has already
#: seen, `LATER` is the change that came after it. Declared in the harness
#: rather than interpolated from Python so each test body stays a plain,
#: readable JS literal.
_JS_CONSTS = """
const AT = "2026-09-16T12:00:00+00:00";
const LATER = "2026-09-16T12:05:00+00:00";
"""


def _run(body: str) -> dict:
    harness = '"use strict";\n' + _pure_region() + "\n" + _JS_CONSTS + "\n" + body
    out = subprocess.run([_node(), "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


# --- deriveIndicator --------------------------------------------------------


def test_derive_indicator_table():
    """One table, one run: every state the server can publish, mapped to the
    dot the row draws (or to nothing)."""
    out = _run(
        """
        const cases = {
          running:            deriveIndicator({ state: "running", outcome: null, at: AT }, null),
          awaiting_approval:  deriveIndicator({ state: "awaiting_approval", outcome: null, at: AT }, null),
          awaiting_answer:    deriveIndicator({ state: "awaiting_answer", outcome: null, at: AT }, null),
          completed_unseen:   deriveIndicator({ state: "idle", outcome: "completed", at: LATER }, AT),
          error_unseen:       deriveIndicator({ state: "idle", outcome: "error", at: LATER }, AT),
          budget_unseen:      deriveIndicator({ state: "idle", outcome: "budget", at: LATER }, AT),
          completed_seen:     deriveIndicator({ state: "idle", outcome: "completed", at: AT }, AT),
          error_seen:         deriveIndicator({ state: "idle", outcome: "error", at: AT }, LATER),
          cancelled:          deriveIndicator({ state: "idle", outcome: "cancelled", at: LATER }, AT),
          idle_no_outcome:    deriveIndicator({ state: "idle", outcome: null, at: LATER }, null),
          null_status:        deriveIndicator(null, null),
          undefined_state:    deriveIndicator({ outcome: "completed", at: LATER }, null),
        };
        process.stdout.write(JSON.stringify(cases));
        """
    )
    assert out == {
        "running": "running",
        "awaiting_approval": "attention",
        "awaiting_answer": "attention",
        "completed_unseen": "done",
        "error_unseen": "error",
        "budget_unseen": "error",
        "completed_seen": None,
        "error_seen": None,
        "cancelled": None,
        "idle_no_outcome": None,
        "null_status": None,
        "undefined_state": None,
    }


def test_a_running_conversation_shows_its_state_however_much_you_have_seen():
    """Only the terminal markers are news. "Running" and "needs your input" are
    the state of the world — marking a row seen must not blank them, or a
    conversation you glanced at would go on waiting for you invisibly."""
    out = _run(
        """
        process.stdout.write(JSON.stringify({
          running: deriveIndicator({ state: "running", at: AT }, LATER),
          attention: deriveIndicator({ state: "awaiting_approval", at: AT }, LATER),
        }));
        """
    )
    assert out == {"running": "running", "attention": "attention"}


# --- shouldNotify -----------------------------------------------------------


def test_should_notify_table():
    """The full suppression/fire table. Every `false` row here is a
    notification a user would have called noise."""
    out = _run(
        """
        const running = { state: "running", outcome: null, at: AT, chat_id: "c1" };
        const idleDone = { state: "idle", outcome: "completed", at: LATER, chat_id: "c1" };
        const idleErr = { state: "idle", outcome: "error", at: LATER, chat_id: "c1" };
        const idleCancel = { state: "idle", outcome: "cancelled", at: LATER, chat_id: "c1" };
        const approval = { state: "awaiting_approval", outcome: null, at: LATER, chat_id: "c1" };
        const answer = { state: "awaiting_answer", outcome: null, at: LATER, chat_id: "c1" };
        const base = { currentChatId: "c1", visible: true, focused: true, enabled: true };
        const cases = {
          disabled:            shouldNotify({ ...base, status: idleDone, prev: running, enabled: false }),
          prev_null:           shouldNotify({ ...base, status: approval, prev: null }),
          prev_undefined:      shouldNotify({ ...base, status: approval, prev: undefined }),
          current_and_looking: shouldNotify({ ...base, status: idleDone, prev: running }),
          current_but_hidden:  shouldNotify({ ...base, status: idleDone, prev: running, visible: false }),
          current_but_blurred: shouldNotify({ ...base, status: idleDone, prev: running, focused: false }),
          background_chat:     shouldNotify({ ...base, status: idleDone, prev: running, currentChatId: "c2" }),
          into_approval:       shouldNotify({ ...base, status: approval, prev: running, visible: false }),
          into_answer:         shouldNotify({ ...base, status: answer, prev: running, visible: false }),
          still_approval:      shouldNotify({ ...base, status: approval, prev: { state: "awaiting_approval", at: AT }, visible: false }),
          running_to_done:     shouldNotify({ ...base, status: idleDone, prev: running, currentChatId: "c2" }),
          running_to_error:    shouldNotify({ ...base, status: idleErr, prev: running, currentChatId: "c2" }),
          running_to_cancel:   shouldNotify({ ...base, status: idleCancel, prev: running, currentChatId: "c2" }),
          idle_to_idle:        shouldNotify({ ...base, status: idleDone, prev: { state: "idle", outcome: "completed", at: AT }, currentChatId: "c2" }),
          approval_to_running: shouldNotify({ ...base, status: running, prev: approval, currentChatId: "c2" }),
          no_status:           shouldNotify({ ...base, status: null, prev: running }),
        };
        process.stdout.write(JSON.stringify(cases));
        """
    )
    assert out == {
        "disabled": False,
        "prev_null": False,
        "prev_undefined": False,
        "current_and_looking": False,
        "current_but_hidden": True,
        "current_but_blurred": True,
        "background_chat": True,
        "into_approval": True,
        "into_answer": True,
        "still_approval": False,
        "running_to_done": True,
        "running_to_error": True,
        "running_to_cancel": False,
        "idle_to_idle": False,
        "approval_to_running": False,
        "no_status": False,
    }


def test_a_budget_stop_notifies_like_an_error():
    """`budget` ends a turn the user did not end and cannot see coming — it is
    the one outcome where the notification is the ONLY way to learn about it."""
    out = _run(
        """
        process.stdout.write(JSON.stringify({
          fired: shouldNotify({
            status: { state: "idle", outcome: "budget", at: LATER, chat_id: "c1" },
            prev: { state: "running", outcome: null, at: AT, chat_id: "c1" },
            currentChatId: "c2", visible: true, focused: true, enabled: true,
          }),
        }));
        """
    )
    assert out == {"fired": True}


# --- notificationCopy -------------------------------------------------------


def test_notification_copy_strings():
    out = _run(
        """
        process.stdout.write(JSON.stringify({
          approval: notificationCopy({ state: "awaiting_approval" }, "Q3 revenue"),
          answer: notificationCopy({ state: "awaiting_answer" }, "Q3 revenue"),
          completed: notificationCopy({ state: "idle", outcome: "completed" }, "Q3 revenue"),
          error: notificationCopy({ state: "idle", outcome: "error" }, "Q3 revenue"),
          budget: notificationCopy({ state: "idle", outcome: "budget" }, "Q3 revenue"),
          untitled: notificationCopy({ state: "idle", outcome: "completed" }, ""),
          blank: notificationCopy({ state: "idle", outcome: "completed" }, "   "),
          missing: notificationCopy({ state: "awaiting_answer" }, null),
        }));
        """
    )
    assert out == {
        "approval": {"title": "Agnes needs your input", "body": "Q3 revenue: approve a tool call"},
        "answer": {"title": "Agnes needs your input", "body": "Q3 revenue: answer a question"},
        "completed": {"title": "Answer ready", "body": "Q3 revenue"},
        "error": {"title": "Turn failed", "body": "Q3 revenue"},
        "budget": {"title": "Turn failed", "body": "Q3 revenue"},
        "untitled": {"title": "Answer ready", "body": "Untitled chat"},
        "blank": {"title": "Answer ready", "body": "Untitled chat"},
        "missing": {"title": "Agnes needs your input", "body": "Untitled chat: answer a question"},
    }


def test_notification_copy_uses_the_brand_the_caller_passes():
    """TEAG-215 follow-up: a white-labeled instance's own product name, not
    the literal "Agnes" — this module is a classic, non-module script (see
    the file header), so it cannot `import` chat_errors.js's `BRAND` and
    instead takes it as the third argument from `notify()`, which reads
    `window.AGNES_BRAND_SHORT`. Pinned here on the third argument directly,
    since the pure region this harness runs has no `window` to read it
    from."""
    out = _run(
        """
        process.stdout.write(JSON.stringify({
          branded: notificationCopy({ state: "awaiting_approval" }, "Q3 revenue", "Acme"),
          blank_brand: notificationCopy({ state: "awaiting_answer" }, "Q3 revenue", "   "),
          no_brand: notificationCopy({ state: "awaiting_answer" }, "Q3 revenue"),
        }));
        """
    )
    assert out == {
        "branded": {"title": "Acme needs your input", "body": "Q3 revenue: approve a tool call"},
        "blank_brand": {"title": "Agnes needs your input", "body": "Q3 revenue: answer a question"},
        "no_brand": {"title": "Agnes needs your input", "body": "Q3 revenue: answer a question"},
    }


# --- attentionCount ---------------------------------------------------------


def test_attention_count_counts_only_what_waits_on_you():
    """The tab-title number. Running conversations are not waiting on anybody,
    and a finished one is news rather than a demand — neither is counted."""
    out = _run(
        """
        const asObject = {
          a: { state: "awaiting_approval", at: AT },
          b: { state: "awaiting_answer", at: AT },
          c: { state: "running", at: AT },
          d: { state: "idle", outcome: "completed", at: AT },
          e: { state: "idle", outcome: "error", at: AT },
        };
        const asMap = new Map(Object.entries(asObject));
        process.stdout.write(JSON.stringify({
          object: attentionCount(asObject),
          map: attentionCount(asMap),
          empty: attentionCount(new Map()),
          nothing: attentionCount(null),
        }));
        """
    )
    assert out == {"object": 2, "map": 2, "empty": 0, "nothing": 0}


# --- the region itself ------------------------------------------------------


def test_the_pure_region_touches_no_browser_globals():
    """The harness above runs this region bare. A `document`/`window`/
    `localStorage`/`fetch` reference in here would not merely break the test —
    it would mean the rules can no longer be exercised without a DOM."""
    region = _pure_region()
    # Strip comments first: the region's own prose names these globals to say
    # they are forbidden, which is not a use of them.
    code = "\n".join(line.split("//", 1)[0] for line in region.splitlines())
    code = code.replace("/**", "//").replace("*/", "")
    for forbidden in ("document.", "window.", "localStorage", "fetch(", "WebSocket"):
        assert forbidden not in code, f"the pure region must not reference {forbidden}"
