"""An unknown slash command is the reader's next step, not a crash.

Typing `/a-skill-you-do-not-have` ended the turn with the danger palette and
"Agnes could not finish that answer. The engine reported: Unknown command:
/…" — which reads as Agnes breaking, offers nothing to do, and buries the one
thing that would fix it: the skill has to be in your Library (and installed)
before the sandbox has ever heard of it.

Mistyping a command is the single most ordinary way to get an error frame, and
it is entirely the reader's to fix. Same treatment as every other actionable
refusal in `chat_errors.js`: warn, not error, and a sentence naming the next
step.

Runs the SHIPPED module under node, like the rate-limit copy test beside it —
a guard that re-extracted the function body would keep passing after this
module stopped being the one the app loads.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_ERRORS_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat_errors.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


def _run_js(body: str):
    script = f"import * as M from {json.dumps(CHAT_ERRORS_JS.as_uri())};\n{body}\n"
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _copy(cases):
    return _run_js(f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(([k, m]) => M.chatErrorCopy(m, k))));")


def _tone(cases):
    return _run_js(f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(([k, m]) => M.chatErrorTone(m, k))));")


_UNKNOWN = [
    ["engine_error", "Unknown command: /poetic-cn-paragraph-by-zdenek-srotyr"],
    ["engine_error", "unknown command: /whatever"],
]


class TestUnknownCommandCopy:
    def test_it_names_the_command_it_did_not_know(self):
        said = _copy(_UNKNOWN)[0]
        assert "/poetic-cn-paragraph-by-zdenek-srotyr" in said, (
            "the reader has to know WHICH command, especially after a typo"
        )

    def test_it_points_at_the_library(self):
        for said in _copy(_UNKNOWN):
            assert "Library" in said, f"no next step offered: {said!r}"

    def test_it_does_not_read_as_agnes_breaking(self):
        for said in _copy(_UNKNOWN):
            assert "could not finish" not in said, f"still framed as a failure: {said!r}"
            assert "engine reported" not in said, f"still quoting the engine at the reader: {said!r}"

    def test_it_is_a_warning_not_a_fault(self):
        assert _tone(_UNKNOWN) == ["warn", "warn"]


class TestOtherEngineErrorsAreUntouched:
    """The split has to stay narrow — a real engine fault is still a fault."""

    def test_a_crash_is_still_an_error(self):
        assert _tone([["engine_error", "subprocess_crashed: signal 9"]]) == ["error"]

    def test_a_generic_engine_error_keeps_its_copy(self):
        said = _copy([["engine_error", "engine turn failed: boom"]])[0]
        assert "Library" not in said
