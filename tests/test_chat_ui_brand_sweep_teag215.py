"""TEAG-215 follow-up: the remainder of the chat-UI white-label sweep.

Two earlier efforts already routed most hardcoded "Agnes" mentions in the
chat UI through a brand seam — issue #2596 (page chrome/tour/greeting) and
commit 1b1afc0f5 (chat.js's own question card / outage notices / transcript
export). This file pins what was still left: five sentences in
`chat_errors.js`'s `SAY` map and inline branches, two notification titles in
`chat_session_status.js`, and two Dashboard suggestion descriptions in
`chat_dashboard.js`.

`chat_session_status.js` and `chat_dashboard.js` do not (and should not)
duplicate `chat_errors.js`'s own `window.AGNES_BRAND_SHORT` read — they reuse
its exported `BRAND` (`chat_dashboard.js`, an ES module) or take the value as
a parameter from a caller that has `window` (`chat_session_status.js`, a
classic non-module script — see that file's own docstring on why). This is
the SAME seam chat_errors.js's own `NO_ANSWER_STOP_WITH_ACTION` test
(`test_chat_no_answer_stop_copy.py::TestNoAnswerStopCopyIsWhiteLabelSafe`)
already pins; this file extends the sweep rather than inventing a third
mechanism.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js"
CHAT_ERRORS_JS = STATIC / "chat_errors.js"
CHAT_DASHBOARD_JS = STATIC / "chat_dashboard.js"
CHAT_SESSION_STATUS_JS = STATIC / "chat_session_status.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


def _run_js_with_brand(brand: str | None, script_body: str, *, extra_globals: str = "") -> list:
    """Dynamic-import `chat_errors.js` with `window.AGNES_BRAND_SHORT` set
    before the module body runs — same trick as
    test_chat_no_answer_stop_copy.py's `_run_js_with_brand`, generalized to
    take an arbitrary body so callers here can reach `SAY` directly."""
    window_literal = "{}" if brand is None else json.dumps({"AGNES_BRAND_SHORT": brand})
    script = (
        f"globalThis.window = {window_literal};\n"
        f"{extra_globals}\n"
        f"const M = await import({json.dumps(CHAT_ERRORS_JS.as_uri())});\n"
        f"{script_body}\n"
    )
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


class TestChatErrorsRemainingCopyIsWhiteLabelSafe:
    """The five sentences left in `SAY` and `chatErrorCopy`'s inline
    branches after the earlier no-answer-notice fix on this branch."""

    def test_say_map_sentences_use_the_configured_brand(self):
        out = _run_js_with_brand(
            "Acme",
            "process.stdout.write(JSON.stringify({"
            "  serverFault: M.SAY.serverFault,"
            "  viewAsReadOnly: M.SAY.viewAsReadOnly,"
            "  undeliveredSubmitPersisted: M.SAY.undeliveredSubmitPersisted,"
            "}));",
        )
        for value in out.values():
            assert "acme" in value.lower()
            assert "agnes" not in value.lower()

    def test_say_map_sentences_default_to_agnes_when_unconfigured(self):
        out = _run_js_with_brand(
            None,
            "process.stdout.write(JSON.stringify({"
            "  serverFault: M.SAY.serverFault,"
            "  viewAsReadOnly: M.SAY.viewAsReadOnly,"
            "  undeliveredSubmitPersisted: M.SAY.undeliveredSubmitPersisted,"
            "}));",
        )
        for value in out.values():
            assert "agnes" in value.lower()

    def test_chat_error_copy_branches_use_the_configured_brand(self):
        (not_configured, fallback) = _run_js_with_brand(
            "Acme",
            "process.stdout.write(JSON.stringify(["
            '  M.chatErrorCopy("", "not_configured"),'
            '  M.chatErrorCopy("something odd", "totally_unknown_kind"),'
            "]));",
        )
        assert "acme needs a chat engine" in not_configured.lower()
        assert "agnes" not in not_configured.lower()
        assert "acme could not finish that answer" in fallback.lower()
        assert "agnes" not in fallback.lower()

    def test_chat_error_copy_branches_default_to_agnes(self):
        (not_configured, fallback) = _run_js_with_brand(
            None,
            "process.stdout.write(JSON.stringify(["
            '  M.chatErrorCopy("", "not_configured"),'
            '  M.chatErrorCopy("something odd", "totally_unknown_kind"),'
            "]));",
        )
        assert "agnes needs a chat engine" in not_configured.lower()
        assert "agnes could not finish that answer" in fallback.lower()


class TestSessionStatusNotificationsAreWhiteLabelSafe:
    """`chat_session_status.js` cannot `import` (classic, non-module script
    — see its own header), so `notificationCopy`'s brand-awareness is
    exercised directly in test_chat_session_status_ui.py, which already runs
    the shipped pure region under node. This class only pins the shape of
    the fix at the source level: the call site actually reads the shared
    global rather than staying hardcoded."""

    def test_notify_reads_the_shared_brand_global(self):
        js = CHAT_SESSION_STATUS_JS.read_text()
        assert "notificationCopy(status, rowTitle(chatId), window.AGNES_BRAND_SHORT)" in js
        assert '"Agnes needs your input"' not in js


class TestDashboardZeroTaskDescriptionsAreWhiteLabelSafe:
    """The two Dashboard "nothing connected yet" suggestion descriptions —
    `chat_dashboard.js` is an ES module already in chat.js's import graph
    alongside `chat_errors.js`, so it imports `BRAND` directly rather than
    re-reading the window global."""

    def test_imports_the_shared_brand(self):
        js = CHAT_DASHBOARD_JS.read_text()
        assert 'import { BRAND } from "./chat_errors.js";' in js

    def test_admin_zero_descriptions_use_the_shared_brand_not_the_literal(self):
        js = CHAT_DASHBOARD_JS.read_text()
        assert "`What ${BRAND} needs, and in what order`" in js
        assert "`What ${BRAND} can answer once data is connected`" in js
        assert '"What Agnes needs, and in what order"' not in js
        assert '"What Agnes can answer once data is connected"' not in js
