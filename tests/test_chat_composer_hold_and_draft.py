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
CHAT_CSS = Path("app/web/static/css/chat.css")


def _read() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _draft_block() -> str:
    js = _read()
    return js[js.index("const COMPOSER_DRAFT_KEY = `agnes-chat-composer:${currentUserEmail}`;") : js.index("// Gap C (TEAG-126, minimal)")]


def _hold_block() -> str:
    js = _read()
    start = js.index("let _composerHeld = false;")
    end = js.index("\n}\n", js.index("function _releaseComposer(")) + 3
    return js[start:end]


def _submit_head() -> str:
    js = _read()
    start = js.index("async function submitUserMessage")
    return js[start : js.index("ChatAttachments.restore(pendingAttachments);", start)]


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    harness = (
        "const currentUserEmail = 'a@example.com';\n"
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
        "console.log(JSON.stringify({ saved, after: _readComposerDraft(), has: store.has(COMPOSER_DRAFT_KEY) }));\n"
    )
    assert res == {"saved": "half a question", "after": "", "has": False}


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
    assert "!_draftTa.value && _savedDraft" in block


def test_the_draft_key_is_not_the_sign_in_stash():
    """Sharing the 401 key would restore the lost text twice: the stash
    merges what was already lost with what was typed."""
    assert "`agnes-chat-composer:${currentUserEmail}`" in _draft_block()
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
    ready = head.index("await ensureWsReady(swapAgent, releaseLeaving);")
    assert head.index("if (holdComposer) _releaseComposer(ta, text);") > ready
    catch = head.index("} catch (err) {", ready)
    assert head.index("if (holdComposer) _releaseComposer(ta, null);") > catch
    # Released before the 401 handler can navigate away or anything else runs.
    assert head.index("if (holdComposer) _releaseComposer(ta, null);") < head.index("handleExpiredSession(err)")


def test_a_cleared_first_message_keeps_its_draft_until_the_socket_settles():
    head = _submit_head()
    clear = head.index('    ta.value = "";\n    autosizeComposer();\n    // The box is empty but')
    assert head.index("_saveComposerDraft(text);", clear) > clear
    assert "else if (ta && !keepComposer) _saveComposerDraft(ta.value);" in head


def test_enter_on_a_held_composer_does_not_send_twice():
    js = _read()
    start = js.index('$("chat-form").onsubmit = async (e) => {')
    body = js[start : js.index("\n};\n", start)]
    assert body.index("if (_composerHeld) return;") < body.index('$("chat-input").value')


def test_a_held_composer_reads_as_busy():
    css = CHAT_CSS.read_text(encoding="utf-8")
    assert '.cloud-chat-input[aria-busy="true"]' in css
