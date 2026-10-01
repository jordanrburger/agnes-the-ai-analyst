"""The in-chat gap-resolver's "Add & answer my question" resubmit.

`chat_onboarding.js::maybeShowGapResolver` intercepts a first question against
an empty Stack, shows a card recommending what to add, and — once the reader
confirms — resubmits the original question so the model actually answers it
(Devin Review on #2446 — "Onboarding resubmit drops attachments").

`submitUserMessage` composes the SETTLED message (attachment references
merged in, uploads already awaited) into a local `text` variable, but used to
hand the gap resolver only `rawText` — the untouched prompt the user typed,
which is what `hooks.resubmit(text)` on the card's CTA then re-sent. Two
things broke as a result:

1. **An attachment appended to an ordinary question lost its reference on
   resubmit** — the CTA re-sent the words alone, with no line telling the
   model a file was attached at all.
2. **An attachment-only prompt (no words, just a paste) resubmitted an empty
   string**, which `submitUserMessage`'s `if (!text && !pendingAttachments
   .length) return;` guard silently drops — nothing ever reached the model,
   even though the UI showed the attachment as if it had gone through.

The fix threads the composed message through as a second, separate argument
(`composedText`) alongside the raw one (still needed for the resolver's own
"add sales" / "add X" matching) and resubmits THAT, without re-consuming or
re-uploading the composer's (already-taken) files.

Behavioural tests run the real `maybeShowGapResolver` under node against
stubs — no headless browser in CI, same pattern as
tests/test_chat_add_command_guard.py's `maybeHandleAddCommand` harness.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
CHAT_JS = Path("app/web/static/js/chat.js")


def _onboarding_src() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


def _chat_src() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the resubmit regression needs a runtime")
    return node


def _gap_resolver_runtime_source() -> str:
    """The real `reasonFor` + `maybeShowGapResolver` — unmodified, so a drift
    in the resubmit argument would actually be exercised rather than merely
    grepped for."""
    src = _onboarding_src()
    start = src.index("function reasonFor(item) {")
    end = src.index('\n// ── "add <thing>" parity', start)
    return src[start:end]


#: Just enough DOM for the card: an element whose `innerHTML` setter parses
#: out the checkbox rows the real template renders (`data-gap-id`/
#: `data-gap-type`, always `checked` — the template never renders one
#: unchecked) and a CTA button that records its click handler.
_HARNESS_PREAMBLE = """
"use strict";
function _mkCardEl() {
  let _html = "";
  const el = {
    className: "",
    get innerHTML() { return _html; },
    set innerHTML(html) {
      _html = html;
      el._checkboxes = [];
      const re = /data-gap-id="([^"]*)" data-gap-type="([^"]*)"/g;
      let m;
      while ((m = re.exec(html))) {
        const id = m[1], type = m[2];
        el._checkboxes.push({ getAttribute: (k) => (k === "data-gap-id" ? id : k === "data-gap-type" ? type : null) });
      }
      el._cta = { disabled: false, textContent: "", _handlers: {}, addEventListener(name, fn) { el._cta._handlers[name] = fn; } };
    },
  };
  el.querySelector = (sel) => (sel === ".cloud-chat-gapcard-cta" ? el._cta : null);
  el.querySelectorAll = (sel) => (sel === "input[data-gap-id]:checked" ? el._checkboxes : []);
  return el;
}
const document = { createElement: () => _mkCardEl() };
function escapeHtml(s) { return String(s); }
function escapeAttr(s) { return String(s); }
function inStackCount(items) { return items.filter((i) => i.in_stack).length; }

let journey = { stack_setup_done: false };
async function patchJourney(fields) { journey = { ...journey, ...fields }; }
let subscribeCalls = [];
async function subscribe(type, id) { subscribeCalls.push([type, id]); }
const CANDIDATE = { id: "pkg-1", name: "Sales data", resource_type: "data_package", in_stack: false, description: "" };
async function browseStack() { return [CANDIDATE]; }

