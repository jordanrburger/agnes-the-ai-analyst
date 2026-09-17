"""A send that never starts a turn must give the typed text back.

``submitUserMessage`` clears the composer synchronously (immediate feedback
while the runner boots). When ``ensureWsReady()`` then fails — chat disabled,
manager not initialized, session POST refused — the turn never began, so the
cleared draft is pure loss. Same static-source contract style as
test_chat_input_history_recall.py: no headless browser in CI.
"""

from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _submit_body() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("async function submitUserMessage")
    end = js.index('renderMessage({ role: "user", content: text });', start)
    return js[start:end]


def test_failed_send_restores_the_composer_text():
    body = _submit_body()
    assert "taFailed.value = text;" in body, (
        "the ensureWsReady() failure path must put the typed text back in "
        "#chat-input — the composer was cleared optimistically before the "
        "turn was known to start"
    )


def test_failed_send_still_reports_the_failure_and_unsettles_the_agent():
    """It must SAY something and it must unsettle the agent.

    The wording moved twice. First off the thread's status pill (`Could not
    start chat: <raw HTTP status>`), which on the landing is ~700px from the
    composer the reader just used — and since this catch always hands them back
    to the empty state, it fired alongside the inline failure under the
    suggestions, giving one failure two wordings. Then out of this block
    entirely (#2593): the single sentence it showed was an OUTAGE, which most
    of what reaches here is not, so WHICH sentence is now chosen in
    `_submitFailureNotice` from what the server actually said. The outage
    sentence still exists — as that function's fallback, for a failure nobody
    explained — and `tests/test_chat_concurrency_cap_refusal.py` runs the
    choosing.
    """
    body = _submit_body()
    assert "showSuggestionFailure(" in body, "the failure is not surfaced at all"
    assert "_submitFailureNotice(err)" in body, "the failure is surfaced with a sentence nobody chose"
    assert "_markConversationNotStarted();" in body
