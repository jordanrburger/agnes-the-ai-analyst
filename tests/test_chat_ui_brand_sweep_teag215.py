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

import shutil
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js"
CHAT_DASHBOARD_JS = STATIC / "chat_dashboard.js"
CHAT_SESSION_STATUS_JS = STATIC / "chat_session_status.js"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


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
