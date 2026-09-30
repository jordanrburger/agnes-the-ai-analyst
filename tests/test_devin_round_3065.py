"""Fixes from the first Devin review of #3065, pinned where they live."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_a_row_keeps_asking_while_the_server_count_says_so():
    """The page is handed at most a page of asking run ids per owner; the
    row's count is the server's. Dismissing every listed id of a schedule with
    more unseen runs than that must not clear the row, and reloads to list the
    rest."""
    js = (ROOT / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
    note = js[js.index("function noteRowDismissed(row, runId)") :]
    note = note[: note.index("\n  }\n")]
    assert "parseInt(row.dataset.attentionCount, 10) || before.length) - 1" in note
    assert "if (!remaining) {" in note and "row.dataset.attentionCount = String(left.length)" not in note
    dismiss = js[js.index("function dismissRow(row)") :]
    dismiss = dismiss[: dismiss.index("\n  }\n")]
    # Either the per-run path reloads for the unlisted rest, or (the
    # scheduled-agents UX follow-up) one server-side acknowledge clears the
    # whole schedule, listed or not.
    per_run = "window.location.reload()" in dismiss and "!askingIds(row).length" in dismiss
    whole = "acknowledgeAttention(row.dataset.scheduleId)" in dismiss
    assert per_run or whole


def test_the_chat_header_is_resynced_once_the_list_loads():
    js = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
    body = js[js.index("function _resyncOpenSessionMeta()") :]
    body = body[: body.index("\n}\n")]
    assert "if (meta.agent_id && !_currentAgentId) _currentAgentId = meta.agent_id;" in body
    assert body.count("_syncAgentIdentity();") == 1
