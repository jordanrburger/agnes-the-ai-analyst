from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_JS = (ROOT / "app" / "web" / "static" / "js" / "chat_dashboard.js").read_text(encoding="utf-8")
ISLAND = (ROOT / "web" / "src" / "islands" / "chat-starters" / "main.ts").read_text(encoding="utf-8")
HOME_ASK = (ROOT / "web" / "src" / "features" / "dashboard" / "HomeAsk.tsx").read_text(encoding="utf-8")
CHAT_HTML = (ROOT / "app" / "web" / "templates" / "chat.html").read_text(encoding="utf-8")


def test_home_and_chat_pick_starters_with_the_same_function():
    assert "pickStarters(" in HOME_ASK
    assert "pickStarters(" in ISLAND
    assert "personalSuggestions(" not in HOME_ASK


def test_the_chat_page_loads_the_island_for_everyone():
    line = "{{ spa_island_tags('src/islands/chat-starters/main.ts') }}"
    assert line in CHAT_HTML
    block = CHAT_HTML[CHAT_HTML.index("{% if can_agent_panel %}") :]
    assert block.index(line) > block.index("{% endif %}")


def test_the_plain_chat_shows_them_and_a_named_agent_keeps_its_own():
    assert 'export const CHAT_STARTERS_EVENT = "agnes:chat-starters";' in DASHBOARD_JS
    assert "export const CHAT_STARTERS_EVENT = 'agnes:chat-starters'" in ISLAND
    assert "} else if (!_lastNamed && _chatStarters && _chatStarters.length) {" in DASHBOARD_JS
    zero = DASHBOARD_JS.index("actions = zeroInstanceActions(isAdmin);")
    assert zero < DASHBOARD_JS.index("!_lastNamed && _chatStarters && ")


def test_the_plain_chat_waits_for_them_instead_of_swapping():
    assert "if (reachable !== 0 && !_lastNamed && _chatStartersPending) {" in DASHBOARD_JS
    assert "const CHAT_STARTERS_WAIT_MS = 5000;" in DASHBOARD_JS
