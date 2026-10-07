from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.api.mcp_builder import _SLOTS

MCP_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "components" / "mcp_builder.js"


def _fn(src: str, name: str) -> str:
    match = re.search(r"  function " + name + r"\([^)]*\) \{.*?\n  \}", src, re.DOTALL)
    assert match, f"{name}() is gone from mcp_builder.js"
    return match.group(0)


def _run(draft: dict, expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = MCP_JS.read_text(encoding="utf-8")
    fns = "\n".join(
        _fn(src, n) for n in ("signsInPerUser", "sourceScope", "chooseSegment", "canSave", "saveBlocker", "localSlots")
    )
    base = {
        "name": "notion",
        "transport": "http",
        "url": "https://mcp.example.com/mcp",
        "command": "",
        "args": [],
        "auth_method": "",
        "auth_secret_env": "",
        "scope": "shared",
        "auth_decided": True,
        "introspected": False,
        "tools": [],
    }
    script = f"""
      var draft = {json.dumps({**base, **draft})};
      function nameOk(v) {{ return /^[A-Za-z][A-Za-z0-9_]*$/.test(String(v || '').trim()); }}
      function toIdentifier(v) {{ return v; }}
      {fns}
      process.stdout.write(JSON.stringify({expr}));
    """
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_an_oauth_source_can_be_registered_without_a_check():
    assert _run({"auth_method": "oauth"}, "canSave()") is True
    assert _run({"auth_method": "oauth"}, "saveBlocker()") == ""


def test_a_source_without_oauth_still_needs_the_check():
    assert _run({"auth_method": ""}, "canSave()") is False
    assert _run({"auth_method": "bearer", "auth_secret_env": "ACME_TOKEN"}, "canSave()") is False
    assert "Check the connection first" in _run({}, "saveBlocker()")


def test_an_oauth_source_over_stdio_is_refused_with_a_reason():
    draft = {"auth_method": "oauth", "transport": "stdio", "command": "npx server", "url": ""}
    assert _run(draft, "canSave()") is False
    assert "HTTP or SSE" in _run(draft, "saveBlocker()")


def test_an_oauth_source_is_sent_per_user():
    assert _run({"auth_method": "oauth", "scope": "shared"}, "sourceScope()") == "per_user"
    assert _run({"auth_method": "", "scope": "shared"}, "sourceScope()") == "shared"
    src = MCP_JS.read_text(encoding="utf-8")
    assert "scope: draft.scope" not in _fn(src, "save"), "save() sends the draft's scope, not the source's"
    assert "scope: draft.scope" not in _fn(src, "saveEdit"), "saveEdit() sends the draft's scope, not the source's"


def test_the_tools_slot_settles_for_oauth_on_both_sides():
    page = _run({"auth_method": "oauth"}, "localSlots().filter(function (s) { return s.key === 'tools'; })[0].known")
    server = next(s for s in _SLOTS if s.key == "tools").known({"auth_method": "oauth"})
    assert page is True and server is True
    assert next(s for s in _SLOTS if s.key == "tools").known({"auth_method": ""}) is False


def test_an_oauth_source_without_tools_is_not_granted():
    save = _fn(MCP_JS.read_text(encoding="utf-8"), "save")
    assert "if (signsInPerUser() && !enabledTools().length) return null;" in save, (
        "save() grants groups on an OAuth source with no tools, which the grants endpoint refuses"
    )


def test_changing_the_auth_method_clears_the_checked_tools():
    checked = {"introspected": True, "tools": [{"name": "search"}]}
    after = _run(
        checked, "(chooseSegment('auth_method', 'oauth'), [draft.introspected, draft.tools, draft.auth_method])"
    )
    assert after == [False, [], "oauth"]


def test_choosing_the_same_auth_method_keeps_the_checked_tools():
    checked = {"auth_method": "bearer", "introspected": True, "tools": [{"name": "search"}]}
    after = _run(checked, "(chooseSegment('auth_method', 'bearer'), [draft.introspected, draft.tools])")
    assert after == [True, [{"name": "search"}]]
