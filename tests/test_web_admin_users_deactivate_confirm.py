"""TCRD-347 item 12: the user-list Active checkbox deactivated a human user
with no confirmation — unlike the detail page's own checkbox and the same
list's service-account toggle, which both confirm through `confirmModal`.

This executes `toggleActive` under node (same pattern as
``test_web_admin_users_error_feedback.py``'s `errorText` harness) against a
stubbed `confirmModal`/`fetch`, so it proves the confirm-then-toggle FLOW —
not just that `confirmModal` appears somewhere in the source.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _ROOT / "app" / "web" / "templates" / "admin_users.html"


def _extract_function(name: str) -> str:
    src = _TEMPLATE.read_text(encoding="utf-8")
    m = re.search(rf"^async function {re.escape(name)}\(", src, re.MULTILINE)
    assert m, f"{name} declaration not found"
    j = src.index("{", m.start())
    depth, started = 0, False
    while j < len(src):
        if src[j] == "{":
            depth += 1
            started = True
        elif src[j] == "}":
            depth -= 1
            if started and depth == 0:
                j += 1
                break
        j += 1
    return src[m.start() : j]


def _run(confirm_result: bool):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    fn = _extract_function("toggleActive")
    script = f"""
const calls = {{ confirmModal: [], fetch: [], toast: [], loadUsers: 0 }};
const API = "/api/admin/users";
function confirmModal(text) {{ calls.confirmModal.push(text); return Promise.resolve({json.dumps(confirm_result)}); }}
function fetch(url, opts) {{ calls.fetch.push({{ url, opts }}); return Promise.resolve({{ ok: true, json: () => Promise.resolve({{}}) }}); }}
function toast(msg, kind) {{ calls.toast.push([msg, kind]); }}
function loadUsers() {{ calls.loadUsers += 1; }}
async function errorText(r) {{ return "error"; }}
{fn}
const checkbox = {{ checked: false }};
toggleActive("u1", false, checkbox, "person@example.com").then(() => {{
  console.log(JSON.stringify({{ calls, checkboxChecked: checkbox.checked }}));
}});
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_deactivating_asks_for_confirmation_naming_the_user():
    result = _run(confirm_result=True)
    assert len(result["calls"]["confirmModal"]) == 1
    assert "person@example.com" in result["calls"]["confirmModal"][0]


def test_confirming_proceeds_to_deactivate():
    result = _run(confirm_result=True)
    assert len(result["calls"]["fetch"]) == 1
    assert result["calls"]["fetch"][0]["url"].endswith("/u1/deactivate")


def test_cancelling_never_calls_the_api_and_reverts_the_checkbox():
    result = _run(confirm_result=False)
    assert result["calls"]["fetch"] == []
    assert result["checkboxChecked"] is True
