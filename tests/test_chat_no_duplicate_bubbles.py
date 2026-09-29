"""One message, one bubble.

A chat showed the same message twice, and a page reload made the second copy
vanish — so the duplication was in the live render, not in what was persisted.
Three separate things in ``chat.js`` allowed it, and this file pins all three.
Static-source contract style, like ``test_chat_failed_send_keeps_draft.py``:
no headless browser in CI.
"""

from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")
ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")


def _js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


def _slice(src: str, start_marker: str, end_marker: str) -> str:
    start = src.index(start_marker)
    return src[start : src.index(end_marker, start)]


class TestOnboardingResubmitDoesNotEchoTwice:
    """``submitUserMessage`` draws the user's bubble BEFORE asking onboarding
    whether it is taking the turn over — it has to, or the gap-resolver's card
    would render above the message it answers. The resolver's CTA then calls
    ``submitUserMessage`` again to send the message for real, and that second
    pass used to draw the same bubble again."""

    def test_the_echo_is_conditional(self):
        body = _slice(_js(), "async function submitUserMessage", "lastUserText = text;")
        # Still conditional on `echo`; the one addition (#3028) is a resend
        # whose own bubble a session open wiped during the wait — drawn afresh
        # rather than handed in detached.
        assert "const drawEcho = echo || !!(givenEl && !givenEl.isConnected);" in body
        assert 'if (drawEcho) renderMessage({ role: "user", content: text });' in body

    def test_the_parameter_defaults_to_echoing(self):
        assert (
            "async function submitUserMessage(text, { echo = true, submitId: givenId = null, el: givenEl = null, keepComposer = false } = {}) {"
            in _js()
        ), "every ordinary send must still draw the user's bubble; only the resubmit opts out"

    def test_the_onboarding_resubmit_hook_opts_out(self):
        # …and hands the card's own bubble back in as the echo, so a failed
        # send marks that one rather than drawing the text again (Devin Review
        # on #2701, rounds 12-13).
        assert (
            "resubmit: (text, el, artifacts) => submitUserMessage(text, { echo: false, el: el || null, submitId: _submitIdCarrying(artifacts) }),"
            in _js()
        )

    def test_the_resolver_still_resubmits(self):
        # If the CTA stopped resubmitting, `echo: false` would be dead and the
        # user's question would silently never be answered.
        assert "hooks.resubmit(" in ONBOARDING_JS.read_text(encoding="utf-8")


class TestOpenSessionDropsTheReplayWatermark:
    """``openSession`` always reloads history. Sending the pre-existing
    ``last_seq`` as well asks the server to replay a turn that completed while
    we were away, which streams into a new bubble on top of the reloaded copy.
    History and replay are one source or the other, never both."""

    def test_the_watermark_is_cleared_for_every_caller(self):
        head = _slice(_js(), "async function openSession(", "_resetStreamingState();")
        assert "lastSeenSeqByChat.delete(chatId);" in head, (
            "clearing it inside openSession is what covers ensureWsReady() "
            "after a drop and a chat switch-and-back, not just the reconnect"
        )

    def test_history_is_still_reloaded_in_the_same_call(self):
        # The clear is only correct BECAUSE the reload is unconditional here.
        body = _slice(_js(), "async function openSession(", "const proto =")
        assert "await loadAndRenderHistory(chatId, { switching: _switchingSession });" in body

    def test_full_refresh_keeps_its_own_clear(self):
        # That handler reloads history directly, without going through
        # openSession, so it still has to drop the watermark itself.
        assert "lastSeenSeqByChat.delete(currentChatId);" in _js()


class TestRenderMessageDedupesOnRowId:
    """A backstop under both fixes: the server has always sent the row id and
    nothing read it, so any row delivered twice was drawn twice."""

    def test_a_row_already_on_screen_is_not_drawn_again(self):
        body = _slice(_js(), "function renderMessage(m) {", "const parts =")
        assert 'querySelector(`[data-message-id="${_attrValue(m.id)}"]`)) return;' in body
        assert "if (m.id &&" in body, "a bubble with no id must still render"

    def test_the_id_is_stamped_where_the_lookup_can_find_it(self):
        assert "idCarrier.dataset.messageId = String(m.id);" in _js()

    def test_the_server_actually_sends_the_id(self):
        # The dedupe is vacuous if the history payload drops it.
        api = Path("app/api/chat.py").read_text(encoding="utf-8")
        assert '"id": m.id' in api

    def test_the_selector_value_is_escaped(self):
        assert "function _attrValue(v) {" in _js()
