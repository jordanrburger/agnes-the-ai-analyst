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

CHAT = Path("app/web/static/js/chat.js")

#: Every function under test, plus the two resolvers they lean on.
_SLICES = (
    "function _agentById(id) {",
    "function _namedAgentForSession() {",
    "function _selectedAgent() {",
    "function _pendingPickChangesAgent() {",
    "async function ensureWsReady() {",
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


def _run(state: dict) -> dict:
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
            "const calls = {newChat: [], openSession: []};",
            f"const _agentsCache = {json.dumps(AGENTS)};",
            *[f"let {k} = {json.dumps(v)};" for k, v in state.items()],
            # A socket exists exactly when a session does — `openSession` is the
            # only thing that opens one. Modelled rather than fixed because the
            # branch ORDER matters as much as the branch: a live socket is what
            # made the old code short-circuit before it could see the pick.
            "let ws = currentChatId ? {readyState: 1, close() { this.readyState = 3; }} : null;",
            "async function newChat(slug) {",
            "  calls.newChat.push(slug === undefined ? null : slug);",
            "  currentChatId = 'session-new'; _currentAgentId = "
            "(_agentsCache.find(a => a.slug === slug) || {}).id || 'a-default';",
            "  _pendingAgentSlug = null; _pendingAgentId = null; _pendingAgentPicked = false;",
            "  ws = {readyState: 1, close() {}};",
            "}",
            "async function openSession(id) { calls.openSession.push(id); ws = {readyState: 1, close() {}}; }",
            *[_slice(src, opener) for opener in _SLICES],
            # Read the hero BEFORE sending: it is what the reader is looking at
            # when they decide to hit send.
            "const shown = _selectedAgent();",
            "calls.shown = shown ? shown.slug : null;",
            "await ensureWsReady();",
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
