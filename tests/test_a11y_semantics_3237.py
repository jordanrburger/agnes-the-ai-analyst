from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_TEMPLATE = ROOT / "app/web/templates/catalog_package_detail.html"
TOKENS_TEMPLATE = ROOT / "app/web/templates/_profile_tokens.html"
AGENTS_TEMPLATE = ROOT / "app/web/templates/agents.html"
AGENT_CARDS = ROOT / "tests/fixtures/agents_page/before.json"


class _Collector(HTMLParser):
    def __init__(self, container: str) -> None:
        super().__init__()
        self.container = container
        self.depth = 0
        self.interactive: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.depth:
            self.depth += 1
            names = dict(attrs)
            if tag in ("a", "button", "input", "select", "textarea") or names.get("role") in ("button", "link"):
                self.interactive.append(tag)
            if "tabindex" in names:
                self.interactive.append(f"{tag}[tabindex]")
        elif tag == self.container:
            self.depth = 1

    def handle_endtag(self, tag: str) -> None:
        if self.depth:
            self.depth -= 1


def _interactive_inside_summary(html: str) -> list[list[str]]:
    found: list[list[str]] = []
    for block in re.findall(r"<summary\b.*?</summary>", html, flags=re.DOTALL):
        collector = _Collector("summary")
        collector.feed(block)
        found.append(collector.interactive)
    return found


class TestSummariesHoldNoInteractiveContent:
    @pytest.mark.parametrize("template", [PACKAGE_TEMPLATE, TOKENS_TEMPLATE], ids=lambda p: p.name)
    def test_summary_has_no_focusable_descendant(self, template):
        blocks = _interactive_inside_summary(template.read_text())
        assert blocks, f"{template.name} lost its <summary>"
        for interactive in blocks:
            assert interactive == [], f"{template.name}: {interactive}"

    def test_new_token_button_is_in_the_section_body(self):
        html = TOKENS_TEMPLATE.read_text()
        assert html.index('id="new-token-btn"') > html.index("</summary>")

    def test_package_table_link_sits_in_the_expanded_panel(self):
        html = PACKAGE_TEMPLATE.read_text()
        link = html.index('class="pkg-table-open" href="/catalog/t/{{ t.id }}"')
        assert link > html.index('<div class="pkg-table-detail">')


class _Card(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, dict[str, str | None]]] = []
        self.root: dict[str, str | None] | None = None
        self.under_role_button: list[str] = []
        self.opens: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        names = dict(attrs)
        if self.root is None:
            self.root = names
        if any(parent.get("role") == "button" for _, parent in self.stack) and tag in ("a", "button"):
            self.under_role_button.append(tag)
        if tag == "button" and "ag-card-open" in (names.get("class") or ""):
            self.opens.append((names.get("data-ag-open") or "", [t for t, _ in self.stack]))
        self.stack.append((tag, names))

    def handle_endtag(self, tag: str) -> None:
        if self.stack:
            self.stack.pop()


class TestAgentCardSemantics:
    @pytest.fixture(scope="class")
    def cards(self) -> dict[str, str]:
        return {key: value["agentCard"] for key, value in json.loads(AGENT_CARDS.read_text()).items()}

    def test_card_is_not_a_role_button_container(self, cards):
        for key, html in cards.items():
            card = _Card()
            card.feed(html)
            assert card.root is not None
            assert card.root.get("role") is None, key
            assert card.root.get("tabindex") is None, key
            assert "data-ag-open" not in card.root, key
            assert card.under_role_button == [], key

    def test_card_primary_action_is_a_real_button_inside_the_title(self, cards):
        for key, html in cards.items():
            card = _Card()
            card.feed(html)
            assert len(card.opens) == 1, key
            agent_id, ancestors = card.opens[0]
            assert agent_id, key
            assert "h3" in ancestors, key

    def test_card_secondary_controls_are_siblings_of_the_primary_button(self, cards):
        for key, html in cards.items():
            title = re.search(r"<h3[^>]*>(.*?)</h3>", html, flags=re.DOTALL)
            assert title is not None, key
            assert "<a " not in title.group(1), key
            assert "ag-chat" not in title.group(1), key

    def test_card_stretches_its_button_over_the_card_and_lifts_the_controls(self):
        template = AGENTS_TEMPLATE.read_text()
        assert ".ag-card-open::after" in template
        assert re.search(r"\.ag-card \{ position: relative;", template)
        lifted = re.search(r"\.ag-card-side, \.ag-card-attn, \.ag-card-foot \{([^}]*)\}", template)
        assert lifted
        assert "z-index: 1" in lifted.group(1)
        assert "pointer-events: none" in lifted.group(1)

    def test_only_the_card_controls_take_clicks_above_the_stretched_button(self):
        template = AGENTS_TEMPLATE.read_text()
        assert (
            ".ag-card-attn, .ag-card-side :is(a, button), .ag-card-foot :is(a, button), .ag-card-foot [data-tip]"
            " { pointer-events: auto; }"
        ) in template

    def test_a_click_on_a_footer_fact_still_opens_the_builder(self):
        template = AGENTS_TEMPLATE.read_text()
        assert "var tipOnCard = !t && e.target.closest('.ag-card [data-tip]');" in template
        assert "if (tipOnCard) t = tipOnCard.closest('.ag-card').querySelector('[data-ag-open]');" in template
        assert ".ag-card-foot > *" not in template
