from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RAIL_JS = ROOT / "app/web/static/js/rail_history.js"
CHAT_JS = ROOT / "app/web/static/js/chat.js"
STATUS_JS = ROOT / "app/web/static/js/chat_session_status.js"
RAIL_CSS = ROOT / "app/web/static/css/rail.css"
CHAT_CSS = ROOT / "app/web/static/css/chat.css"
PACKAGE_TEMPLATE = ROOT / "app/web/templates/catalog_package_detail.html"
TOKENS_TEMPLATE = ROOT / "app/web/templates/_profile_tokens.html"
AGENTS_TEMPLATE = ROOT / "app/web/templates/agents.html"
AGENT_CARDS = ROOT / "tests/fixtures/agents_page/before.json"

FAKE_DOM = r"""
function makeEl(tag) {
  const el = {
    tagName: tag.toUpperCase(),
    children: [],
    parent: null,
    attrs: {},
    dataset: {},
    listeners: {},
    className: "",
    title: "",
    textContent: "",
    innerHTML: "",
    type: "",
    tabIndex: undefined,
    classList: {
      add(c) { el.className = (el.className + " " + c).trim(); },
      contains(c) { return (" " + el.className + " ").includes(" " + c + " "); },
    },
    setAttribute(k, v) { el.attrs[k] = String(v); },
    getAttribute(k) { return k in el.attrs ? el.attrs[k] : null; },
    appendChild(child) { child.parent = el; el.children.push(child); return child; },
    addEventListener(name, fn) { el.listeners[name] = fn; },
    querySelector(sel) {
      const cls = sel.replace(/^\./, "");
      const walk = (n) => {
        for (const c of n.children) {
          if ((" " + c.className + " ").includes(" " + cls + " ")) return c;
          const hit = walk(c);
          if (hit) return hit;
        }
        return null;
      };
      return walk(el);
    },
    after(sibling) {
      const i = el.parent.children.indexOf(el);
      sibling.parent = el.parent;
      el.parent.children.splice(i + 1, 0, sibling);
    },
  };
  Object.defineProperty(el, "parentNode", { get() { return el.parent; } });
  Object.defineProperty(el, "onclick", { set(fn) { el.listeners.click = fn; }, get() { return el.listeners.click; } });
  return el;
}
function describeRow(li) {
  const kind = (n) => (n.className || n.tagName.toLowerCase()).split(" ")[0];
  return {
    liRole: li.getAttribute("role"),
    liTabIndex: li.tabIndex === undefined ? null : li.tabIndex,
    liChildren: li.children.map((c) => c.tagName + "." + kind(c)),
    button: li.children[0] ? {
      tag: li.children[0].tagName,
      type: li.children[0].type,
      ariaLabel: li.children[0].getAttribute("aria-label"),
      title: li.children[0].title,
      children: li.children[0].children.map((c) => kind(c)),
    } : null,
  };
}
"""

RAIL_HARNESS = (
    FAKE_DOM
    + r"""
const src = %(src)s;
const a = src.indexOf("const PIN_SVG =");
const b = src.indexOf("function render(sessions)");
if (a < 0 || b < 0) throw new Error("markers missing");
const code = src.slice(a, b);
const win = { location: { href: "" }, chatRowMenu: {
  trigger() { const k = makeEl("button"); k.className = "chat-rowmenu-btn"; return k; },
} };
const doc = { createElement: makeEl };
const make = new Function("document", "window", "setPinned", "renameSession", "archiveSession",
  code + "; return makeRow;")(doc, win, () => {}, () => {}, () => {});
const session = %(session)s;
const li = make(session);
const out = describeRow(li);
if (li.children[0] && li.children[0].listeners.click) li.children[0].listeners.click();
out.href = win.location.href;
console.log(JSON.stringify(out));
"""
)

CHAT_HARNESS = (
    FAKE_DOM
    + r"""
const src = %(src)s;
const a = src.indexOf("const PIN_SVG =");
const b = src.indexOf("/** Group a flat sessions list");
if (a < 0 || b < 0) throw new Error("markers missing");
const code = src.slice(a, b);
const win = { chatRowMenu: {
  trigger() { const k = makeEl("button"); k.className = "chat-rowmenu-btn"; return k; },
} };
const doc = { createElement: makeEl };
const opened = [];
const make = new Function("document", "window", "currentChatId", "_journeyStart", "openSession",
  "setSessionPinned", "renameSessionPrompt", "archiveSession",
  code + "; return _makeSidebarItem;")(doc, win, "other", () => {}, (id) => opened.push(id), () => {}, () => {}, () => {});
const session = %(session)s;
const li = make(session);
const out = describeRow(li);
if (li.children[0] && li.children[0].listeners.click) li.children[0].listeners.click();
out.opened = opened;
console.log(JSON.stringify(out));
"""
)

