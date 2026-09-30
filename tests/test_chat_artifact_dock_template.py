"""/chat's docked artifact pane (#2983) as rendered: the iframe is sandboxed
to scripts only and sends no referrer, the page names the reader host's
origin for the dock (empty when artifacts are off), the dock's scripts load
before chat.js, and the page's CSP lets the reader host be framed without
being loosened anywhere else."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.middleware.security_headers import SecurityHeadersMiddleware
from tests.test_chat_web_route import _grant_chat_access, _make_app  # noqa: F401  (autouse fixture)


def _client(monkeypatch, cfg: dict) -> TestClient:
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: cfg)
    app = _make_app(chat_enabled=True)
    app.add_middleware(SecurityHeadersMiddleware)
    return TestClient(app)


def _tag(html: str, element_id: str) -> str:
    m = re.search(r"<[a-z]+[^>]*\bid=\"" + re.escape(element_id) + r"\"[^>]*>", html, re.DOTALL)
    assert m, element_id
    return m.group(0)


def test_the_dock_frame_is_sandboxed_to_scripts_and_sends_no_referrer(monkeypatch):
    r = _client(monkeypatch, {"enabled": True, "host": "Reader.Example.com."}).get("/chat")
    assert r.status_code == 200
    frame = _tag(r.text, "chat-artifact-dock-frame")
    assert 'sandbox="allow-scripts"' in frame
    assert "allow-same-origin" not in frame
    assert 'referrerpolicy="no-referrer"' in frame
    assert _tag(r.text, "chat-artifact-dock").count("hidden") == 1
    assert 'data-artifact-reader-origin="https://reader.example.com"' in r.text
    # The staged chip sits in the composer form, text-only by construction.
    assert 'id="chat-artifact-selection"' in r.text
    form = r.text[r.text.index('id="chat-form"') :]
    assert form.index('id="chat-artifact-selection"') < form.index('id="chat-input"')


def test_the_dock_scripts_load_before_the_chat_module(monkeypatch):
    html = _client(monkeypatch, {"enabled": True, "host": "reader.example.com"}).get("/chat").text
    panel = html.index("js/artifact_selection_panel.js")
    dock = html.index("js/artifact_dock.js")
    grounded = html.index("js/grounded_selection.js")
    chat = html.index("js/chat.js")
    assert max(panel, dock, grounded) < chat and panel < dock


@pytest.mark.parametrize("cfg", [{"enabled": False, "host": "reader.example.com"}, {"enabled": True, "host": ""}])
def test_no_reader_origin_without_an_artifacts_host(monkeypatch, cfg):
    html = _client(monkeypatch, cfg).get("/chat").text
    assert 'data-artifact-reader-origin=""' in html


def test_the_chat_csp_frames_the_reader_host_and_is_not_loosened(monkeypatch):
    """The reader host must be frameable from /chat. The page's policy sets
    no frame-src / child-src / default-src, so it is; it must keep its
    framing, object and base restrictions, and grow no source list that
    would cut off the reader host (or the data-app preview pane)."""
    r = _client(monkeypatch, {"enabled": True, "host": "reader.example.com"}).get("/chat")
    csp = r.headers["content-security-policy"]
    directives = {d.strip().split(" ", 1)[0]: d.strip() for d in csp.split(";") if d.strip()}
    for name in ("frame-src", "child-src", "default-src"):
        if name in directives:
            assert "https://reader.example.com" in directives[name], directives[name]
    assert directives["frame-ancestors"] == "frame-ancestors 'none'"
    assert directives["object-src"] == "object-src 'none'"
    assert directives["base-uri"] == "base-uri 'self'"
    assert r.headers["x-frame-options"] == "DENY"
