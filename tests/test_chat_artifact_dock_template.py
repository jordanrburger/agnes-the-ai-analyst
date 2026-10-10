from __future__ import annotations

import re
from pathlib import Path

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


def test_the_open_dock_makes_room_for_the_absolutely_positioned_thread_chrome():
    css = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "chat.css").read_text()
    wide = css[css.index("@media (min-width: 1100px) {\n  body.chat-files-open { --chat-side-panel-w") :]
    wide = wide[: wide.index("\n}\n")]
    assert "body.chat-artifact-dock-open { --chat-side-panel-w: min(46vw, 760px); }" in wide
    assert (
        'html[data-ui-layout="rail"] body.chat-artifact-dock-open .cloud-chat-shell.has-thread .cloud-chat-main > #chat-form'
        in css
    )
    dock = css[css.index(".cloud-chat-artifact-dock {") :]
    dock = dock[: dock.index("}")]
    assert "position: fixed;" in dock


@pytest.mark.parametrize("external_access, expected", [("allow", "true"), ("deny", "false")])
def test_the_chat_page_tells_the_publish_dialog_whether_public_links_exist(monkeypatch, external_access, expected):
    html = (
        _client(monkeypatch, {"enabled": True, "host": "reader.example.com", "external_access": external_access})
        .get("/chat")
        .text
    )
    assert f"window.AGNES_ARTIFACT_PUBLIC_LINKS = {expected};" in html
