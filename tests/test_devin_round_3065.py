"""Fixes from the first Devin review of #3065, pinned where they live."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _resync(current_agent_id: str | None) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
    body = js[js.index("function _resyncOpenSessionMeta()") :]
    body = body[: body.index("\n}\n")] + "\n}\n"
    script = (
        """
let currentChatId = "c1";
let _sessionHasTurns = false;
const _sessionsCache = [{ id: "c1", agent_id: "a1", subject: null, title: null }];
let syncs = 0;
function _syncSubjectLine() {}
function _syncArtifactStarterChips() {}
function _syncComposerForRun() {}
function setThreadTitle() {}
function _syncAgentIdentity() { syncs += 1; }
"""
        + f"let _currentAgentId = {json.dumps(current_agent_id)};\n"
        + body
        + """
_resyncOpenSessionMeta();
process.stdout.write(JSON.stringify({ agent: _currentAgentId, syncs }));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize(
    ("current_agent_id", "expected"),
    [
        pytest.param(None, {"agent": "a1", "syncs": 1}, id="unknown_agent_taken_from_row"),
        pytest.param("a0", {"agent": "a0", "syncs": 1}, id="known_agent_kept"),
    ],
)
def test_the_chat_header_is_resynced_once_the_list_loads(current_agent_id, expected):
    assert _resync(current_agent_id) == expected
