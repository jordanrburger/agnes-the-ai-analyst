from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_URL = (Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "js" / "chat_voice_refresh.js").as_uri()

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
import { createVoiceRefresh } from MODULE_URL;

const h = { chat: "s1", busy: false, refreshed: [] };
const refresh = createVoiceRefresh({
  currentChatId: () => h.chat,
  turnInFlight: () => h.busy,
  refresh: (id) => h.refreshed.push(id),
});
const ended = (id) => ({ chat_session_id: id, state: "ended" });
"""


def _run(body: str):
    script = HARNESS.replace("MODULE_URL", json.dumps(MODULE_URL)) + "\n" + body
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_finished_call_refreshes_the_open_chat_at_once():
    assert _run("refresh.onVoiceFrame(ended('s1')); console.log(JSON.stringify(h.refreshed));") == ["s1"]


def test_a_call_of_another_chat_or_a_running_call_does_not_refresh():
    out = _run(
        "refresh.onVoiceFrame(ended('other')); refresh.onVoiceFrame({chat_session_id: 's1', state: 'connected'});"
        "console.log(JSON.stringify(h.refreshed));"
    )
    assert out == []


def test_a_refresh_during_a_text_turn_runs_once_when_the_turn_ends():
    out = _run(
        "h.busy = true; refresh.onVoiceFrame(ended('s1'));"
        "const during = [...h.refreshed];"
        "h.busy = false; refresh.onTurnEnd(); refresh.onTurnEnd();"
        "console.log(JSON.stringify({ during, after: h.refreshed }));"
    )
    assert out == {"during": [], "after": ["s1"]}


def test_a_deferred_refresh_is_dropped_when_the_reader_moved_to_another_chat():
    out = _run(
        "h.busy = true; refresh.onVoiceFrame(ended('s1')); h.busy = false; h.chat = 's2'; refresh.onTurnEnd();"
        "console.log(JSON.stringify(h.refreshed));"
    )
    assert out == []
