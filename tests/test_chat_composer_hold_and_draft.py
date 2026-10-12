"""The composer never looks like it threw a message away (TEAG-205).

Two gaps behind one report ("the chat tells you to send your message again
after discarding it"):

  - Sending into a conversation whose socket had dropped cleared the composer
    up front, then waited up to six seconds in `ensureWsReady` for the
    reconnect. When that failed the catch refilled the box — but for those six
    seconds the text was simply gone, and the "send it again" line followed a
    second later. Now the text stays on screen, locked, until the socket is
    really there; only then is the box emptied.
  - A reload lost whatever was typed: the only sessionStorage draft was the
    401 sign-in stash. Now the composer is mirrored into a per-tab key on every
    change and restored at boot.

A conversation's first message (new chat, empty session, agent swap) still
clears at once — that wait is the runner booting, and the empty box is the
feedback that the send registered.

Static-source + node-executed guards against app/web/static/js/chat.js, the
same contract style as tests/test_chat_reconnect_lifecycle.py — there is no
headless browser in CI.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")


def _read() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _draft_block() -> str:
    js = _read()
    return js[js.index("const COMPOSER_DRAFT_PREFIX = `agnes-chat-composer:${currentUserEmail}:`;") : js.index("// Gap C (TEAG-126, minimal)")]


def _hold_block() -> str:
    js = _read()
    start = js.index("let _composerHeld = false;")
    end = js.index("\n}\n", js.index("function _releaseComposer(")) + 3
    return js[start:end]


def _submit_head() -> str:
    js = _read()
    start = js.index("async function submitUserMessage")
    catch = js.index("} catch (err) {", js.index("await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);", start))
    return js[start : js.index("ChatAttachments.restore(pendingAttachments);", catch)]


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        "const currentUserEmail = 'a@example.com';\n"
        "let _initialSessionId = null;\n"
        "const store = new Map();\n"
        "let storageBroken = false;\n"
        "const sessionStorage = {\n"
        "  getItem: (k) => { if (storageBroken) throw new Error('denied'); return store.has(k) ? store.get(k) : null; },\n"
        "  setItem: (k, v) => { if (storageBroken) throw new Error('denied'); store.set(k, String(v)); },\n"
        "  removeItem: (k) => { if (storageBroken) throw new Error('denied'); store.delete(k); },\n"
        "};\n"
        "const attrs = new Map();\n"
        "const ta = { value: '', readOnly: false,\n"
        "  setAttribute: (k, v) => attrs.set(k, v), removeAttribute: (k) => attrs.delete(k) };\n"
        "const $ = () => ta;\n"
        # The real autosizeComposer's only effect that matters here: it mirrors the draft.
        "function autosizeComposer() { _saveComposerDraft(ta.value); }\n" + _draft_block() + _hold_block()
    )
    out = subprocess.run([node, "-e", harness + script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# --------------------------------------------------------------------------
# The draft
# --------------------------------------------------------------------------


def test_the_draft_is_written_and_an_empty_composer_removes_it():
    res = _node(
        "_saveComposerDraft('half a question');\n"
        "const saved = _readComposerDraft();\n"
        "_saveComposerDraft('   ');\n"
        "console.log(JSON.stringify({ saved, after: _readComposerDraft(), has: store.has(_composerDraftKey(null)) }));\n"
    )
    assert res == {"saved": "half a question", "after": "", "has": False}


def test_each_conversation_keeps_its_own_draft():
    res = _node(
        "_switchComposerDraft('a', { fresh: false, fromStarted: true });\n"
        "ta.value = 'for a'; autosizeComposer();\n"
        "_switchComposerDraft('b', { fresh: false, fromStarted: true });\n"
        "const inB = ta.value;\n"
        "ta.value = 'for b'; autosizeComposer();\n"
        "_switchComposerDraft('a', { fresh: false, fromStarted: true });\n"
        "const backInA = ta.value;\n"
        "_switchComposerDraft('b', { fresh: false, fromStarted: true });\n"
        "console.log(JSON.stringify({ inB, backInA, backInB: ta.value }));\n"
    )
    assert res == {"inB": "", "backInA": "for a", "backInB": "for b"}


def test_a_draft_typed_before_the_conversation_existed_moves_into_it():
    res = _node(
        "ta.value = 'first question'; autosizeComposer();\n"
        "_switchComposerDraft('fresh', { fresh: true, fromStarted: false });\n"
        "console.log(JSON.stringify({\n"
        "  composer: ta.value, fresh: _readComposerDraft('fresh'), landing: _readComposerDraft(null) }));\n"
    )
    assert res == {"composer": "first question", "fresh": "first question", "landing": ""}


def test_an_unsent_new_chat_comes_back_with_the_next_new_chat():
    res = _node(
        "_composerDraftOwner = 'empty';\n"
        "ta.value = 'half a new question'; autosizeComposer();\n"
        "_switchComposerDraft('started', { fresh: false, fromStarted: false });\n"
        "const inStarted = ta.value;\n"
        "_switchComposerDraft('next-new', { fresh: true, fromStarted: true });\n"
        "console.log(JSON.stringify({ inStarted, inNextNew: ta.value, orphan: _readComposerDraft('empty') }));\n"
    )
    assert res == {"inStarted": "", "inNextNew": "half a new question", "orphan": ""}


def test_storage_that_throws_never_breaks_the_composer():
    res = _node(
        "storageBroken = true;\n"
        "_saveComposerDraft('x');\n"
        "console.log(JSON.stringify({ read: _readComposerDraft() }));\n"
    )
    assert res == {"read": ""}


def test_every_composer_write_mirrors_the_draft():
    """autosizeComposer is what every write path (typing, chip, history,
    refill) already calls — it is the one place the mirror has to live."""
    js = _read()
    body = js[js.index("function autosizeComposer() {") :]
    body = body[: body.index("\n}\n")]
    assert "_saveComposerDraft(ta.value);" in body


def test_boot_time_restores_defer_the_autosize_past_module_evaluation():
    """autosizeComposer reaches `let`s declared much further down the module
    (the scroll bookkeeping). Called synchronously from a boot-time block it
    throws from the temporal dead zone and nothing after it runs — the whole
    chat is dead. Both restores set the value now and autosize once the module
    has finished evaluating."""
    js = _read()
    boot = js[js.index("let _recoveredDraftAttachments = [];") : js.index("/** The in-flight deep-link restore")]
    assert "autosizeComposer();" not in boot
    assert boot.count("queueMicrotask(autosizeComposer);") == 2


def test_boot_restores_the_draft_after_the_sign_in_stash_and_only_into_an_empty_composer():
    js = _read()
    restore = js.index("const _savedDraft = _readComposerDraft();")
    assert js.index("_recoveredDraftAttachments = _draft.attachments;") < restore
    block = js[restore : js.index("\n}\n", restore)]
    assert "} else if (_draftTa && _savedDraft && !_linkedQuestion) {" in block


def test_a_draft_typed_behind_a_refused_send_survives_the_sign_in_recovery():
    """The 401 stash refills the box with the refused send; a question typed
    while it waited is in the tab draft only. Skipping it there let the
    deferred autosize overwrite it with the stash (Devin on #3032)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read()
    start = js.index("{\n  const _draftTa = $(\"chat-input\");\n  const _savedDraft = _readComposerDraft();")
    block = js[start : js.index("\n}\n", start) + 3]
    script = (
        "const out = [];\n"
        "for (const [box, draft] of [['What happened Monday?', 'And on Tuesday?'],\n"
        "                            ['What happened Monday?', 'What happened Monday?'],\n"
        "                            ['', 'half typed']]) {\n"
        "  const ta = { value: box };\n"
        "  const $ = () => ta;\n"
        "  let stored = draft;\n"
        "  const _readComposerDraft = () => stored;\n"
        # The real autosizeComposer's effect that matters: it mirrors the box into the draft.
        "  const autosizeComposer = () => { stored = ta.value; };\n"
        "  const tasks = [];\n"
        "  const queueMicrotask = (fn) => tasks.push(fn);\n"
        # The sign-in recovery that refilled the box queued its own deferred autosize.
        "  if (box) queueMicrotask(autosizeComposer);\n"
        "  const window = { location: { search: '' } };\n"
        + block
        + "  tasks.forEach((fn) => fn());\n"
        "  out.push({ shown: ta.value, stored });\n}\n"
        "console.log(JSON.stringify(out));\n"
    )
    res = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    both = "What happened Monday?\n\nAnd on Tuesday?"
    assert json.loads(res.stdout) == [
        {"shown": both, "stored": both},
        {"shown": "What happened Monday?", "stored": "What happened Monday?"},
        {"shown": "half typed", "stored": "half typed"},
    ]


def test_the_draft_key_is_not_the_sign_in_stash():
    """Sharing the 401 key would restore the lost text twice: the stash
    merges what was already lost with what was typed."""
    assert "`agnes-chat-composer:${currentUserEmail}:`" in _draft_block()
    assert "agnes-chat-draft" not in _draft_block()


# --------------------------------------------------------------------------
# The hold
# --------------------------------------------------------------------------


def test_a_held_composer_is_locked_and_emptied_once_the_text_is_sent():
    res = _node(
        "ta.value = 'the question';\n"
        "_holdComposer(ta);\n"
        "const during = { held: _composerHeld, ro: ta.readOnly, busy: attrs.get('aria-busy'), value: ta.value };\n"
        "_releaseComposer(ta, 'the question');\n"
        "console.log(JSON.stringify({ during, held: _composerHeld, ro: ta.readOnly,\n"
        "  busy: attrs.has('aria-busy'), value: ta.value, draft: _readComposerDraft() }));\n"
    )
    assert res == {
        "during": {"held": True, "ro": True, "busy": "true", "value": "the question"},
        "held": False,
        "ro": False,
        "busy": False,
        "value": "",
        "draft": "",
    }


def test_a_failed_send_unlocks_the_composer_and_keeps_the_text():
    res = _node(
        "ta.value = 'the question';\n"
        "_saveComposerDraft(ta.value);\n"
        "_holdComposer(ta);\n"
        "_releaseComposer(ta, null);\n"
        "console.log(JSON.stringify({ held: _composerHeld, ro: ta.readOnly, value: ta.value, draft: _readComposerDraft() }));\n"
    )
    assert res == {"held": False, "ro": False, "value": "the question", "draft": "the question"}


def test_text_the_page_put_there_meanwhile_is_not_emptied():
    res = _node(
        "ta.value = 'the question';\n"
        "_holdComposer(ta);\n"
        "ta.value = 'something else';\n"
        "_releaseComposer(ta, 'the question');\n"
        "console.log(JSON.stringify({ value: ta.value }));\n"
    )
    assert res == {"value": "something else"}


def test_releasing_a_composer_that_is_not_held_does_nothing():
    res = _node(
        "ta.value = 'typed while another send was pending';\n"
        "_releaseComposer(ta, 'typed while another send was pending');\n"
        "console.log(JSON.stringify({ value: ta.value }));\n"
    )
    assert res == {"value": "typed while another send was pending"}


def test_submit_holds_only_a_conversation_with_turns_whose_socket_is_not_open():
    head = _submit_head()
    assert "const hadTurns = _sessionHasTurns;" in head
    # Captured before the flag is flipped, like `swapAgent` — asking after it
    # always answers yes.
    assert head.index("const hadTurns = _sessionHasTurns;") < head.index("_markConversationStarted();")
    assert (
        "const holdComposer = !!(ta && !keepComposer && currentChatId && hadTurns && !(ws && ws.readyState === 1));"
        in head
    )
    assert "_holdComposer(ta);" in head


def test_submit_releases_the_hold_on_both_outcomes():
    head = _submit_head()
    ready = head.index("await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);")
    assert head.index("if (holdComposer) _releaseComposer(ta, text);") > ready
    catch = head.index("} catch (err) {", ready)
    assert head.index("if (holdComposer) _releaseComposer(ta, null);") > catch
    # Released before the 401 handler can navigate away or anything else runs.
    assert head.index("if (holdComposer) _releaseComposer(ta, null);") < head.index("handleExpiredSession(err)")


def test_a_cleared_first_message_keeps_its_draft_until_the_socket_settles():
    head = _submit_head()
    clear = head.index('    ta.value = "";\n    autosizeComposer();\n    // The box is empty but')
    assert head.index("_saveComposerDraft(text);", clear) > clear
    # Once the socket is up the draft still holds the typed text — unless the
    # reader has typed something new meanwhile — because the runner may be
    # booting and the message has not left the tab yet.
    assert "if (ta && !keepComposer && !ta.value.trim()) _saveComposerDraft(draftText);" in head


def _submit_body() -> str:
    js = _read()
    start = js.index("async function submitUserMessage")
    return js[start : js.index("\n}\n", js.index("ws.send(JSON.stringify({ type: \"user_msg\"", start))]


def test_the_draft_is_dropped_only_once_the_message_is_taken_over():
    """Dropping it at the socket settling lost a message sitting behind a
    booting runner on reload. It goes when the message leaves, or when a
    not-sent row, the onboarding card or another conversation's queue takes it
    over — and only while it is still that message's."""
    body = _submit_body()
    assert "if (!keepComposer && _readComposerDraft() === draftText) _saveComposerDraft(\"\");" in body
    send = body.index('ws.send(JSON.stringify({ type: "user_msg"')
    assert body.index("_dropDraft();", send) > send
    never_left = body.index("const _neverLeft = () => {")
    assert body.index("_dropDraft();", never_left) - never_left < 60
    switched = body.index("if (currentChatId !== submitChatId) {")
    assert body.index("_dropDraft();", switched) - switched < 60
    onboarding = body.index("const onboardingTook = await onboardingOnUserMessage(")
    assert body.index("_dropDraft();", onboarding) - onboarding < 200


def test_a_conversation_switch_during_the_hold_sends_nothing_and_unlocks():
    head = _submit_head()
    assert "const heldChatId = currentChatId;" in head
    ready = head.index("await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);")
    bail = head.index("if (holdComposer && submitChatId !== heldChatId) {")
    assert ready < head.index("submitChatId = currentChatId;") < bail
    assert bail < head.index("if (holdComposer) _releaseComposer(ta, text);")
    branch = head[bail : head.index("return;", bail)]
    assert "_releaseComposer(ta, null);" in branch
    js = _read()
    assert 'if (_switchingSession) _releaseComposer($("chat-input"), null);' in js


def test_nothing_else_writes_into_a_held_composer():
    js = _read()
    set_text = js[js.index("function _setComposerText(ta, value) {") :]
    assert set_text.index("if (_composerHeld) return;") < set_text.index("ta.value = value;")
    fill = js[js.index("export function fillComposer(") :]
    # `fillComposer` assigns through `_setComposerText` (the one programmatic
    # setter, guarded above); its own held check still comes first.
    assert fill.index("_composerHeld) return;") < fill.index("_setComposerText(el, text);")
    assert '(e.key === "ArrowUp" || e.key === "ArrowDown") && !_composerHeld' in js
    head = _submit_head()
    assert head.index("if (_composerHeld && !keepComposer) return;") < head.index("const submitId =")


def test_an_ask_link_wins_over_the_tab_draft():
    js = _read()
    restore = js.index("const _savedDraft = _readComposerDraft();")
    block = js[restore : js.index("\n}\n", restore)]
    assert 'new URLSearchParams(window.location.search).get("q")' in block
    assert "&& !_linkedQuestion" in block


def test_enter_on_a_held_composer_does_not_send_twice():
    js = _read()
    start = js.index('$("chat-form").onsubmit = async (e) => {')
    body = js[start : js.index("\n};\n", start)]
    assert body.index("if (_composerHeld) return;") < body.index('$("chat-input").value')
