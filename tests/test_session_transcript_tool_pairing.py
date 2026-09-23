"""The session-transcript viewer must be readable by the person on call.

Reported against a live instance, in two rounds.

First: the detail header's "Tool calls" number disagreed with the tool cards
in the transcript below it (the summary row's pre-v10 ``tool_calls`` excluded
MCP/subagent calls), and a ``tool_result`` card was labeled only by its opaque
``toolu_…`` id, so there was no way to tell which call produced which output.
Fixed by serving exact per-file ``counts`` and resolving each result's
``tool_name`` server-side — both pinned below and unchanged since.

Then, from the person who reads this page: a call and its result still
rendered as two separate cards, often pushed apart by unrelated events (a
turn with parallel tool calls emits every call before any result), and there
was no way to hide tool activity and just read the conversation.

Where each half lives: the server keeps serving a FLAT chronological event
list — that is the record, it is what ``counts`` is computed from, and it is
what any other consumer reads — while the template groups a call with its
result into one card and filters the view. Grouping is presentation; the
record does not change shape to suit it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app, admin_user):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    # The session viewer reads SESSION_DATA_DIR, not DATA_DIR — same override
    # tests/test_session_detail_tokens.py uses.
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    return {"client": seeded_app["client"], "admin": admin_user}


def _write_session(tmp_path, username="analyst1", fname="tools.jsonl"):
    """One plain Bash call (ok) + one MCP call (failed) + one slash command."""
    sdir = tmp_path / "user_sessions" / username
    sdir.mkdir(parents=True, exist_ok=True)
    turns = [
        {
            "type": "user",
            "timestamp": "2026-08-28T10:00:00Z",
            "uuid": "u1",
            "message": {"role": "user", "content": "<command-name>/compact</command-name>"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-08-28T10:00:05Z",
            "uuid": "a1",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "tu_bash", "name": "Bash", "input": {"command": "ls"}}],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-08-28T10:00:06Z",
            "uuid": "u2",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_bash",
                        "is_error": False,
                        "content": [{"type": "text", "text": "file.txt"}],
                    }
                ],
            },
        },
        {
            "type": "assistant",
            "timestamp": "2026-08-28T10:00:10Z",
            "uuid": "a2",
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_mcp",
                        "name": "mcp__agnes__query",
                        "input": {"sql": "SELECT 1"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-08-28T10:00:11Z",
            "uuid": "u3",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_mcp",
                        "is_error": True,
                        "content": [{"type": "text", "text": "boom"}],
                    }
                ],
            },
        },
    ]
    (sdir / fname).write_text("\n".join(json.dumps(t) for t in turns) + "\n", encoding="utf-8")
    return f"{username}/{fname}"


class TestTranscriptCounts:
    def test_counts_include_every_tool_call_kind(self, client, tmp_path):
        """An MCP call is a tool call. The header number must match the tool
        cards an operator can count in the transcript below it."""
        _write_session(tmp_path)
        resp = client["client"].get(
            "/api/admin/sessions/analyst1/tools.jsonl/transcript",
            headers=client["admin"],
        )
        assert resp.status_code == 200, resp.text
        counts = resp.json().get("counts")
        # mcp_calls is the MCP slice of tool_calls (breakdown, not sibling).
        assert counts == {"tool_calls": 2, "tool_errors": 1, "mcp_calls": 1}

    def test_counts_present_even_without_summary_row(self, client, tmp_path):
        """The counts come from the file, not the UsageProcessor — a fresh
        upload (no summary row yet) still gets exact numbers."""
        _write_session(tmp_path, fname="fresh.jsonl")
        resp = client["client"].get(
            "/api/admin/sessions/analyst1/fresh.jsonl/transcript",
            headers=client["admin"],
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body.get("summary") == {}
        assert body["counts"]["tool_calls"] == 2


class TestToolResultCarriesToolName:
    def test_result_events_are_labeled_by_tool(self, client, tmp_path):
        _write_session(tmp_path)
        resp = client["client"].get(
            "/api/admin/sessions/analyst1/tools.jsonl/transcript",
            headers=client["admin"],
        )
        assert resp.status_code == 200, resp.text
        results = [e for e in resp.json()["events"] if e["kind"] == "tool_result"]
        assert [r["tool_name"] for r in results] == ["Bash", "mcp__agnes__query"]
        # The pairing key itself still rides along for the UI's jump links.
        assert [r["tool_use_id"] for r in results] == ["tu_bash", "tu_mcp"]

    def test_orphan_result_gets_no_invented_name(self, client, tmp_path):
        """A result whose call is missing from the file (truncated JSONL)
        must be labeled honestly — null, falling back to the id in the UI."""
        sdir = tmp_path / "user_sessions" / "analyst1"
        sdir.mkdir(parents=True, exist_ok=True)
        turns = [
            {
                "type": "user",
                "timestamp": "2026-08-28T10:00:00Z",
                "uuid": "u1",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tu_gone",
                            "is_error": False,
                            "content": "late output",
                        }
                    ],
                },
            }
        ]
        (sdir / "orphan.jsonl").write_text("\n".join(json.dumps(t) for t in turns) + "\n", encoding="utf-8")
        resp = client["client"].get(
            "/api/admin/sessions/analyst1/orphan.jsonl/transcript",
            headers=client["admin"],
        )
        assert resp.status_code == 200, resp.text
        results = [e for e in resp.json()["events"] if e["kind"] == "tool_result"]
        assert results[0]["tool_name"] is None



class TestInterruptedCallSurvives:
    def test_unanswered_tool_use_is_still_an_event(self, client, tmp_path):
        """A session killed mid-call leaves a ``tool_use`` with no
        ``tool_result``. That call is the most interesting event in the file
        — it is what the session died doing — so it must reach the UI, which
        pairs call with result and would otherwise have nothing to render."""
        sdir = tmp_path / "user_sessions" / "analyst1"
        sdir.mkdir(parents=True, exist_ok=True)
        turns = [
            {
                "type": "assistant",
                "timestamp": "2026-08-28T10:00:05Z",
                "uuid": "a1",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "id": "tu_hung", "name": "Bash", "input": {"command": "sleep 900"}}
                    ],
                },
            }
        ]
        (sdir / "interrupted.jsonl").write_text("\n".join(json.dumps(t) for t in turns) + "\n", encoding="utf-8")
        resp = client["client"].get(
            "/api/admin/sessions/analyst1/interrupted.jsonl/transcript",
            headers=client["admin"],
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        uses = [e for e in body["events"] if e["kind"] == "tool_use"]
        assert [u["tool_use_id"] for u in uses] == ["tu_hung"]
        assert not [e for e in body["events"] if e["kind"] == "tool_result"]
        # The header must still call it a tool call — a call that never
        # returned is a call, and counting it as 0 would hide the hang.
        assert body["counts"]["tool_calls"] == 1


class TestDetailPagePairsCallsWithResults:
    """The viewer's two readability contracts.

    Pairing is done in the TEMPLATE, not in ``_render_transcript``: the
    ``events`` payload stays a flat chronological record (which is what
    ``counts`` is computed from, and what any other consumer reads), while
    how that record is GROUPED on screen is the view's business. So these
    are template assertions by design, backed by the server-side event
    tests above.
    """

    @staticmethod
    def _template() -> str:
        return Path("app/web/templates/admin_session_detail.html").read_text(encoding="utf-8")

    def test_call_and_result_render_as_one_card(self):
        """Complaint 1: a call and its output rendered as two cards, often
        separated by unrelated events (parallel tool calls put every call
        before every result). One card, call on top, output beneath."""
        t = self._template()
        assert "buildCards" in t, "the page must group events into cards rather than render one card per event"
        assert "consumed" in t, "a result merged into its call must not also render as its own card"
        assert "data-tuid" in t or "dataset.tuid" in t, (
            "cards must be keyed by tool_use_id so several calls to the same tool stay distinguishable"
        )

    def test_unanswered_call_stays_visible(self):
        """An interrupted session's dangling call must not vanish into the
        pairing — it is the evidence of what the session died doing."""
        t = self._template()
        assert "No result" in t, (
            "a tool_use with no tool_result must render with an explicit no-result state, not silently"
        )

    def test_orphan_result_stays_visible(self):
        """The mirror case (truncated JSONL: a result whose call is absent)
        must render standalone rather than being dropped for lack of a call."""
        t = self._template()
        assert "Call not in this transcript" in t, (
            "a tool_result with no tool_use must render standalone with an explicit missing-call state"
        )

    def test_merged_card_keeps_the_duration(self):
        t = self._template()
        assert "td-duration" in t, "paired calls must show the measured call-to-result duration"
        assert "delta > 0" in t, "an unmeasurable duration must be omitted, never rendered as a zero"

    def test_permalinks_survive_the_merge(self):
        """``#ev-N`` is indexed by position in the flat event list. Merging
        removes the result's own card, so a previously-shared link to a
        result index must resolve onto the merged card instead of 404ing
        into nothing."""
        t = self._template()
        assert "cardByIdx" in t, (
            "every event index — including one whose result was merged away — must map to a rendered card"
        )
        assert "#ev-" in t and "hashchange" in t, (
            "event cards must stay deep-linkable (#ev-N) on load and on in-page clicks"
        )

    def test_filter_has_three_states_and_lives_in_the_url(self):
        """Complaint 2: no way to read the conversation without the tools."""
        t = self._template()
        for view in ("all", "conversation", "tools"):
            assert f"'{view}'" in t or f'"{view}"' in t, f"the filter must offer the {view} view"
        assert "fbar-seg" in t, "the filter must use the shared segmented control, not a bespoke one"
        assert "filter_toolbar.css" in t, "the shared segmented control needs its stylesheet"
        assert "view" in t and "replaceState" in t, (
            "the active view must ride in the URL so a filtered link is shareable"
        )

    def test_a_filtered_view_admits_what_it_hides(self):
        """House rule: a filtered view that does not say it is filtered is a
        defect. The segment counts alone are not enough — a reader who
        lands on a deep link never looks at the control."""
        t = self._template()
        assert "td-filter-note" in t, "an active filter must render a visible notice"
        assert "hidden." in t, "the notice must say what is being hidden"
        assert "whole session" in t, (
            "the header's tool/error counts are session totals; under a filter the notice must say so "
            "rather than let them read as a count of what is on screen"
        )

    def test_a_filter_never_strands_the_reader(self):
        """Two ways a hidden card could be navigated to: the Next error
        button while tools are hidden, and a deep link whose target this
        view hides. Both must reveal the card, not scroll to nothing."""
        t = self._template()
        assert "isHidden" in t, "the page must know whether the current view hides a given card"
        assert "revealCard" in t, (
            "navigating to a card the current view hides must switch the view, not fail silently"
        )

    def test_header_counts_still_come_from_the_payload(self):
        """Unchanged by this work, and worth keeping pinned: the header's
        numbers are the server's exact per-file counts."""
        t = self._template()
        assert "renderMeta(d.summary, d.tokens, d.counts)" in t
        assert "MCP)" in t, "the Tool calls line must break out the MCP slice when present"
        assert "/admin/activity?user_id=" in t, (
            "the header must link into the activity timeline for the session's user"
        )
