"""A write refused by read-only view-as is not a missing chat grant.

An admin viewing Agnes as a colleague (`app/auth/view_as.py`) typed a message
on `/chat` and read: "You do not have access to chat — ask an administrator to
grant it." The colleague had the grant all along — their own conversations
were listed in the rail — and the admin went looking for a group grant that
was never the problem.

What actually answered was `app.middleware.view_as_readonly`, which refuses
every non-GET request while a view-as ticket is active with
``403 {"error": "view_as_read_only", "detail": "<sentence>"}``. The chat
client read every 403 as "no grant": `chat.js::api()` derived `err.code` from
``body.detail`` only (a string detail became the code, so the machine code
in ``body.error`` was dropped on the floor), `handleExpiredSession` had one
sentence for the whole status, and `chat_errors.js::refusalCopy` — the copy
every other surface uses for an upload or a row action — said the same.

These tests run the shipped code under node: `chat_errors.js` is imported as
the module it is, and the two `chat.js` functions are sliced out of the file
verbatim (same contract style as test_chat_reconnect_lifecycle.py).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js"
CHAT_JS = _JS / "chat.js"
CHAT_ERRORS_JS = _JS / "chat_errors.js"

#: What the middleware actually sends (app/middleware/view_as_readonly.py).
VIEW_AS_BODY = {
    "error": "view_as_read_only",
    "detail": (
        "This browser session is viewing Agnes as another user. View-as is read-only — exit it to make changes."
    ),
}


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the client-copy test needs a runtime")
    return node


def _run_module(body: str):
    script = f"import * as M from {json.dumps(CHAT_ERRORS_JS.as_uri())};\n{body}\n"
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _run_script(script: str):
    out = subprocess.run([_node(), "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def _slice(src: str, start_marker: str) -> str:
    """A top-level function of chat.js, verbatim, up to its closing brace."""
    start = src.index(start_marker)
    end = src.index("\n}\n", start) + len("\n}\n")
    return src[start:end]


# ---------------------------------------------------------------------------
# chat_errors.js — the sentence every surface shares
# ---------------------------------------------------------------------------


class TestRefusalCopyTellsViewAsApartFromAMissingGrant:
    def test_a_view_as_403_gets_the_read_only_sentence(self):
        out = _run_module(
            "process.stdout.write(JSON.stringify(["
            '  M.refusalCopy({ status: 403, code: "view_as_read_only", hint: "x" }, "fallback"),'
            "  M.SAY.viewAsReadOnly,"
            "]));"
        )
        assert out[0] == out[1]
        # The sentence names the mode and the way out — that is the whole
        # point of telling the two 403s apart.
        assert "view-as" in out[0].lower()
        assert "read-only" in out[0].lower()

    def test_an_ordinary_403_still_says_no_access(self):
        out = _run_module(
            "process.stdout.write(JSON.stringify(["
            '  M.refusalCopy({ status: 403, hint: "Forbidden" }, "fallback"),'
            "  M.SAY.noAccess,"
            "]));"
        )
        assert out[0] == out[1]

    def test_request_error_copy_reads_the_top_level_error_code(self):
        """`requestErrorCopy` takes a Response; the middleware's body carries
        the code at the top level, beside a string `detail`."""
        out = _run_module(
            f"const res = {{ status: 403, json: async () => ({json.dumps(VIEW_AS_BODY)}) }};\n"
            "process.stdout.write(JSON.stringify(["
            '  await M.requestErrorCopy(res, "fallback"),'
            "  M.SAY.viewAsReadOnly,"
            "]));"
        )
        assert out[0] == out[1]


# ---------------------------------------------------------------------------
# chat.js::api() — the parse every catch in chat.js depends on
# ---------------------------------------------------------------------------


def _api_error_for(body, status: int = 403) -> dict:
    src = CHAT_JS.read_text(encoding="utf-8")
    fn = _slice(src, "async function api(path, init = {}) {")
    script = f"""
const fetch = async () => ({{
  ok: false, status: {status}, statusText: "Forbidden",
  headers: {{ get: () => null }},
  json: async () => ({json.dumps(body)}),
}});
const _snapshots = {{ noteResponseIdent() {{}}, clear() {{}}, drop() {{}} }};
{fn}
(async () => {{
  try {{ await api("/api/chat/sessions", {{ method: "POST" }}); }}
  catch (err) {{
    process.stdout.write(JSON.stringify({{ status: err.status, code: err.code, detail: err.detail, message: err.message }}));
  }}
}})();
"""
    return _run_script(script)




# ---------------------------------------------------------------------------
# chat.js::handleExpiredSession — the status pill on the send path
# ---------------------------------------------------------------------------


def _handle(err: dict) -> dict:
    src = CHAT_JS.read_text(encoding="utf-8")
    fn = _slice(src, "function handleExpiredSession(err) {")
    script = f"""
const _snapshots = {{ noteResponseIdent() {{}}, clear() {{}}, drop() {{}} }};
const statuses = [];
const setStatus = (text, kind) => statuses.push({{ text, kind }});
const location = {{ pathname: "/chat", search: "", hash: "", href: "" }};
const timers = [];
const setTimeout = (fn, delay) => {{ timers.push(delay); return timers.length; }};
// The shared vocabulary, as chat.js imports it from chat_errors.js. A
// sentinel, so the assertion proves the pill reads the SHARED sentence and
// not a second wording of its own.
const SAY = {{ viewAsReadOnly: "VIEW_AS_SENTINEL", noAccess: "NO_ACCESS_SENTINEL" }};
{fn}
const handled = handleExpiredSession({json.dumps(err)});
process.stdout.write(JSON.stringify({{ handled, statuses, timers }}));
"""
    return _run_script(script)


