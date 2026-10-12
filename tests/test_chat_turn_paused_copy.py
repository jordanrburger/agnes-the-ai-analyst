from __future__ import annotations

import re

from app.chat.kai_engine_provider import TURN_PAUSED_MESSAGE
from tests.test_chat_no_answer_stop_copy import CHAT_JS, _copy, _copy_with_action, _tone


def test_text_only_surfaces_are_told_what_happened_and_how_to_resume():
    assert "runaway spend" in TURN_PAUSED_MESSAGE
    assert '"continue"' in TURN_PAUSED_MESSAGE
    assert "background" in TURN_PAUSED_MESSAGE


def test_the_chat_shows_the_servers_sentence():
    assert _copy([["turn_paused", TURN_PAUSED_MESSAGE]]) == [TURN_PAUSED_MESSAGE]


def test_an_empty_message_still_says_it_was_paused_and_how_to_resume():
    (copy,) = _copy([["turn_paused", ""]])
    assert "runaway spend" in copy
    assert '"continue"' in copy
    assert "could not finish" not in copy


def test_beside_the_continue_button_the_sentence_does_not_ask_them_to_type():
    (copy,) = _copy_with_action([["turn_paused", TURN_PAUSED_MESSAGE]])
    assert '"continue"' not in copy
    assert "runaway spend" in copy
    assert "background" in copy


def test_a_paused_turn_is_a_wait_not_a_fault():
    assert _tone([["turn_paused", TURN_PAUSED_MESSAGE]]) == ["warn"]


def test_the_chat_offers_continue_for_a_paused_turn():
    js = CHAT_JS.read_text()
    can_resume = re.search(r"const canResume = (.*?);", js)
    assert can_resume
    assert "turn_paused" in can_resume.group(1)


def test_a_reloaded_paused_turn_keeps_its_own_notice_under_the_answer():
    js = CHAT_JS.read_text()
    start = js.index('if (m.role === "assistant" && _isInterruptedRow(m)) {')
    body = js[start : js.index("nodes.push(_historyNoteNode(text));", start)]
    assert '_interruptedReason(m) === "turn_paused"' in body
    assert 'chatErrorCopy("", "turn_paused")' in body


def test_a_reloaded_timeout_with_no_parts_does_not_repeat_its_notice_but_a_paused_answer_keeps_its_text():
    js = CHAT_JS.read_text()
    branch = js[js.index("  } else if (!parts) {") :]
    first_line = branch.splitlines()[1]
    assert first_line.strip() == 'pushTextBubble(_interruptedReason(m) === "human_input_timeout" ? "" : m.content);'