const rendered = [];
const appended = [];
const resubmitCalls = [];
const resubmitArgs = [];
const hooks = {
  renderAssistant(md) { rendered.push(md); },
  appendNode(el) { appended.push(el); },
  scrollToBottom() {},
  resubmit(text, bubble, artifacts) { resubmitCalls.push(text); resubmitArgs.push([text, bubble ?? null, artifacts ?? null]); },
};
"""


def _run(body: str) -> dict:
    node = _node()
    harness = _HARNESS_PREAMBLE + _gap_resolver_runtime_source() + "\n" + body
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def test_resubmit_sends_the_composed_message_not_the_raw_prompt():
    """An attachment appended to an ordinary question: the CTA must resend
    the composed message (with the attachment reference), not the bare
    words the raw prompt matching used."""
    out = _run("""
      (async () => {
        const took = await maybeShowGapResolver(
          "what is this?",
          "what is this?\\n\\n[Attached image: uploads/a.png — open it with the Read tool before answering.]",
        );
        await CANDIDATE && 0; // no-op to keep CANDIDATE referenced
        const cta = appended[0]._cta;
        await cta._handlers.click();
        process.stdout.write(JSON.stringify({ took, resubmitCalls, subscribeCalls }));
      })().catch((err) => { console.error("harness error:", err); process.exitCode = 1; });
    """)
    assert out["took"] is True
    assert out["subscribeCalls"] == [["data_package", "pkg-1"]]
    assert out["resubmitCalls"] == [
        "what is this?\n\n[Attached image: uploads/a.png — open it with the Read tool before answering.]"
    ]


def test_an_attachment_only_prompt_still_resubmits_something():
    """The regression: a bare paste has `rawText === ""`. Resubmitting that
    hits `submitUserMessage`'s empty-message guard and nothing is ever sent —
    the composed text (the attachment reference alone) must go instead."""
    out = _run("""
      (async () => {
        const took = await maybeShowGapResolver(
          "",
          "[Attached image: uploads/a.png — open it with the Read tool before answering.]",
        );
        const cta = appended[0]._cta;
        await cta._handlers.click();
        process.stdout.write(JSON.stringify({ took, resubmitCalls }));
      })().catch((err) => { console.error("harness error:", err); process.exitCode = 1; });
    """)
    assert out["took"] is True
    assert out["resubmitCalls"] == ["[Attached image: uploads/a.png — open it with the Read tool before answering.]"], (
        "an attachment-only prompt must not resubmit an empty string"
    )


def test_a_caller_with_no_attachments_still_works_by_default():
    """A caller that never learned about `composedText` (or has nothing to
    add to the raw prompt) gets the old behavior back for free — the
    parameter defaults to `text`."""
    out = _run("""
      (async () => {
        const took = await maybeShowGapResolver("add sales later, tell me revenue");
        const cta = appended[0]._cta;
        await cta._handlers.click();
        process.stdout.write(JSON.stringify({ took, resubmitCalls }));
      })().catch((err) => { console.error("harness error:", err); process.exitCode = 1; });
    """)
    assert out["took"] is True
    assert out["resubmitCalls"] == ["add sales later, tell me revenue"]


def test_onboarding_on_user_message_forwards_the_composed_text():
    """`onUserMessage` is the only path into `maybeShowGapResolver` — it must
    thread the caller's `composedText` option through rather than swallowing
    it, or the fix above is unreachable from `submitUserMessage`."""
    src = _onboarding_src()
    fn = src[src.index("export async function onUserMessage(") :]
    fn = fn[: fn.index("\n}")]
    assert "{ synced, composedText }" in fn or "composedText" in fn.split("{", 1)[1].split(")", 1)[0]
    assert "maybeShowGapResolver(text, composedText, bubble, artifacts, selection)" in fn


def test_submit_user_message_passes_the_settled_text_not_raw_text():
    """`chat.js` must hand onboarding the SETTLED `text` (attachments already
    merged in by `ChatAttachments.composeText`) as `composedText`, while
    still matching commands on `rawText`."""
    chat = _chat_src()
    call = chat.index(
        "onboardingOnUserMessage(rawText, { composedText: text, bubble: echoedBubble, artifacts: pendingArtifacts, selection: pendingSelection })"
    )
    assert call != -1
    # The composed text must already exist by the time onboarding is called —
    # i.e. this call sits after `ChatAttachments.composeText` reassigns `text`.
    compose_at = chat.index("text = ChatAttachments.composeText(text, ready);")
    assert compose_at < call, "onboarding must see the settled text, not a stale draft"


def test_each_card_resubmits_with_its_own_bubble():
    """Devin Review on #2701, rounds 12-13: the resubmit used to send with no
    echo element, so a `delivery_failed` on it drew the text a second time;
    a single shared slot then mixed two open cards' bubbles up. The bubble
    chat.js drew rides with ITS card and comes back with the resubmit."""
    out = _run("""
      (async () => {
        const salesBubble = { id: "sales-bubble" };
        const churnBubble = { id: "churn-bubble" };
        await maybeShowGapResolver("show sales", "show sales", salesBubble);
        await maybeShowGapResolver("show churn", "show churn", churnBubble);
        await appended[1]._cta._handlers.click();  // the newer card first
        await appended[0]._cta._handlers.click();
        process.stdout.write(JSON.stringify({ resubmitArgs }));
      })().catch((err) => { console.error("harness error:", err); process.exitCode = 1; });
    """)
    assert out["resubmitArgs"] == [
        ["show churn", {"id": "churn-bubble"}, None],
        ["show sales", {"id": "sales-bubble"}, None],
    ]
    chat = _chat_src()
    assert (
        "resubmit: (text, el, artifacts, selection) => submitUserMessage(text, { echo: false, el: el || null, submitId: _submitIdCarrying(artifacts, selection) }),"
        in chat
    )


def test_the_resubmit_carries_the_artifacts_the_message_was_sent_with():
    """Review P2 on #2983 PR D: the gap resolver's resubmit re-sent the text
    alone, so a question sent with an attached artifact (the "+ → Artifact"
    chips) came back without it. The card keeps what it was given and hands
    it to the resubmit."""
    out = _run("""
      (async () => {
        const arts = [{ ref: 'art1', id: 'art1', title: 'Q3', version: 2 }];
        await maybeShowGapResolver("show sales", "show sales", { id: "b" }, arts);
        await appended[0]._cta._handlers.click();
        process.stdout.write(JSON.stringify({ resubmitArgs }));
      })().catch((err) => { console.error("harness error:", err); process.exitCode = 1; });
    """)
    assert out["resubmitArgs"] == [
        ["show sales", {"id": "b"}, [{"ref": "art1", "id": "art1", "title": "Q3", "version": 2}]]
    ]
    src = _onboarding_src()
    fn = src[src.index("export async function onUserMessage(") :]
    fn = fn[: fn.index("\n}")]
    assert "maybeShowGapResolver(text, composedText, bubble, artifacts, selection)" in fn
    chat = _chat_src()
    assert (
        "onboardingOnUserMessage(rawText, { composedText: text, bubble: echoedBubble, artifacts: pendingArtifacts, selection: pendingSelection })"
        in chat
    )
