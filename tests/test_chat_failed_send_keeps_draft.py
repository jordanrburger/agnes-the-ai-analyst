"""A send that never starts a turn must give the typed text back.

``submitUserMessage`` clears the composer synchronously for a first message (feedback
while the runner boots; a conversation that is reconnecting holds it instead, see
test_chat_composer_hold_and_draft.py). When ``ensureWsReady()`` then fails — chat disabled,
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


def test_failed_send_keeps_the_message_as_a_not_sent_row_and_leaves_the_composer_alone():
    """The ensureWsReady() failure path used to put the typed text back in
    #chat-input (the composer was cleared optimistically before the turn was
    known to start). Since #3028 the composer is the reader's NEXT message and
    is never written to by a failure: the submit's snapshot — text, chips and
    files — becomes a "Not sent" row whose Resend is the retry, so a draft
    typed during the wait is neither overwritten nor merged with it."""
    body = _submit_body()
    assert "taFailed.value = text;" not in body
    assert "_fileNeverStartedSubmit(snapshot, { resend: keepComposer, createdChatId: sessionOut.chatId });" in body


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
    # Surfaced where the row is — a note beside it, or a toast naming the
    # conversation it is kept in when that one is not on screen (#3028).
    assert "_announceNeverStarted(filed, { sentence: _noticeSentence(notice), tone: notice.tone });" in body, "the failure is not surfaced at all"
    assert "_submitFailureNotice(err)" in body, "the failure is surfaced with a sentence nobody chose"
    # No separate "Try again": it minted a second submit id beside the row
    # whose Resend already carries the original (#3028). And no hand-back to
    # the empty state — the row lives in the transcript.
    assert "showSuggestionFailure(" not in body
    assert "_markConversationNotStarted();" not in body


# ---------------------------------------------------------------------------
# Gap C (TEAG-126, minimal): a 401 mid-submit navigates the whole page away
# ---------------------------------------------------------------------------
#
# `handleExpiredSession` answers a 401 by scheduling `location.href =
# /login?next=...` — a full page navigation, so the composer refill above
# (`taFailed.value = text`) dies with the page a beat later. The draft is
# stashed in sessionStorage, keyed by the conversation it belongs to, and
# read back once at boot for the same id `/login`'s `next=` round-trips to
# (`_initialSessionId`). The server-side "startup window answers 401 instead
# of 503" change this papers over is a separate, out-of-scope fix.


def test_a_401_mid_submit_stashes_the_draft_before_the_page_navigates():
    body = _submit_body()
    stash_idx = body.index(
        "_stashDraftForSignIn(currentChatId, { typed: text, attachments: readyFiles, artifacts: pendingArtifacts });"
    )
    # Gated on the auth-redirect case specifically — an ordinary connection
    # failure already gets its retry via the composer refill alone, and
    # stashing for every failure would leak an old draft into a LATER,
    # unrelated session that happens to reuse the storage key.
    assert "err.status === 401" in body[: stash_idx + 1]
    assert "handleExpiredSession(err)" in body[: stash_idx + 1]
    assert body.index("handleExpiredSession(err)") < stash_idx


def test_the_stashed_draft_is_recovered_once_at_boot_for_the_same_session():
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index("let _initialSessionId = ")
    end = js.index("/** The in-flight deep-link restore,", start)
    boot = js[start:end]
    assert "const key = `agnes-chat-draft:${_initialSessionId}`;" in boot
    # The staged artifact chips ride in the stash too (Devin on #3021): read
    # back at boot and re-staged once the picker strip is bound.
    assert "_recoveredDraftArtifacts = _draft.artifacts;" in boot
    assert "window.ChatArtifactPicker.restore(_recoveredDraftArtifacts);" in js
    assert "sessionStorage.getItem(key);" in boot
    # Read-once: cleared right after reading, so a later boot on the same
    # deep link (a reload, not a recovery) does not keep replaying it.
    assert "sessionStorage.removeItem(key);" in boot
    # Never overwrites a composer the page has already put something else
    # into (a `?q=` seeded prompt, in particular).
    assert "!_draftTa.value" in boot


def test_the_stash_carries_the_uploaded_attachments_and_boot_rebuilds_their_chips():
    """Devin Review on #2701: a 401 mid-submit used to stash only the text;
    the attachments the submit had already taken from the composer died
    with the page. Uploaded ones are files in the workspace, so their
    references ride along and come back as ready chips after sign-in —
    once `ChatAttachments` exists, which is after the boot-time block."""
    js = CHAT_JS.read_text(encoding="utf-8")
    submit = js[js.index("async function submitUserMessage(") :]
    stash = submit[: submit.index("_stashDraftForSignIn(currentChatId, {")]
    # The shared stash helper (also used by the reconciliation's 401 branch)
    # is what writes the key the boot block reads.
    helper = js[js.index("function _stashDraftForSignIn(") :]
    helper = helper[: helper.index("\n}\n")]
    assert "const key = `agnes-chat-draft:${chatId}`;" in helper
    assert "const stash = { text, attachments: [...prior.attachments, ...attachments] };" in helper
    assert "sessionStorage.setItem(key, JSON.stringify(stash));" in helper
    assert 'a.status === "ready" && a.path' in stash
    boot = js[js.index("let _recoveredDraftAttachments = [];") : js.index("/** The in-flight deep-link restore")]
    assert "JSON.parse(_recoveredDraft)" in boot
    assert "_recoveredDraftAttachments = _draft.attachments;" in boot
    assert "!_draftTa.value && _draft.text" in boot
    rebuild = js[js.index("if (_recoveredDraftAttachments.length) {") :]
    assert js.index("const ChatAttachments = (() => {") < js.index("if (_recoveredDraftAttachments.length) {")
    assert "ChatAttachments.restore(" in rebuild[:800]
    assert 'status: "ready"' in rebuild[:800]
