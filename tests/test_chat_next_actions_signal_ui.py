"""The accept signal in chat.js (spec 2026-09-16 §1.1) — structural pins, the
same trade-off tests/test_chat_next_actions_never_autosend.py documents (no
jsdom in this repo)."""

from __future__ import annotations

import re
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")

#: The function that follows ``submitUserMessage`` in chat.js — the end of the
#: slice the send-path pins look at.
_AFTER_SUBMIT = "function _syncComposerHeightVar"


def _js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _fn(js: str, name: str, until: str) -> str:
    return js[js.index(f"function {name}") : js.index(until)]


def _code_only(body: str) -> str:
    return re.sub(r"(?m)^[ \t]*//.*$", "", body)


def test_only_the_send_path_records_an_accept():
    js = _js()
    render = _code_only(_fn(js, "renderNextActions", "function _clearNextActions"))
    assert "next-actions/accept" not in render and "api(" not in render, "a click pre-fills; it records nothing"
    record = _code_only(_fn(js, "_recordNextActionAccept", "function submitUserMessage"))
    assert "/next-actions/accept" in record
    submit = _fn(js, "submitUserMessage", _AFTER_SUBMIT)
    assert submit.index("_takeComposerSeed()") < submit.index("hideCapabilities()"), (
        "take the seed before the composer is cleared"
    )
    # …but RECORD only once `user_msg` has gone out: every earlier return
    # (onboarding takeover, runner not ready, dropped socket) is not a send.
    send_at = submit.index('type: "user_msg"')
    # …compared against the RAW composer text, not the attachment-augmented
    # message: attaching a file to an unchanged suggestion is not an edit.
    assert submit.index("_recordNextActionAccept(nextActionSeed, rawText)") > send_at
    assert "_recordNextActionAccept(" not in submit[:send_at]


def test_the_readers_own_text_never_travels():
    body = _code_only(_fn(_js(), "_recordNextActionAccept", "function submitUserMessage"))
    assert "text: seed.text" in body
    assert "text: sentText" not in body
    assert "edited:" in body and "!==" in body, "edited is a comparison, not the sentence"
    assert ".catch(" in body, "telemetry failure is swallowed"


def test_a_click_seeds_the_composer_and_clearing_it_drops_the_seed():
    js = _js()
    render = _fn(js, "renderNextActions", "function _clearNextActions")
    assert "_composerSeed = {" in render
    assert "ta.value = action" in render, "the never-autosend pin keeps its anchor"
    listener = js[js.index('$("chat-input").addEventListener("input"') :]
    listener = listener[: listener.index("});") + 3]
    assert "_composerSeed = null" in listener


def test_render_accepts_objects_and_strings():
    render = _fn(_js(), "renderNextActions", "function _clearNextActions")
    assert 'typeof entry === "string"' in render
    assert "btn.dataset.source" in render and "btn.dataset.itemId" in render


def test_the_memory_chip_is_fetched_after_finalize_and_after_a_reload_and_fails_silently():
    js = _js()
    fn = _code_only(_fn(js, "_loadMemoryFollowUp", "function renderNextActions"))
    assert "/next-actions/memory" in fn
    assert ".catch(" in fn or "catch (" in fn, "a suggestion that could not be fetched was never promised"
    assert "lastAssistantArticle" in fn, "the chip belongs only under the conversation's tail"
    assert 'source: "memory"' in fn and "badge:" in fn
    assert "showToast" not in fn and "setStatus" not in fn, "never a visible error"
    finalize = (
        _fn(js, "finalizeAssistantMessage", "function _publishComposerHeight")
        if "function _publishComposerHeight" in js[js.index("function finalizeAssistantMessage") :]
        else js[js.index("function finalizeAssistantMessage") :]
    )
    assert "_loadMemoryFollowUp(" in finalize[:4000]
    history = js[js.index("const lastTurnMsg = [...history]") : js.index("const lastTurnMsg = [...history]") + 1200]
    assert "_loadMemoryFollowUp(" in history


def test_the_badge_is_text_content_only():
    render = _code_only(_fn(_js(), "renderNextActions", "function _clearNextActions"))
    assert "b.textContent = badge" in render
    assert "innerHTML" not in render


def test_the_memory_chip_takes_the_third_slot_never_a_fourth():
    fn = _code_only(_fn(_js(), "_loadMemoryFollowUp", "function renderNextActions"))
    assert "slice(0, Math.max(0, _NEXT_ACTIONS_MAX - 1))" in fn, "three model chips + memory must not render four"


def test_programmatic_composer_replacements_drop_the_seed():
    """History recall, a slash pick and a landing starter replace the composer
    without an `input` event; each goes through `_setComposerText`, which
    drops the chip seed so the recalled prompt is not recorded as an accept."""
    js = _js()
    helper = _code_only(js[js.index("function _setComposerText") : js.index("async function _loadMemoryFollowUp")])
    assert "ta.value = value" in helper and "_composerSeed = null" in helper
    keydown = js[js.index('$("chat-input").addEventListener("keydown"') :]
    keydown = keydown[: keydown.index('$("chat-input").addEventListener("input"')]
    assert keydown.count("_setComposerText(ta, ") == 2, "both ArrowUp and ArrowDown recalls"
    assert "ta.value = _promptHistory" not in keydown
    slash = js[js.index("function _slashMenu_selectCurrent") :][:1200]
    assert "_setComposerText(ta, `/${it.name} `)" in slash
    starters = js[js.index("function wireSuggestionButtons") :][:900]
    assert "_setComposerText(ta, text)" in starters