DECORATE_HARNESS = (
    FAKE_DOM
    + r"""
const src = %(src)s;
const a = src.indexOf("function decorateRow(");
const b = src.indexOf("function redecorate(");
if (a < 0 || b < 0) throw new Error("markers missing");
const code = src.slice(a, b);
const statusByChat = new Map();
const seen = {};
const INDICATOR_LABEL = { running: "Running" };
const deriveIndicator = () => "running";
const record = () => {};
const doc = { createElement: makeEl };
const decorate = new Function("document", "statusByChat", "seen", "INDICATOR_LABEL", "deriveIndicator", "record",
  code + "; return decorateRow;")(doc, statusByChat, seen, INDICATOR_LABEL, deriveIndicator, record);
const li = makeEl("li");
li.dataset.id = "c1";
const open = makeEl("button");
open.className = "cloud-chat-list-open";
li.appendChild(open);
const label = makeEl("span");
label.className = "cloud-chat-list-label";
open.appendChild(label);
const badge = makeEl("span");
badge.className = "cloud-chat-surface-badge";
open.appendChild(badge);
const kebab = makeEl("button");
kebab.className = "chat-rowmenu-btn";
li.appendChild(kebab);
decorate(li, { id: "c1" });
console.log(JSON.stringify({
  liChildren: li.children.map((c) => c.className),
  openChildren: open.children.map((c) => c.className),
}));
"""
)

SESSION = {"id": "chat_abc", "title": "Revenue", "pinned": True, "surface": "slack_dm"}


def _node(script: str) -> dict:
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout.strip().splitlines()[-1])


def _rail_row(session: dict) -> dict:
    script = RAIL_HARNESS % {"src": json.dumps(RAIL_JS.read_text()), "session": json.dumps(session)}
    return _node(script)


def _chat_row(session: dict) -> dict:
    script = CHAT_HARNESS % {"src": json.dumps(CHAT_JS.read_text()), "session": json.dumps(session)}
    return _node(script)


class TestRailRowSemantics:
    def test_rail_row_is_a_plain_list_item_with_a_child_button(self):
        row = _rail_row(SESSION)
        assert row["liRole"] is None
        assert row["liTabIndex"] is None
        assert row["liChildren"][0] == "BUTTON.cloud-chat-list-open"
        assert row["button"]["tag"] == "BUTTON"
        assert row["button"]["type"] == "button"

    def test_rail_row_actions_menu_is_a_sibling_of_the_open_button(self):
        row = _rail_row(SESSION)
        assert row["liChildren"] == ["BUTTON.cloud-chat-list-open", "BUTTON.chat-rowmenu-btn"]
        assert "chat-rowmenu-btn" not in row["button"]["children"]

    def test_rail_row_open_button_holds_the_label_and_badges(self):
        row = _rail_row(SESSION)
        assert row["button"]["children"][0] == "cloud-chat-list-label"
        assert "cloud-chat-surface-badge" in row["button"]["children"]
        assert "cloud-chat-pin-flag" in row["button"]["children"]

    def test_rail_row_open_button_is_named_and_navigates(self):
        row = _rail_row(SESSION)
        assert row["button"]["ariaLabel"] == "Open Revenue"
        assert row["button"]["title"] == "Revenue"
        assert row["href"] == "/chat?session=chat_abc"

    def test_rail_row_without_menu_component_is_still_one_button(self):
        script = RAIL_HARNESS.replace("chatRowMenu: {", "unused: {") % {
            "src": json.dumps(RAIL_JS.read_text()),
            "session": json.dumps(SESSION),
        }
        row = _node(script)
        assert row["liChildren"] == ["BUTTON.cloud-chat-list-open"]


class TestChatPageRowSemantics:
    def test_chat_page_row_is_a_plain_list_item_with_a_child_button(self):
        row = _chat_row(SESSION)
        assert row["liRole"] is None
        assert row["liTabIndex"] is None
        assert row["liChildren"] == ["BUTTON.cloud-chat-list-open", "BUTTON.chat-rowmenu-btn"]

    def test_chat_page_row_open_button_opens_the_session(self):
        row = _chat_row(SESSION)
        assert row["button"]["ariaLabel"] == "Open Revenue"
        assert row["opened"] == ["chat_abc"]
        assert row["button"]["children"][0] == "cloud-chat-list-label"


class TestStatusDotLivesInsideTheOpenButton:
    def test_status_dot_follows_the_label_inside_the_open_button(self):
        script = DECORATE_HARNESS % {"src": json.dumps(STATUS_JS.read_text())}
        result = _node(script)
        assert result["liChildren"] == ["cloud-chat-list-open", "chat-rowmenu-btn"]
        assert result["openChildren"] == [
            "cloud-chat-list-label",
            "cloud-chat-list-status",
            "cloud-chat-surface-badge",
        ]


class TestRailRowStyles:
    def test_open_button_is_styled_in_the_rail_and_on_the_chat_page(self):
        assert ".cloud-chat-list-open" in RAIL_CSS.read_text()
        assert ".cloud-chat-list-open" in CHAT_CSS.read_text()

    def test_row_focus_ring_follows_the_open_button(self):
        css = RAIL_CSS.read_text()
        assert ".cloud-chat-list-open:focus-visible" in css
        assert "li[data-id]:has(.cloud-chat-list-open:focus-visible)" in css

    def test_no_row_script_marks_a_list_item_as_a_button(self):
        for path in (RAIL_JS, CHAT_JS):
            js = path.read_text()
            assert 'li.setAttribute("role", "button")' not in js, path.name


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
        assert ".ag-card-side, .ag-card-attn, .ag-card-foot { position: relative; z-index: 1; }" in template
