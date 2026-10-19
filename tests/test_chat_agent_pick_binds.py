"""Picking an agent on the landing must be the agent that answers.

The landing is almost never rendered over a blank slate. Both entrances spend a
session BEFORE it paints — "+ New chat" posts one, and `/chat?agent=<slug>`
posts one — so `currentChatId` is normally already set by the time the switcher
is touched. The deferred-binding model read that as "the binding is a fact" and
dropped the pick on the floor: the hero kept naming the default agent, the panel
kept its tick on the default agent, and the first message went there too. No
error, no sign; the reader got a confident answer from the wrong place.

Run through node rather than grepped, like `test_chat_starter_click.py`: the
three functions that decide this are sliced out of `chat.js` with recording
stubs underneath them. Grepping for `_pendingPickChangesAgent` would pass with
the branch sitting behind an `if (false)`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_chat_reconnect_lifecycle import _session_readonly_block

CHAT = Path("app/web/static/js/chat.js")

#: Every function under test, plus the two resolvers they lean on.
_SLICES = (
    "function _agentById(id) {",
    "function _agentPostKey(a) {",
    "function _namedAgentForSession() {",
    "function _selectedAgent() {",
    "function _pendingPickChangesAgent() {",
    "async function _releaseSwappedEmptySession(confirmedEmpty) {",
    "function _readyUploadIds(attachments) {",
    "function _landingStartsMainConversation() {",
    "async function ensureWsReady(swapAgent = false, releaseLeaving = false, attachments = []) {",
)

AGENTS = [
    {"id": "a-default", "slug": "agnes", "is_default": True, "name": "Agnes"},
    {"id": "a-rev", "slug": "revenue", "is_default": False, "name": "Revenue"},
    {"id": "a-sup", "slug": "support", "is_default": False, "name": "Support"},
]


def _slice(src: str, opener: str) -> str:
    start = src.index(opener)
    end = src.index("\n}\n", start) + 3
    return src[start:end]


def _run(state: dict, landing: dict | None = None) -> dict:
    """Drive the landing from `state`, then report what it showed and started.

    `state` is the module's own globals: the session under the landing
    (`currentChatId`, `_sessionHasTurns`, `_currentAgentId`) and the reader's
    uncommitted pick (`_pendingAgent*`).
    """
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    src = CHAT.read_text(encoding="utf-8")
    script = "\n".join(
        [
            "const calls = {newChat: [], openSession: [], released: []};",
            # The only network call the sliced functions make is the archive
            # PUT that releases the session a swap abandons.
            "async function api(path, opts) { calls.released.push(path); }",
            f"const _agentsCache = {json.dumps(AGENTS)}; const _runnableAgents = []; const _knownAgents = [];",
            *[f"let {k} = {json.dumps(v)};" for k, v in state.items()],
            # A socket exists exactly when a session does — `openSession` is the
            # only thing that opens one. Modelled rather than fixed because the
            # branch ORDER matters as much as the branch: a live socket is what
            # made the old code short-circuit before it could see the pick.
            "let ws = currentChatId ? {readyState: 1, close() { this.readyState = 3; }} : null;",
            # `ensureWsReady`'s no-current-chat fallback also checks this
            # (TEAG-212, #2869 round 5) — none of this file's
            # scenarios have an upload racing the send, so it always reads
            # as "nothing in flight".
            "let _pendingUploadChatId = null;",
            f"let _agentLanding = {json.dumps(landing)};",
            "async function openMainConversation(ref, opts) {",
            "  calls.ensured = [ref, !!(opts && opts.create)];",
            "  currentChatId = 'session-main'; _currentAgentId = ref;",
            "  ws = {readyState: 1, close() {}};",
            "}",
            "function _startMainConversationFromLanding() {",
            "  return openMainConversation(_agentLanding.agentRef, { create: true });",
            "}",
            "const _artifactBound = typeof ARTIFACT_BOUND !== 'undefined' && ARTIFACT_BOUND;",
            "function _boundDiscussMeta() { return _artifactBound ? {artifact_chat: {bound: true}} : null; }",
            "async function newChat(slug) {",
            "  calls.newChat.push(slug === undefined ? null : slug);",
            (
                "  currentChatId = 'session-new'; _currentAgentId = "
                "(_agentsCache.find(a => a.slug === slug) || {}).id || 'a-default';"
            ),
            "  _pendingAgentSlug = null; _pendingAgentId = null; _pendingAgentPicked = false;",
            "  ws = {readyState: 1, close() {}};",
            "}",
            "async function openSession(id) { calls.openSession.push(id); ws = {readyState: 1, close() {}}; }",
            _session_readonly_block(),
            *[_slice(src, opener) for opener in _SLICES],
            # Read the hero BEFORE sending: it is what the reader is looking at
            # when they decide to hit send.
            "const shown = _selectedAgent();",
            "calls.shown = shown ? shown.slug : null;",
            # THE REAL ORDER. `submitUserMessage` decides the swap, then marks
            # the conversation started (which sets `_sessionHasTurns`), and only
            # then awaits the socket. Reproduced exactly, because doing it the
            # other way round is precisely the bug this file now guards.
            "const swapAgent = !!currentChatId && !_sessionHasTurns && _pendingPickChangesAgent();",
            "const releaseLeaving = swapAgent && _sessionEmptyConfirmed;",
            # `_markConversationStarted()`, faithfully: it resets the emptiness
            # proof as well as setting the turns flag — which is exactly why the
            # proof has to be captured above rather than read later.
            "_sessionHasTurns = true; _sessionEmptyConfirmed = false;",
            "await ensureWsReady(swapAgent, releaseLeaving);",
            "calls.boundTo = _currentAgentId;",
            "console.log(JSON.stringify(calls));",
        ]
    )
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def _landing(**over) -> dict:
    """The state "+ New chat" leaves behind: a session row, no turns, default agent."""
    state = {
        "currentChatId": "session-eager",
        "_sessionHasTurns": False,
        # "+ New chat" opens the session and its history fetch comes back
        # empty, which is the PROOF the release helpers require.
        "_sessionEmptyConfirmed": True,
        "_currentAgentId": "a-default",
        "_pendingAgentSlug": None,
        "_pendingAgentId": None,
        "_pendingAgentPicked": False,
    }
    state.update(over)
    return state


def _picked(slug: str, agent_id: str | None) -> dict:
    return {"_pendingAgentSlug": slug, "_pendingAgentId": agent_id, "_pendingAgentPicked": True}


class TestThePickWins:
    def test_an_agent_picked_after_new_chat_is_the_one_that_answers(self):
        """The regression itself. Before the fix this bound `a-default`."""
        calls = _run(_landing(**_picked("revenue", "a-rev")))
        assert calls["newChat"] == ["revenue"]
        assert calls["openSession"] == []
        assert calls["boundTo"] == "a-rev"

    def test_the_hero_names_the_pick_before_the_message_goes(self):
        """What the reader is looking at has to agree with what they will get —
        the two disagreeing silently is the whole complaint."""
        calls = _run(_landing(**_picked("revenue", "a-rev")))
        assert calls["shown"] == "revenue"

    def test_switching_away_from_an_eager_agent_session_rebinds(self):
        """`/chat?agent=support` spends a session too, so the second pick has to
        beat a NAMED binding, not just the default one."""
        calls = _run(
            _landing(_currentAgentId="a-sup", **_picked("revenue", "a-rev")),
        )
        assert calls["newChat"] == ["revenue"]
        assert calls["boundTo"] == "a-rev"

    def test_picking_the_plain_chat_out_of_an_agent_session_rebinds(self):
        """The default agent is a choice, not an absence — and its pick carries
        a null id, which is why `_pendingAgentPicked` exists."""
        calls = _run(_landing(_currentAgentId="a-sup", **_picked("agnes", None)))
        assert calls["newChat"] == ["agnes"]
        assert calls["shown"] is None


class TestThePickDoesNotOverreach:
    def test_no_pick_reuses_the_session_already_open(self):
        """The deferred model's whole point: a landing nobody touched must not
        spend a second session."""
        calls = _run(_landing())
        assert calls["newChat"] == []
        assert calls["boundTo"] == "a-default"

    def test_picking_the_agent_already_bound_reuses_the_session(self):
        """Opening the switcher and choosing what it already says is a no-op,
        not a new session — three of those is the concurrency cap."""
        calls = _run(_landing(_currentAgentId="a-rev", **_picked("revenue", "a-rev")))
        assert calls["newChat"] == []

    def test_a_started_conversation_ignores_a_stale_pick(self):
        """Once there is a turn the binding is a fact. A pick that somehow
        survived must not silently move the conversation mid-thread."""
        calls = _run(
            _landing(_sessionHasTurns=True, _currentAgentId="a-sup", **_picked("revenue", "a-rev")),
        )
        assert calls["newChat"] == []
        assert calls["shown"] == "support"
        assert calls["boundTo"] == "a-sup"

    def test_with_no_session_at_all_the_pick_still_creates_one(self):
        """The path that already worked, kept working."""
        calls = _run(_landing(currentChatId=None, **_picked("revenue", "a-rev")))
        assert calls["newChat"] == ["revenue"]


class TestTheOrderIsTheContract:
    """The first fix was right and still did nothing, because of where it ran.

    `ensureWsReady` asked "is this still a landing" by reading
    `_sessionHasTurns` — but `submitUserMessage` calls
    `_markConversationStarted()`, which sets that flag, BEFORE it awaits the
    socket. So the question was always answered after the answer had changed,
    the swap never fired, and the message went to the session's old agent. The
    unit tests above passed throughout: they set the flag themselves and called
    `ensureWsReady` in isolation, which is exactly the call order the bug is
    not in.

    So the order is the contract, and it is asserted as one.
    """

    def _src(self) -> str:
        return CHAT.read_text(encoding="utf-8")

    def test_the_swap_is_decided_before_the_conversation_is_marked_started(self):
        src = self._src()
        submit = src.index("async function submitUserMessage")
        end = src.index("\n}\n", submit)
        body = src[submit:end]
        decide = body.index("const swapAgent =")
        mark = body.index("_markConversationStarted()")
        assert decide < mark, (
            "the swap decision moved after _markConversationStarted(), which sets "
            "_sessionHasTurns — the flag the decision reads. It will silently never fire."
        )

    def test_the_release_proof_is_captured_before_the_conversation_is_marked_started(self):
        """`_markConversationStarted` resets `_sessionEmptyConfirmed` too, so a
        release helper that read the flag afterwards always found it unproven
        and kept the abandoned session live (review on #2389)."""
        src = self._src()
        submit = src.index("async function submitUserMessage")
        end = src.index("\n}\n", submit)
        body = src[submit:end]
        capture = body.index("const releaseLeaving = swapAgent && _sessionEmptyConfirmed;")
        mark = body.index("_markConversationStarted()")
        assert capture < mark, "the emptiness proof is read after the line that resets it"
        assert "ensureWsReady(swapAgent, releaseLeaving, pendingAttachments)" in body

    def test_the_decision_is_passed_in_rather_than_remade(self):
        """`ensureWsReady` must not re-derive it: by the time it runs, the flag
        it would read has already been flipped by the line above."""
        src = self._src()
        fn = src.index("async function ensureWsReady")
        end = src.index("\n}\n", fn)
        body = src[fn:end]
        assert "_pendingPickChangesAgent()" not in body, (
            "ensureWsReady re-derives the swap from state its caller has already changed"
        )
        assert "swapAgent = false" in src[fn : fn + 80], "the reconnect paths must default to no swap"

    def test_every_other_entry_defaults_to_not_rebinding(self):
        """Only a submit may rebind. A reconnect re-opening the socket must
        never move a live conversation to another agent."""
        src = self._src()
        calls = [ln for ln in src.splitlines() if "ensureWsReady(" in ln and "function" not in ln]
        passing = [ln for ln in calls if "ensureWsReady()" not in ln]
        assert len(passing) == 1, f"expected exactly one caller to request a swap, got {calls}"
        assert "swapAgent" in passing[0]


class TestTheSwapReleasesTheSessionItLeaves:
    """`submitUserMessage` sets `_sessionHasTurns` before the socket is awaited,
    so `newChat`'s own release helper — which reads that flag — kept the empty
    session a swap abandons. It stayed live against the concurrency cap, and
    the third agent picked in a row was refused for a slot the reader was
    holding themselves."""

    def test_a_swap_archives_the_empty_session_it_abandons(self):
        out = _run(_landing(**_picked("revenue", "a-rev")))
        assert out["newChat"] == ["revenue"]
        assert out["released"] == ["/api/chat/sessions/session-eager/archived"]

    def test_but_only_a_confirmed_empty_one(self):
        """A history fetch that failed or was superseded leaves the same
        absence of turns; that is not proof, and a real conversation must
        never be archived on it."""
        out = _run(_landing(_sessionEmptyConfirmed=False, **_picked("revenue", "a-rev")))
        assert out["newChat"] == ["revenue"], "the swap itself still happens"
        assert out["released"] == []

    def test_no_swap_releases_nothing(self):
        out = _run(_landing())
        assert out["newChat"] == []
        assert out["released"] == []


class TestAnArtifactBoundConversationIgnoresThePicker:
    def test_a_pick_cannot_swap_an_artifact_bound_session(self):
        calls = _run(_landing(ARTIFACT_BOUND=True, **_picked("revenue", "a-rev")))
        assert calls["newChat"] == []
        assert calls["boundTo"] == "a-default"
