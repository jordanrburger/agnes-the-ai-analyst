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


def _calls(draft: dict, editing: dict | None, expr: str, fail: str = "") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = MCP_JS.read_text(encoding="utf-8")
    fns = "\n".join(
        _fn(src, n)
        for n in (
            "signsInPerUser",
            "sourcePath",
            "setMemberAccess",
            "saveMemberAccess",
            "clientStillHeld",
            "needsSignIn",
            "signInUrl",
            "readyForSignIn",
            "leaveTo",
        )
    )
    base = {"auth_method": "oauth", "introspected": False, "tools": [], "groups": []}
    script = f"""
      var draft = {json.dumps({**base, **draft})};
      var editing = {json.dumps(editing)};
      var SOURCES_API = '/api/admin/mcp-sources';
      var calls = [];
      var window = {{ location: {{ href: '' }} }};
      function postJson(url, body, method) {{
        calls.push([method || 'POST', url, body]);
        return {json.dumps(fail)} && url.indexOf({json.dumps(fail or "-")}) >= 0
          ? Promise.reject(new Error('refused')) : Promise.resolve({{}});
      }}
      {fns}
      Promise.resolve({expr}).then(function (result) {{
        process.stdout.write(JSON.stringify({{ result: result, calls: calls, href: window.location.href }}));
      }});
    """
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_groups_picked_for_an_oauth_source_are_kept_as_member_access():
    draft = {"groups": [{"id": "g-sales", "name": "Sales"}]}
    got = _calls(draft, None, "setMemberAccess('notion', false)")
    assert got["calls"] == [
        ["PUT", "/api/admin/mcp-sources/notion/member-access", {"group_ids": ["g-sales"], "allow_writes": False}]
    ]
    src = MCP_JS.read_text(encoding="utf-8")
    assert "setMemberAccess(savedId, false)" in _fn(src, "save")
    assert "saveMemberAccess(id)" in _fn(src, "saveEdit")


def test_editing_member_access_keeps_writes_and_skips_an_unchanged_set():
    held = {"memberAccess": {"enabled": True, "group_ids": ["g-b", "g-a"], "allow_writes": True}}
    same = {"groups": [{"id": "g-a"}, {"id": "g-b"}]}
    assert _calls(same, held, "saveMemberAccess('notion')")["calls"] == []
    more = {"groups": [{"id": "g-a"}, {"id": "g-c"}]}
    got = _calls(more, held, "saveMemberAccess('notion')")
    assert got["calls"][0][2] == {"group_ids": ["g-a", "g-c"], "allow_writes": True}


def test_saving_an_oauth_source_without_tools_goes_to_sign_in():
    got = _calls({}, None, "readyForSignIn('notion', false).then(function (s) { leaveTo('notion', s); return s; })")
    assert got["result"] is True
    assert got["calls"] == [["POST", "/api/admin/mcp-sources/notion/oauth/register", {}]]
    assert got["href"] == "/api/mcp/sources/notion/oauth/authorize?origin=admin"


def test_a_registered_client_is_not_registered_again():
    got = _calls({}, None, "readyForSignIn('notion', true)")
    assert got["result"] is True and got["calls"] == []


def test_a_changed_url_registers_the_client_again():
    held = {"hasOAuthClient": True, "url": "https://mcp.example.com/mcp"}
    expr = "readyForSignIn('notion', clientStillHeld()).then(function (s) { leaveTo('notion', s); return s; })"
    moved = _calls({"url": "https://mcp.example.org/mcp"}, held, expr)
    assert moved["calls"] == [["POST", "/api/admin/mcp-sources/notion/oauth/register", {}]]
    assert moved["href"] == "/api/mcp/sources/notion/oauth/authorize?origin=admin"
    same = _calls({"url": " https://mcp.example.com/mcp "}, held, expr)
    assert same["calls"] == [] and same["href"] == moved["href"]
    assert "readyForSignIn(id, clientStillHeld())" in _fn(MCP_JS.read_text(encoding="utf-8"), "saveEdit")


def test_a_failed_client_registration_lands_on_the_source_page():
    expr = "readyForSignIn('notion', false).then(function (s) { leaveTo('notion', s); return s; })"
    got = _calls({}, None, expr, fail="/oauth/register")
    assert got["result"] is False
    assert got["href"] == "/admin/mcp-sources/notion"


def test_a_source_with_tools_or_without_oauth_is_not_sent_to_sign_in():
    assert _calls({"introspected": True}, None, "readyForSignIn('notion', false)")["result"] is False
    assert _calls({"auth_method": "bearer"}, None, "readyForSignIn('notion', false)")["result"] is False


def test_the_primary_button_says_it_signs_in():
    src = MCP_JS.read_text(encoding="utf-8")
    assert "if (needsSignIn()) return 'Register and sign in';" in _fn(src, "registerLabel")
    assert "needsSignIn() ? 'Save and sign in' : 'Save changes'" in src


def test_the_group_picker_stays_for_an_oauth_source():
    access = _fn(MCP_JS.read_text(encoding="utf-8"), "accessBody")
    assert "data-mcp-openpick" in access
    assert "Granted once its tools are listed." not in access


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
