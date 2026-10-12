from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from tests.test_chat_web_route import _grant_chat_access, _make_app  # noqa: F401


def _page(monkeypatch, *, enabled: bool, ready: bool) -> str:
    monkeypatch.setattr("app.web.router._voice_enabled", lambda: enabled)
    monkeypatch.setattr("app.web.router._voice_page_state", lambda: {"available": enabled, "ready": ready})
    response = TestClient(_make_app(chat_enabled=True)).get("/chat")
    assert response.status_code == 200
    return response.text


def _voice_config(html: str) -> dict:
    match = re.search(r'<script type="application/json" id="ag-voice-config">(.*?)</script>', html, re.DOTALL)
    assert match
    return json.loads(match.group(1))


def test_chat_page_carries_the_call_button_and_voice_config(monkeypatch):
    html = _page(monkeypatch, enabled=True, ready=True)
    button = re.search(r'<button[^>]*id="chat-call-btn"[^>]*>', html)
    assert button and "hidden" in button.group(0)
    form = html[html.index('id="chat-form"') :]
    assert form.index('id="chat-call-btn"') < form.index('class="cloud-chat-send-btn"')
    config = _voice_config(html)
    assert config["ready"] is True and config["available"] is True
    assert "js/voice_worklet.js" in config["worklet_url"]


def test_chat_page_reports_voice_not_ready(monkeypatch):
    config = _voice_config(_page(monkeypatch, enabled=True, ready=False))
    assert config["ready"] is False


def test_chat_page_has_no_call_button_without_voice(monkeypatch):
    html = _page(monkeypatch, enabled=False, ready=False)
    assert 'id="chat-call-btn"' not in html
    assert 'id="ag-voice-config"' not in html


def test_chat_script_starts_the_call_from_the_open_session_and_reloads_it_after():
    from pathlib import Path

    static = Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "js"
    chat = (static / "chat.js").read_text()
    voice = (static / "voice_call.js").read_text()
    assert "{ chatSessionId }" in chat and "_sessionHasTurns && currentChatId" in chat
    assert 'window.addEventListener("agnes:voice-call"' in chat
    assert "chat_session_id: c.chatSessionId || null" in voice
    assert "function start(slug, name, opts)" in voice
