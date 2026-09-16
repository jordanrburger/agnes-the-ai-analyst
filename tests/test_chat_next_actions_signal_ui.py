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
    assert "_recordNextActionAccept(text)" in submit
    assert submit.index("_recordNextActionAccept(text)") < submit.index("hideCapabilities()"), (
        "record before the composer is cleared"
    )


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
