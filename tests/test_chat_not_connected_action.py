from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def _function_source(name: str) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index(f"function {name}(")
    return js[start : js.index("\n}\n", start) + 3] + "\n"


def _const_source(name: str) -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    start = js.index(f"const {name} =")
    return js[start : js.index(";\n", start) + 2]


def _targets(results: list) -> list:
    script = (
        _const_source("_NOT_CONNECTED_RE")
        + _function_source("_unwrapMcpEnvelope")
        + _function_source("_notConnectedTarget")
        + f"process.stdout.write(JSON.stringify({json.dumps(results)}.map(_notConnectedTarget)));"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _remedy(monkeypatch, *, oauth: bool) -> str:
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "get_public_url", lambda: "https://agnes.example")
    return str(policy.PerUserCredentialMissing(source_label="Linear", source_id="src_lin.1", oauth=oauth))








def test_oauth_remedy_asks_to_sign_in_not_for_a_token(monkeypatch):
    oauth = _remedy(monkeypatch, oauth=True)
    assert 'choose "Connect with Linear"' in oauth
    assert "token" not in oauth


def test_oauth_remedy_without_public_url_points_at_mcp_connect(monkeypatch):
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "get_public_url", lambda: "")
    msg = str(policy.PerUserCredentialMissing(source_label="Gmail", source_id="src_gm", oauth=True))
    assert "agnes mcp connect src_gm" in msg
