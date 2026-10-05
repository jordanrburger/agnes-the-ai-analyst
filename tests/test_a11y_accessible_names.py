from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILDER_SHELL = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"


class _Elements(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.found.append((tag, dict(attrs)))


def _element(html: str, element_id: str) -> tuple[str, dict[str, str | None]]:
    parser = _Elements()
    parser.feed(html)
    matches = [(tag, attrs) for tag, attrs in parser.found if attrs.get("id") == element_id]
    assert len(matches) == 1, f"expected exactly one #{element_id}, found {len(matches)}"
    return matches[0]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _page(seeded_app, path: str, token_key: str = "admin_token") -> str:
    response = seeded_app["client"].get(path, headers=_auth(seeded_app[token_key]))
    assert response.status_code == 200, path
    return response.text


def _named(attrs: dict[str, str | None]) -> str:
    return (attrs.get("aria-label") or "").strip()


class TestGlobalSearchHasAName:
    def test_the_rail_search_box_is_named_by_more_than_its_placeholder(self, seeded_app):
        _, attrs = _element(_page(seeded_app, "/library", "analyst_token"), "global-search")
        assert _named(attrs)


class TestChatComposerHasAName:
    def test_the_chat_textarea_is_named_by_more_than_its_placeholder(self, seeded_app):
        seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)
        tag, attrs = _element(_page(seeded_app, "/chat"), "chat-input")
        assert tag == "textarea"
        assert _named(attrs)


class TestFeatureFlagsRegionIsReachableByKeyboard:
    def test_the_scrolling_flag_list_is_a_focusable_labelled_region(self, seeded_app):
        _, attrs = _element(_page(seeded_app, "/admin/server-config"), "feature-flags-list")
        assert "overflow-x" in (attrs.get("style") or "")
        assert attrs.get("tabindex") == "0"
        assert attrs.get("role") == "region"
        assert _named(attrs)


class _Wraps(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.wraps: list[dict[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if "data-table-wrap" in (attributes.get("class") or "").split():
            self.wraps.append(attributes)


class TestUsersPageScrollRegions:
    def test_every_scrolling_table_wrap_is_a_focusable_labelled_region(self, seeded_app):
        parser = _Wraps()
        parser.feed(_page(seeded_app, "/admin/users"))
        assert len(parser.wraps) == 2
        for attrs in parser.wraps:
            assert attrs.get("tabindex") == "0"
            assert attrs.get("role") == "region"
            assert _named(attrs)
        assert len({_named(attrs) for attrs in parser.wraps}) == 2


class TestServiceAccountToggleHasAName:
    def test_the_active_checkbox_template_carries_an_aria_label(self, seeded_app):
        html = _page(seeded_app, "/admin/users")
        checkboxes = re.findall(r"<input[^>]*data-sa-toggle=[^>]*>", html)
        assert len(checkboxes) == 1
        assert 'aria-label="Active' in checkboxes[0]
        assert "${esc(a.email)}" in checkboxes[0]

    def test_every_toggle_on_the_page_names_its_checkbox(self, seeded_app):
        html = _page(seeded_app, "/admin/users")
        toggles = re.findall(r'<label class="toggle">\s*(<input[^>]*>)', html)
        assert len(toggles) >= 2
        for checkbox in toggles:
            assert "aria-label=" in checkbox, checkbox


@pytest.fixture(scope="module")
def builder_shell() -> str:
    return BUILDER_SHELL.read_text(encoding="utf-8")


def _function_body(source: str, name: str) -> str:
    match = re.search(rf"function {name}\(.*?\n  \}}\n", source, re.S)
    assert match, f"{name} not found"
    return match.group(0)


class TestBuilderShellComposerAndTranscript:
    def test_the_composer_textarea_is_named_by_more_than_its_placeholder(self, builder_shell):
        textarea = re.search(r"'<textarea rows=\"1\" data-ag-comp=.*?'>'", _function_body(builder_shell, "composer"), re.S)
        assert textarea, "composer textarea not found"
        assert "aria-label=" in textarea.group(0)

    def test_the_transcript_is_a_focusable_labelled_region(self, builder_shell):
        for function in ("conversation", "conversationEmpty"):
            body = _function_body(builder_shell, function)
            opener = re.search(r'<div class="ag-conv" id=.*?ag-conv-in', body, re.S)
            assert opener, function
            assert 'role="region"' in opener.group(0)
            assert 'tabindex="0"' in opener.group(0)
            assert "aria-label=" in opener.group(0)
