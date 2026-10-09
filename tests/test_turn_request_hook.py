from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.chat import turn_request_hook as hook

HOOK_FILE = Path(hook.__file__)


def _submit(tmp_path: Path, prompt: str, session_id: str = "s-1") -> None:
    hook.handle({"hook_event_name": "UserPromptSubmit", "session_id": session_id, "prompt": prompt}, tmp_path)


def _after_compact(tmp_path: Path, session_id: str = "s-1", source: str = "compact") -> str | None:
    return hook.handle({"hook_event_name": "SessionStart", "session_id": session_id, "source": source}, tmp_path)


def _context(output: str | None) -> str:
    assert output is not None
    payload = json.loads(output)
    assert payload["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    return payload["hookSpecificOutput"]["additionalContext"]


def test_the_request_comes_back_verbatim_after_a_compaction(tmp_path):
    request = '1. Pay the merchant.\n2. Call hackathon_start_service.\n3. Answer in this JSON shape: {"ok": true}'
    _submit(tmp_path, request)

    context = _context(_after_compact(tmp_path))

    assert request in context
    assert context.startswith(hook.PINNED_PREAMBLE)


def test_the_latest_request_wins(tmp_path):
    _submit(tmp_path, "first question")
    _submit(tmp_path, "second question")

    context = _context(_after_compact(tmp_path))

    assert "second question" in context
    assert "first question" not in context


def test_a_session_start_that_is_not_a_compaction_adds_nothing(tmp_path):
    _submit(tmp_path, "the request")

    assert _after_compact(tmp_path, source="startup") is None
    assert _after_compact(tmp_path, source="resume") is None


def test_sessions_do_not_see_each_others_requests(tmp_path):
    _submit(tmp_path, "chat one", session_id="one")

    assert _after_compact(tmp_path, session_id="two") is None


def test_nothing_recorded_means_nothing_added(tmp_path):
    assert _after_compact(tmp_path) is None
    _submit(tmp_path, "   ")
    assert _after_compact(tmp_path) is None


def test_a_long_request_is_cut_to_fit_the_hook_context_cap(tmp_path):
    _submit(tmp_path, "x" * 50_000)

    context = _context(_after_compact(tmp_path))

    assert len(context) < 10_000
    assert "cut to fit" in context


def test_a_hostile_session_id_cannot_leave_the_store_directory(tmp_path):
    path = hook.store_path("../../etc/passwd", tmp_path)

    assert path.parent == tmp_path
    assert "/" not in path.name.removeprefix("agnes-turn-request-")
    assert hook.store_path(None, tmp_path).name == "agnes-turn-request-session.txt"


def test_the_shipped_script_runs_standalone_and_never_fails_a_turn(tmp_path):
    env = {"TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def run(stdin: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(HOOK_FILE)],
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )

    submitted = run(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": "do the thing"}))
    assert submitted.returncode == 0
    assert submitted.stdout == ""

    compacted = run(json.dumps({"hook_event_name": "SessionStart", "session_id": "s", "source": "compact"}))
    assert compacted.returncode == 0
    assert "do the thing" in _context(compacted.stdout)

    garbage = run("not json")
    assert garbage.returncode == 0
    assert garbage.stdout == ""
