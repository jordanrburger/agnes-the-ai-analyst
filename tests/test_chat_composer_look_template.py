from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from markupsafe import Markup

from tests.test_chat_web_route import _grant_chat_access, _make_app  # noqa: F401
from tests.test_new_look_switch import _set_switches


@pytest.fixture
def pages(monkeypatch) -> dict[str, str]:
    from app.web.spa import templates

    _set_switches(monkeypatch, new_look="preview")
    monkeypatch.setitem(
        templates.env.globals, "spa_island_tags", lambda entry: Markup(f"<i data-island-entry='{entry}'></i>")
    )
    client = TestClient(_make_app(chat_enabled=True))
    return {"classic": client.get("/chat").text, "next": client.get("/chat?look=next").text}


def _form(html: str) -> str:
    start = html.index('id="chat-form"')
    return html[start : html.index("</form>", start)]


def test_classic_chat_composer_has_no_beam_and_keeps_the_strips_above_the_selection(pages):
    form = _form(pages["classic"])
    assert 'id="chat-composer-beam"' not in form
    assert "ai-beam" not in form
    assert form.index('id="chat-attachments"') < form.index('id="chat-artifact-selection"')
    assert form.index('id="chat-run-reply"') < form.index('id="chat-artifact-selection"')
    assert "islands/transcript-items" in pages["classic"]
    assert "islands/thinking-orb" not in pages["classic"]


def test_new_look_chat_composer_sits_in_the_beam_with_the_strips(pages):
    form = _form(pages["next"])
    beam = form.index('id="chat-composer-beam"')
    assert beam < form.index('id="chat-attachments"') < form.index('id="chat-input"')
    assert form.count('id="chat-attachments"') == 1
    assert "islands/thinking-orb" in pages["next"]
