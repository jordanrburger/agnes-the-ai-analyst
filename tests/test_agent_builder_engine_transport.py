"""The engine-backed builder pane, pinned where a browser test cannot reach.

Two invariants and one contract. (1) The builder session is opened AS THE
OWNER on the owner's default agent — `resolveSlug` returns '' and the page
never sends `agent_slug` for it — because MCP tools then run under exactly
the grants the sanitizer accepts ids from. (2) Nothing on the engine path
writes: the page posts the reply to `engine-reply` and merges the returned
patch into the unsaved draft, the same as a one-shot turn. (3) The shell owns
the cards, so a fifth builder gets them by using the shell.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
PREVIEW = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js").read_text(encoding="utf-8")
SHELL = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js").read_text(encoding="utf-8")


def _block(src: str, start: str, size: int = 2500) -> str:
    i = src.index(start)
    return src[i : i + size]


def test_the_builder_session_runs_as_the_owner_not_the_edited_agent():
    block = _block(PAGE, "var builderEngine = BuilderPreview({")
    assert "resolveSlug: function () { return ''; }" in block, (
        "the builder session must open on the caller's default agent"
    )
    assert "agent_slug" not in block
    assert "profile: 'agent-builder'" in block


def test_the_context_carries_the_draft_and_the_pages_candidates():
    block = _block(PAGE, "var builderEngine = BuilderPreview({")
    assert "profile_context:" in block
    assert "agent_id: a.id" in block
    assert "config: agentPayload(a)" in block
    assert "plugin_candidates: pluginCandidates()" in block


def test_the_reply_is_parsed_server_side_and_merged_into_the_draft():
    assert "/builder/engine-reply" in PAGE
    block = _block(PAGE, "function engineReply(")
    assert "apply" not in block, "the engine path never writes"
    assert "mergePatch(" in block


def test_the_page_falls_back_to_the_one_shot_turn():
    assert "engineTransport = false" in PAGE
    assert "BuilderShell.fallbackNotice(" in PAGE
    assert "BuilderShell.turn(" in PAGE  # the fallback is the old transport, unchanged


def test_the_preview_service_owns_the_cards():
    for name in ("question_request", "question_resolved", "approval_request", "approval_resolved"):
        assert name in PREVIEW, f"builder_preview.js ignores {name}"
    assert "answerQuestion:" in PREVIEW and "decideApproval:" in PREVIEW
    flat = PREVIEW.replace("'", '"')
    assert '"question_answer"' in flat and '"approval_decision"' in flat


def test_the_shell_draws_the_cards_and_withholds_a_half_open_fence():
    for name in (
        "question: question,",
        "approval: approval,",
        "fallbackNotice: fallbackNotice,",
        "visibleStream: visibleStream,",
    ):
        assert name in SHELL, f"BuilderShell no longer exports {name.split(':')[0]}"
    body = re.search(r"function visibleStream\(text\) \{(.*?)\n  \}", SHELL, re.DOTALL)
    assert body and "```" in body.group(1)


def test_a_hand_edit_between_turns_is_told_to_the_session():
    assert "Edited by hand since your last reply" in PAGE


def test_the_tool_call_is_the_patch_channel_and_goes_through_the_same_sanitizer():
    """The live run showed the model reaches for tools, not trailers: the
    page must read `agent_builder_propose` off the tool_call frame and still
    post it to engine-reply (server-side sanitizer), never merge it raw."""
    assert "opts.onToolCall" in PREVIEW, "builder_preview.js no longer hands tool_call frames to the page"
    block = _block(PAGE, "onToolCall: function (frame)")
    assert "agent_builder_propose" in block
    assert "engineReplyPatch(" in block
    fn = _block(PAGE, "function engineReplyPatch(")
    assert "/builder/engine-reply" in fn and "mergePatch(" in fn
    assert "a[" not in fn.split("mergePatch(")[0], (
        "the raw tool argument must not touch the draft before the server sanitized it"
    )


def test_proposals_apply_in_tool_call_order():
    """Two proposals in one turn (seen live: a retry with corrected ids) must
    land in the order the model made them, not in response order — one
    promise chain, and the final reply waits on it."""
    fn = _block(PAGE, "function engineReplyPatch(")
    assert "patchQueue = patchQueue.then(" in fn
    reply = _block(PAGE, "function engineReply(raw)", 600)
    assert "patchQueue.then(" in reply


def test_the_merge_baseline_is_per_turn_and_follows_only_the_models_writes():
    """An owner's edit made while a proposal is in the air must survive the
    next proposal of the same turn; a field the model set in proposal one
    must still be correctable by proposal two. Both hold when the baseline
    is snapshotted at dispatch and updated only by mergePatch."""
    merge = _block(PAGE, "function mergePatch(a, patch, sent)", 4000)
    assert "sent[k] = deepCopy(patch[k]);" in merge
    send = _block(PAGE, "function sendEngineTurn(text, file)")
    assert "turnSent = deepCopy(agentPayload(a));" in send
    fn = _block(PAGE, "function engineReplyPatch(")
    assert "lastSentCfg = agentPayload(a)" not in fn, "a proposal must not move the hand-edit baseline"


def test_the_proposal_queue_is_reset_with_the_builder():
    reset = _block(PAGE, "function resetBuilderPanes()", 900)
    assert "patchQueue = Promise.resolve();" in reset
    assert "turnSent = null;" in reset


def test_the_baseline_holds_copies_not_references():
    """`knowledge`/`plugins` are arrays and `surfaces` an object; the picker
    edits them in place. A baseline sharing the reference would change with
    the draft and hand every such edit to the next proposal."""
    assert "function deepCopy(v)" in PAGE
    merge = _block(PAGE, "function mergePatch(a, patch, sent)", 4000)
    assert "sent[k] = deepCopy(patch[k]);" in merge
    send = _block(PAGE, "function sendEngineTurn(text, file)")
    assert "turnSent = deepCopy(agentPayload(a));" in send


def test_a_late_reply_for_a_builder_that_is_gone_touches_nothing():
    """Switching agents while the final reply is being parsed: the old
    reply must not land in the new transcript nor patch the old agent."""
    fn = _block(PAGE, "function engineReplyText(a, raw)", 1800)
    assert fn.count("if (current() !== a) return null;") == 2, "both the success and the failure path must check"


def test_a_cancelled_send_for_a_builder_that_is_gone_touches_nothing():
    send = _block(PAGE, "function sendEngineTurn(text, file)", 1600)
    assert "err.kind === 'cancelled'" in send and "current() !== a" in send


def test_a_git_bound_prompt_is_never_patched_on_either_transport():
    """main's rule for the one-shot merge (a `prompt_binding` owns
    `instructions`) must hold in the shared mergePatch, which both
    transports use."""
    merge = _block(PAGE, "function mergePatch(a, patch, sent)", 4000)
    assert "if (k === 'instructions' && a.prompt_binding) return;" in merge


def test_the_opening_turn_is_told_what_the_conversation_is_for():
    """The persona alone did not survive the tool surface.

    Measured on the live engine: given "an agent that writes hi to me every
    day", the model called `agent_list`, `whoami`, `agent_runs` and Bash,
    found an unrelated draft of the owner's and answered with directions to
    the Agents page — `agent_builder_propose` never called, the panel still
    empty. The same message with this directive appended called the tool
    first. So it is sent, and it is sent on the OPENING turn only: by the
    second the conversation is already about the panel.
    """
    block = _block(PAGE, "function sendEngineTurn(text, file) {")
    # A turn carrying a file brings its own directive (attachedBlock), so the
    # opening one is withheld there rather than sent twice.
    assert "var directive = (startersApply() && !file) ? OPENING_DIRECTIVE : '';" in block, (
        "the directive rides on the opening turn only"
    )
    assert "builderEngine.send(shown + (file ? attachedBlock(file) : '') + note + directive)" in block, (
        "it must reach the engine"
    )
    # ...and it is read before the push that ends the opening turn, or every
    # turn would carry it.
    assert block.index("var directive") < block.index("conv.push({ role: 'user'")
    assert "agent_builder_propose" in PAGE[PAGE.index("var OPENING_DIRECTIVE") :][:600]


def test_the_directive_is_sent_and_never_shown():
    """The transcript keeps the owner's own words: `conv` holds the typed
    text (plus an attachment marker when a file rode the turn — see
    tests/test_agent_builder_attachments.py), the directive is appended to
    what goes over the socket."""
    block = _block(PAGE, "function sendEngineTurn(text, file) {")
    assert "var shown = visibleText(text, file);" in block
    assert "conv.push({ role: 'user', text: shown });" in block, "the pane shows the typed text alone"
    assert "directive" not in block[block.index("var shown") : block.index("conv.push(")]


def test_a_turn_that_reports_nothing_says_so():
    """A turn can end with no reply AND no error.

    Seen twice on a live instance out of memory: the kernel killed the
    sandbox mid-turn, the socket closed, "Thinking…" vanished and nothing
    took its place — a page that looks idle and an owner who cannot tell a
    dead turn from a slow one. The service reports what it knows; when it
    knows nothing, the page says that much.
    """
    block = _block(PAGE, "var builderEngine = BuilderPreview({", 4200)
    assert "turnAnswered = true; return engineReply(raw)" in block, "a reply marks the turn answered"
    assert "else if (!turnAnswered) {" in block, "an unreported turn must not end in silence"
    assert "ended without an answer" in block


def test_a_dead_turn_does_not_deny_a_proposal_it_already_applied():
    """A proposal reaches the panel ahead of the reply.

    `onToolCall` sanitizes and merges it on its own, so a turn that dies
    afterwards has still changed what the owner is looking at — and the
    notice used to tell them "Nothing was changed", contradicting the
    configuration in front of them (Devin Review on this PR).
    """
    block = _block(PAGE, "var builderEngine = BuilderPreview({", 4200)
    # Remembered where the patch LANDS, never on the tool-call frame: that
    # frame is the model's intent, and the sanitize round trip can still
    # refuse it, fail, or find every field owned by the owner (Devin Review,
    # second round). `mergePatch` reports whether the draft actually changed.
    tool_call = _block(PAGE, "onToolCall: function (frame) {", 700)
    assert "turnProposed" not in tool_call, "intent is not application"
    assert "if (mergePatch(a, body.patch || {}, sent)) turnProposed = true;" in PAGE
    merge = _block(PAGE, "function mergePatch(a, patch, sent) {", 4000)
    assert "if (!Object.keys(patch).length) return false;" in merge
    assert "var applied = Object.keys(touched).length > 0;" in merge, (
        "a patch whose every field the owner held changes nothing"
    )
    assert merge.index("var applied") < merge.index("renderCfgPane();"), (
        "captured before the render that clears `touched`"
    )
    assert "return applied;" in merge
    # The denial is reachable ONLY when nothing was proposed.
    notice = block[block.index("else if (!turnAnswered) {") :]
    assert "turnProposed" in notice[:400], "the wording has to branch on it"
    assert "What it proposed is in the configuration, unsaved" in notice
    assert "Nothing was changed" in notice
    send = _block(PAGE, "function sendEngineTurn(text, file) {")
    assert "turnProposed = false;" in send, "and it is per turn, not per conversation"


def test_a_turn_the_owner_stops_is_not_reported_as_silent():
    """Stop is an answer of its own — the notice above is for a turn that
    stopped on its own."""
    stop = _block(PAGE, "if (t.getAttribute('data-ag-stop') === 'create'", 400)
    assert "turnAnswered = true;" in stop
    assert stop.index("turnAnswered = true;") < stop.index("builderEngine.cancel();")


def test_a_restore_never_replaces_a_conversation_already_under_way():
    """The composer stays live while the restore's two fetches run, and
    `adopt` closes whatever socket it finds. An owner quick enough to send
    first would have had their turn moved into a hidden session and its
    answer lost (Devin Review, #2736)."""
    block = _block(PAGE, "function restorable(agentId) {", 400)
    assert "currentId === agentId" in block
    assert "!convBusy" in block and "!be.session" in block and "!conv.length" in block
    restore = _block(PAGE, "function restoreConversation(agentId) {", 2000)
    # Checked on BOTH hops — the second fetch is where the race actually lands.
    assert restore.count("restorable(agentId)") == 2


def test_a_restore_reads_every_page_not_the_first():
    """The bare listing is a bounded read of the OLDEST rows, so a long
    conversation would come back missing the turns the owner remembers."""
    block = _block(PAGE, "function fetchAllMessages(sid, acc, cursor, pages) {", 1200)
    assert "messages?limit=" in block and "cursor=" in block
    assert "body.next_cursor" in block, "it must follow the envelope's cursor"
    # The pages are oldest-first, so a cap on what to FETCH keeps the wrong
    # end (Devin Review: stopping at 2000 preserved 1-2000 of 2100). The walk
    # runs on and the window slides.
    assert "acc.slice(acc.length - RESTORE_WINDOW)" in block, "the window keeps the NEWEST"
    assert "(pages || 0) < RESTORE_MAX_PAGES" in block, "the page count is what bounds the walk"
    assert "acc.length < 2000" not in block, "never bound the walk by what is kept"
    assert "fetchAllMessages(sid, [], null)" in PAGE


def test_a_restored_reply_shows_the_prose_not_the_protocol():
    """`engine-reply` strips these fences server-side on the live path, but
    the STORED message is raw model output — restoring it verbatim showed the
    payload the live pane had hidden."""
    fences = re.search(r"var PROTOCOL_FENCES = \[([^\]]+)\]", PAGE)
    assert fences, "the page must name the fences it strips"
    in_page = {f.strip().strip("'\"") for f in fences.group(1).split(",")}
    server = (ROOT / "app" / "api" / "agent_builder.py").read_text(encoding="utf-8")
    in_server = set(re.findall(r'strip_fenced\(prose, "([a-z_]+)"\)', server))
    in_server |= set(re.findall(r'extract_fenced_json\([^,]+, "([a-z_]+)"\)', server))
    assert in_server, "the server's own list must be discoverable, or this guard is vacuous"
    assert in_server <= in_page, f"the page misses fences the server strips: {in_server - in_page}"


def test_a_resumed_conversation_is_told_what_the_panel_holds():
    """A restored session was told the draft when it was created and has
    heard nothing since; with no baseline the note said nothing at all and
    the model could propose over newer values (Devin Review, #2736)."""
    block = _block(PAGE, "function handEditNote(a) {", 1400)
    assert "if (!lastSentCfg && !convResumed) return '';" in block
    assert "var seen = lastSentCfg || {};" in block, "everything is news to a resumed session"
    assert "var lead = lastSentCfg ? HAND_EDIT_NOTE : RESUMED_NOTE;" in block, (
        "and the lead-in must not claim the owner typed it"
    )
    assert "convResumed = true;" in _block(PAGE, "function restoreConversation(agentId) {", 2000)
    assert "convResumed = false;" in _block(PAGE, "function resetBuilderPanes() {", 600)
