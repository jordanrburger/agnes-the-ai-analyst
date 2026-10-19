"""Owner-side sharing UI on /agents and in the shared Share dialog (TEAG-292).

Behaviour is checked by running the SHIPPED functions under node where they are
pure (chip state, the delayed-script menu wiring); dialog copy and gating are
pinned on the source, because `share_dialog.js` is an IIFE that needs a
browser. Manual check for the dialog: open Share on an agent in each state
(not shared / pending Everyone / declined) and confirm the lines below.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests.fixtures.agents_page.js_extract import extract_function

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")


def _node(script: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="agents_share_ui_") as tmp:
        f = Path(tmp) / "h.js"
        f.write_text(script, encoding="utf-8")
        out = subprocess.run(["node", str(f)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


# ─── SA-10: readable chips — who has it, plus any status that needs the owner ─


@pytest.mark.parametrize(
    ("sharing", "chips"),
    [
        ({"visibility": "private", "groups": [], "pending": [], "rejected": []}, [("Not shared", "none")]),
        ({"visibility": "shared", "groups": ["Finance"], "pending": [], "rejected": []}, [("Finance", "shared")]),
        ({"visibility": "shared", "groups": ["A", "B", "C"], "pending": [], "rejected": []}, [("3 groups", "shared")]),
        ({"visibility": "workspace", "groups": ["Everyone"], "pending": [], "rejected": []}, [("Everyone", "shared")]),
        (
            {"visibility": "private", "groups": [], "pending": ["Everyone"], "rejected": []},
            [("Everyone: waiting for approval", "waiting")],
        ),
        # A decline never hides who already has the agent.
        (
            {"visibility": "shared", "groups": ["A"], "pending": ["B"], "rejected": ["C"]},
            [("A", "shared"), ("C: declined by an admin", "declined"), ("B: waiting for approval", "waiting")],
        ),
        (
            {"visibility": "shared", "groups": ["A", "B"], "pending": ["C", "D", "E"], "rejected": []},
            [("2 groups", "shared"), ("3 groups: waiting for approval", "waiting")],
        ),
        (
            {"visibility": "shared", "groups": ["A", "B"], "pending": ["C"], "rejected": []},
            [("2 groups", "shared"), ("C: waiting for approval", "waiting")],
        ),
    ],
)
def test_sharing_chip_states(sharing, chips):
    script = "\n".join(
        [
            extract_function(TEMPLATE, "sharingSummary"),
            extract_function(TEMPLATE, "sharingChips"),
            "function cardOf(a) { return a.card; }",
            f"const a = {{ card: {{ sharing: {json.dumps(sharing)} }} }};",
            "const c = sharingChips(sharingSummary(a), a.card.sharing).map(x => [x.label, x.tone]);",
            "process.stdout.write(JSON.stringify(c));",
        ]
    )
    assert _node(script) == [list(c) for c in chips]


def test_chip_has_no_count_or_dot():
    assert "ag-share-btn__n" not in TEMPLATE
    assert "ag-fact--share.is-waiting::after" not in TEMPLATE


# ─── SA-01: menus wire even when chat_row_menu.js arrives after the page script ──


def test_card_menus_wire_when_the_deferred_script_lands_after_interactive():
    script = "\n".join(
        [
            extract_function(TEMPLATE, "whenRowMenuReady"),
            extract_function(TEMPLATE, "wireBuilderMenu").replace("current()", "{ id: 'a' }"),
            "const listeners = {};",
            "const window = { addEventListener(t, f) { (listeners['w:' + t] = listeners['w:' + t] || []).push(f); } };",
            "const document = { readyState: 'interactive',",
            "  addEventListener(t, f) { (listeners['d:' + t] = listeners['d:' + t] || []).push(f); },",
            "  querySelector() { return slot; } };",
            "const slot = { firstChild: null, appendChild(n) { this.firstChild = n; } };",
            "function agentName() { return 'x'; }",
            "function builderMenuActions() { return []; }",
            "wireBuilderMenu();",  # script not there yet
            "const before = slot.firstChild;",
            "window.chatRowMenu = { trigger() { return { menu: true }; } };",
            "(listeners['w:load'] || []).forEach(f => f());",
            "process.stdout.write(JSON.stringify({ before: before, after: !!slot.firstChild }));",
        ]
    )
    # `window` is a plain const here, so chatRowMenu is read off it directly.
    assert _node(script) == {"before": None, "after": True}


def test_both_menu_wirers_use_the_retry():
    assert "whenRowMenuReady(wireCardMenus)" in TEMPLATE
    assert "whenRowMenuReady(wireBuilderMenu)" in TEMPLATE


# ─── SA-16: delete names who loses access, via confirmModal ──────────────────


def test_delete_uses_confirm_modal_not_window_confirm():
    body = extract_function(TEMPLATE, "deleteAgent")
    assert "window.confirm(" not in body
    assert "window.confirmModal(" in body
    assert "will lose access. Pending requests are withdrawn." in body
    assert "This can't be undone." in body
    assert "Deleted \\u201c" in extract_function(TEMPLATE, "performDelete")


# ─── SA-28 ───────────────────────────────────────────────────────────────────


def test_unresolvable_open_link_says_so():
    assert "That agent isn't shared with you." in TEMPLATE
    # An admin is sent to the inventory row instead of being dropped on the list.
    assert "window.location.replace('/admin/agents#agent-' + encodeURIComponent(openId))" in TEMPLATE


def test_share_param_opens_the_dialog_for_an_owned_agent():
    body = extract_function(TEMPLATE, "routeFromQuery")
    assert "params.get('share')" in body and "params.delete('share')" in body
    assert "wantShare && cardOf(openAgent).ownership.kind === 'mine'" in body
    assert "shareAgent(openAgent, null)" in body


def test_first_render_waits_for_the_deferred_component_scripts():
    # Renders when `window.agentMark` exists, else on DOMContentLoaded/load.
    assert "var tryGo = function () { if (window.agentMark) go(); };" in TEMPLATE
    assert "document.addEventListener('DOMContentLoaded', tryGo, { once: true })" in TEMPLATE
    assert "window.addEventListener('load', go, { once: true })" in TEMPLATE
