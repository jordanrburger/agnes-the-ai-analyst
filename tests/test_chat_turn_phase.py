"""The phase label on the chat page's thinking placeholder.

Runs the shipped `turn_phase.js` module under node, like the `chat_errors.js`
copy tests, so the guard cannot keep passing against a re-extracted copy.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TURN_PHASE_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "turn_phase.js"
CHAT_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat.js"


def _run_js(body: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = f"import * as M from {json.dumps(TURN_PHASE_JS.as_uri())};\n{body}\n"
    out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _labels(phases: list) -> list[str]:
    return _run_js(f"process.stdout.write(JSON.stringify({json.dumps(phases)}.map(M.turnPhaseLabel)));")


def test_each_kind_has_its_label():
    assert _labels(
        [
            {"type": "status", "kind": "starting"},
            {"type": "status", "kind": "thinking"},
            {"type": "status", "kind": "tool_input", "tool": "catalog"},
        ]
    ) == ["Getting the agent ready…", "", "Preparing catalog…"]


def test_a_tool_input_label_names_the_bare_tool():
    assert _labels([{"type": "status", "kind": "tool_input", "tool": "mcp__host__query"}]) == ["Preparing query…"]


def test_no_phase_and_an_unknown_kind_show_dots_only():
    assert _labels([None, {"type": "status", "kind": "some_future_kind"}]) == ["", ""]


def test_a_status_frame_sets_the_phase_and_turn_activity_ends_it():
    result = _run_js(
        """
        const starting = {type: "status", kind: "starting"};
        const tool = {type: "status", kind: "tool_input", tool: "query"};
        let p = null;
        const seen = [];
        for (const f of [starting, {type: "session_renamed"}, tool, {type: "token"}]) {
          p = M.nextTurnPhase(p, f);
          seen.push(p && p.kind);
        }
        const ended = [...M.ENDS_PHASE].map((t) => M.nextTurnPhase(tool, {type: t}));
        process.stdout.write(JSON.stringify({seen, ended}));
        """
    )
    assert result["seen"] == ["starting", "starting", "tool_input", None]
    assert result["ended"] == [None] * 7


def test_the_phase_ends_on_every_turn_activity_frame():
    assert set(_run_js("process.stdout.write(JSON.stringify([...M.ENDS_PHASE]));")) == {
        "token",
        "tool_call",
        "tool_result",
        "assistant_message",
        "done",
        "cancelled",
        "error",
    }


def test_chat_derives_the_phase_once_in_the_handle_frame_tail():
    js = CHAT_JS.read_text(encoding="utf-8")
    body = js[js.index("function handleFrame(frame)") :]
    body = body[: body.index("\n}\n") + 3]
    switch_body = body[body.index("switch (frame.type)") : body.rindex("  }")]
    tail = body[body.rindex("  }") :]
    assert "_turnPhase = nextTurnPhase(_turnPhase, frame);" in tail
    assert tail.index("_turnPhase = nextTurnPhase") < tail.index("syncActivityIndicator();")
    assert "_turnPhase =" not in switch_body
    assert 'case "status":' in switch_body
    assert switch_body.index('case "status":') > switch_body.index('case "token":')
