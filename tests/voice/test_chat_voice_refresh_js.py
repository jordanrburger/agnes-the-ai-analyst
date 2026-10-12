from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_URL = (Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "js" / "chat_voice_refresh.js").as_uri()

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
import { LIVE_NOTE_SELECTOR, createVoiceRefresh, refreshKeepingNotes } from MODULE_URL;

const tick = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };
const h = { chat: "s1", busy: false, refreshed: [], results: [] };
const refresh = createVoiceRefresh({
  currentChatId: () => h.chat,
  turnInFlight: () => h.busy,
  refresh: async (id) => {
    h.refreshed.push(id);
    return h.results.length ? h.results.shift() : { ok: true };
  },
});
const ended = (id) => ({ chat_session_id: id, state: "ended" });
"""


def _run(body: str):
    script = HARNESS.replace("MODULE_URL", json.dumps(MODULE_URL)) + "\n(async () => {\n" + body + "\n})();"
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_finished_call_refreshes_the_open_chat_at_once():
    out = _run("refresh.onVoiceFrame(ended('s1')); await tick(); console.log(JSON.stringify(h.refreshed));")
    assert out == ["s1"]


def test_a_call_of_another_chat_or_a_running_call_does_not_refresh():
    out = _run(
        "refresh.onVoiceFrame(ended('other')); refresh.onVoiceFrame({chat_session_id: 's1', state: 'connected'});"
        "await tick(); console.log(JSON.stringify(h.refreshed));"
    )
    assert out == []


def test_a_refresh_during_a_text_turn_runs_once_when_the_turn_ends():
    out = _run(
        "h.busy = true; refresh.onVoiceFrame(ended('s1'));"
        "const during = [...h.refreshed];"
        "h.busy = false; refresh.onTurnEnd(); await tick(); refresh.onTurnEnd(); await tick();"
        "console.log(JSON.stringify({ during, after: h.refreshed, pending: refresh.isPending() }));"
    )
    assert out == {"during": [], "after": ["s1"], "pending": False}


def test_a_refresh_invalidated_by_a_new_turn_is_retried_after_that_turn():
    out = _run(
        "h.results.push({ ok: false, error: 'a turn started while the history was loading' });"
        "h.busy = true; refresh.onVoiceFrame(ended('s1')); h.busy = false; refresh.onTurnEnd(); await tick();"
        "const afterFirst = [...h.refreshed, refresh.isPending()];"
        "h.busy = true; h.busy = false; refresh.onTurnEnd(); await tick();"
        "console.log(JSON.stringify({ afterFirst, after: h.refreshed, pending: refresh.isPending() }));"
    )
    assert out == {"afterFirst": ["s1", True], "after": ["s1", "s1"], "pending": False}


def test_a_deferred_refresh_is_dropped_when_the_reader_moved_to_another_chat():
    out = _run(
        "h.busy = true; refresh.onVoiceFrame(ended('s1')); h.busy = false; h.chat = 's2'; refresh.onTurnEnd();"
        "await tick(); console.log(JSON.stringify(h.refreshed));"
    )
    assert out == []


def test_local_notes_survive_a_history_redraw():
    out = _run(
        """
const note = { id: "failure-note" };
const container = {
  children: [note],
  querySelectorAll: () => [...container.children],
  appendChild(n) { container.children.push(n); },
};
const reconcile = async () => { container.children = []; return { ok: true, count: 3 }; };
await refreshKeepingNotes({ container, selector: ".n", reconcile, chatId: "s1" });
const untouched = { children: [note], querySelectorAll: () => [note], appendChild(n) { this.children.push(n); } };
await refreshKeepingNotes({
  container: untouched, selector: ".n", reconcile: async () => ({ ok: true, unchanged: true }), chatId: "s1"
});
console.log(JSON.stringify({ redrawn: container.children.map((n) => n.id), untouched: untouched.children.length }));
"""
    )
    assert out == {"redrawn": ["failure-note"], "untouched": 1}


def test_a_history_note_appears_once_and_a_live_failure_note_survives():
    out = _run(
        """
const live = { id: "live-failure", live: true };
const interrupted = { id: "interrupted-from-history", live: false };
const container = {
  children: [interrupted, live],
  querySelectorAll: (selector) => {
    if (selector !== LIVE_NOTE_SELECTOR) return [];
    return container.children.filter((n) => n.live);
  },
  appendChild(n) { container.children.push(n); },
};
const reconcile = async () => {
  container.children = [{ id: "interrupted-from-history", live: false }];
  return { ok: true, count: 3 };
};
await refreshKeepingNotes({ container, selector: LIVE_NOTE_SELECTOR, reconcile, chatId: "s1" });
console.log(JSON.stringify(container.children.map((n) => n.id)));
"""
    )
    assert out == ["interrupted-from-history", "live-failure"]
