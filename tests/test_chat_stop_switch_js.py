from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _slice(js: str, start: str, end: str) -> str:
    begin = js.index(start)
    return js[begin : js.index(end, begin)]


def _run(script: str) -> dict:
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


STOP_HARNESS = """
"use strict";
const makeSocket = (name) => ({ name, sent: [], send(message) { this.sent.push(message); } });
let ws = makeSocket("A");
let currentChatId = "A";
const setStatus = () => {};
let release;
const _resolveDurable = () => new Promise((resolve) => { release = resolve; });
"""


def _stop_block() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    return _slice(js, "let _stopGeneration = 0;", "// ---------- Sidebar mini-mode")


def test_a_non_durable_stop_is_sent_only_to_the_conversation_that_was_clicked() -> None:
    script = (
        STOP_HARNESS
        + _stop_block()
        + """
(async () => {
  const first = ws;
  const clicked = requestStop();
  const second = makeSocket("B");
  ws = second;
  currentChatId = "B";
  release(false);
  await clicked;

  ws = first;
  currentChatId = "A";
  const control = requestStop();
  release(false);
  await control;
  console.log(JSON.stringify({ first: first.sent.length, second: second.sent.length }));
})();
"""
    )
    assert _run(script) == {"first": 1, "second": 0}


def test_the_done_frame_settles_the_turn_so_the_next_message_is_not_blocked() -> None:
    js = CHAT_JS.read_text(encoding="utf-8")
    block = _slice(js, '    case "done":', "      break;")
    script = (
        """
"use strict";
let _turnInFlight = true;
const calls = [];
const setTurnInFlight = (value) => { _turnInFlight = value; calls.push(value); };
const _resetStreamingState = () => {};
const _resetTurnUserNotes = () => {};
const _journeyEndAfterPaint = () => {};
const onboardingNoteTurnEnded = () => {};
const _collapseFinishedToolCalls = () => {};
const _sidebarRows = () => [];
const loadSidebar = () => Promise.resolve();
let currentChatId = "A";
let ws = null;
const document = { dispatchEvent() {} };
class CustomEvent {}
function handle(frame) {
  switch (frame.type) {
"""
        + block
        + """
      break;
  }
}
handle({ type: "done", completion: "unverified" });
console.log(JSON.stringify({ inFlight: _turnInFlight, calls }));
"""
    )
    assert _run(script) == {"inFlight": False, "calls": [False]}


STATUS_MODULE = CHAT_JS.parent / "chat_turn_status.js"


def _durable_stop_script(status: dict) -> str:
    return (
        f"""
const {{ stopTargetIds, stopTargetsFromStatus, stopEntryFromDecision, createStopLine }} = await import({json.dumps(STATUS_MODULE.as_uri())});
const makeSocket = (name) => ({{ name, sent: [], send(message) {{ this.sent.push(message); }} }});
let ws = makeSocket("A");
let currentChatId = "A";
const setStatus = () => {{}};
const STOP_COPY = {{ unknown: "unknown" }};
const _resolveDurable = async () => true;
const _turnWatcher = {{ trackedIds: () => [] }};
const _turnInFlight = true;
const currentAssistantArticle = null;
const api = async () => ({json.dumps(status)});
const _stopLine = () => createStopLine();
const _noteStopTurns = () => {{}};
const _pollStopConfirmation = () => {{}};
const handleExpiredSession = () => {{}};
"""
        + _stop_block()
        + """
await requestStop();
console.log(JSON.stringify({ sent: ws.sent.length }));
"""
    )


def _run_module(script: str) -> dict:
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_a_running_conversation_the_server_does_not_track_still_gets_the_socket_cancel() -> None:
    assert _run_module(_durable_stop_script({"state": "running", "durable": True, "turns": []})) == {"sent": 1}


def test_an_idle_or_fully_tracked_conversation_with_nothing_to_stop_sends_no_cancel() -> None:
    idle = _durable_stop_script({"state": "idle", "durable": True, "turns": []})
    tracked_but_finished = _durable_stop_script(
        {"state": "running", "durable": True, "turns": [{"turn_id": "t0", "state": "completed", "exec_state": "ended"}]}
    )
    assert _run_module(idle) == {"sent": 0}
    assert _run_module(tracked_but_finished) == {"sent": 0}
