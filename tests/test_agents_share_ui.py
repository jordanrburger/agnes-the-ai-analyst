"""Owner-side sharing UI on /agents and in the shared Share dialog (TEAG-292).

Behaviour is checked by running the SHIPPED functions under node where they are
pure (chip state, the delayed-script menu wiring); dialog copy and gating are
pinned on the source, because `share_dialog.js` is an IIFE that needs a
browser. Manual check for the dialog: open Share on an agent in each state
(not shared / pending Everyone / declined) and confirm the lines below.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests.fixtures.agents_page.js_extract import extract_function

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
DIALOG = (ROOT / "app" / "web" / "static" / "js" / "components" / "share_dialog.js").read_text(encoding="utf-8")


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
            [("Everyone waiting", "waiting")],
        ),
        # A decline never hides who already has the agent.
        (
            {"visibility": "shared", "groups": ["A"], "pending": ["B"], "rejected": ["C"]},
            [("A", "shared"), ("C declined", "declined"), ("B waiting", "waiting")],
        ),
        (
            {"visibility": "shared", "groups": ["A", "B"], "pending": ["C", "D", "E"], "rejected": []},
            [("2 groups", "shared"), ("3 waiting", "waiting")],
        ),
        (
            {"visibility": "shared", "groups": ["A", "B"], "pending": ["C"], "rejected": []},
            [("2 groups", "shared"), ("C waiting", "waiting")],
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


@pytest.mark.parametrize(
    ("sharing", "slots", "tip"),
    [
        ({"visibility": "private", "groups": [], "pending": [], "rejected": []}, [], None),
        (
            {"visibility": "shared", "groups": ["Finance", "Legal"], "pending": [], "rejected": []},
            [("shared", "2")],
            "Shared with Finance, Legal.",
        ),
        (
            {"visibility": "workspace", "groups": ["Everyone"], "pending": [], "rejected": []},
            [("shared", "Everyone")],
            "Shared with everyone.",
        ),
        (
            {"visibility": "private", "groups": [], "pending": ["Sales Ops"], "rejected": []},
            [("waiting", "1")],
            "Not shared yet. Waiting for approval: Sales Ops.",
        ),
        (
            {
                "visibility": "shared",
                "groups": ["Finance", "Legal"],
                "pending": ["Sales Ops"],
                "rejected": ["People Ops"],
            },
            [("shared", "2"), ("waiting", "1"), ("declined", "1")],
            "Shared with Finance, Legal. Waiting for approval: Sales Ops. Declined: People Ops.",
        ),
    ],
)
def test_card_sharing_slots_sit_side_by_side(sharing, slots, tip):
    """Shared, waiting and declined are separate icon slots in that order, so
    a decline never hides who already has the agent; an agent only its owner
    can use shows no slot at all (the default)."""
    script = "\n".join(
        [
            "const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/\"/g,'&quot;');",
            "const FACT_ICONS = { sharing: '<i-users>', waiting: '<i-hourglass>', declined: '<i-blocked>' };",
            "function cardOf(a) { return a.card; }",
            extract_function(TEMPLATE, "sharingSummary"),
            extract_function(TEMPLATE, "sharingStatusHtml"),
            f"const a = {{ id: 'a1', card: {{ ownership: {{ kind: 'mine' }}, sharing: {json.dumps(sharing)} }} }};",
            "const other = { id: 'a2', card: { ownership: { kind: 'shared' }, sharing: null } };",
            "process.stdout.write(JSON.stringify({ html: sharingStatusHtml(a), other: sharingStatusHtml(other) }));",
        ]
    )
    out = _node(script)
    assert out["other"] == ""
    html = out["html"]
    if not slots:
        assert html == ""
        return
    icons = {"shared": "<i-users>", "waiting": "<i-hourglass>", "declined": "<i-blocked>"}
    expected = "".join(
        f'<span class="ag-share-slot ag-share-status--{tone}">{icons[tone]}<span class="ag-fact-n">{n}</span></span>'
        for tone, n in slots
    )
    assert expected + "</button>" in html
    assert f'data-tip="{tip}"' in html
    assert f'aria-label="Sharing: {tip} Change sharing."' in html
    assert 'data-ag-share="a1"' in html


def test_card_footer_is_one_fixed_height_line():
    rule = re.search(r"\n  \.ag-card-foot \{([^}]*)\}", TEMPLATE).group(1)
    assert "height: 44px" in rule and "flex-wrap: nowrap" in rule
    facts = re.search(r"\n  \.ag-facts \{([^}]*)\}", TEMPLATE).group(1)
    assert "flex-wrap: nowrap" in facts and "overflow: hidden" in facts


def test_card_facts_hide_zero_slots():
    script = "\n".join(
        [
            "const esc = s => String(s);",
            "const FACT_ICONS = { knowledge: '<k>', tools: '<t>', schedules: '<s>', planned: '<p>' };",
            "function plannedSurfaces() { return 0; }",
            "function cardOf(a) { return a.card; }",
            extract_function(TEMPLATE, "agentCounts"),
            "const z = { card: { counts: { knowledge: 0, tools: 0, schedules: 0 } } };",
            "const m = { card: { counts: { knowledge: 3, tools: 0, schedules: 1 } } };",
            "process.stdout.write(JSON.stringify({ z: agentCounts(z), m: agentCounts(m) }));",
        ]
    )
    out = _node(script)
    assert out["z"] == ""
    assert "<k>" in out["m"] and "<s>" in out["m"] and "<t>" not in out["m"]
    assert 'aria-label="3 knowledge sources"' in out["m"]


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


# ─── Share dialog: search to add, then "Who can use it" ──────────────────────

_DIALOG_FNS = (
    "toSet",
    "isAgentType",
    "groupName",
    "isEveryoneId",
    "buildRows",
    "changes",
    "plural",
    "joinNames",
    "desiredGroupIds",
    "changeSummary",
    "availableGroups",
    "newModel",
)

_GROUPS = [
    {"id": "everyone", "name": "Everyone (workspace)", "is_everyone": True},
    {"id": "g_dp", "name": "Data Platform"},
    {"id": "g_fin", "name": "Finance"},
    {"id": "g_legal", "name": "Legal"},
    {"id": "g_po", "name": "People Ops"},
    {"id": "g_emea", "name": "EMEA RevOps"},
]


def _dialog(setup: str, expr: str, opts: dict | None = None, state: dict | None = None) -> object:
    script = "\n".join(
        [
            "function fmtDate() { return 'Oct 9'; }",
            *[extract_function(DIALOG, name) for name in _DIALOG_FNS],
            (
                f"var m = newModel({json.dumps(opts or {'resourceType': 'agent', 'approvalRequired': True})},"
                f" {json.dumps(_GROUPS)}, {json.dumps(state or {})});"
            ),
            setup,
            f"process.stdout.write(JSON.stringify({expr}));",
        ]
    )
    return _node(script)


_AGENT_STATE = {
    "group_ids": ["g_dp", "g_mkt"],
    "pending_group_ids": ["g_emea"],
    "declined": [{"group_id": "g_po", "group_name": "People Ops", "decided_by_name": "Admin", "note": "Too broad."}],
    "locked_groups": [{"group_id": "g_mkt", "name": "Marketing"}],
}


def test_rows_list_only_groups_with_a_state_newest_intent_first():
    rows = _dialog(
        "m.added.push('g_fin');",
        "buildRows(m).map(r => [r.name, r.status, r.actions.map(a => a.label)])",
        state=_AGENT_STATE,
    )
    assert rows == [
        ["Finance", "Will ask", ["Remove"]],
        ["EMEA RevOps", "Waiting for approval", ["Withdraw"]],
        ["People Ops", "Declined", ["Ask again", "Dismiss"]],
        ["Data Platform", "Can use", ["Remove"]],
        ["Marketing", "Can use", []],
    ]


def test_locked_groups_say_why_and_are_never_in_the_put():
    out = _dialog("", "[buildRows(m).find(r => r.kind === 'locked').meta, desiredGroupIds(m)]", state=_AGENT_STATE)
    assert out[0] == "Added by an admin \u00b7 only an admin can remove it"
    assert out[1] == ["g_dp", "g_emea"]


def test_asking_again_keeps_the_reason_and_undo_restores_the_decline():
    out = _dialog(
        "m.added.push('g_po'); var asked = buildRows(m)[0];"
        " m.added = []; var back = buildRows(m).find(r => r.id === 'g_po');",
        "[asked.status, asked.quote, asked.actions[0].label, back.status]",
        state=_AGENT_STATE,
    )
    assert out == ["Will ask again", "Too broad.", "Undo", "Declined"]


def test_summary_and_button_say_what_save_will_do():
    cases = _dialog(
        "var out = [changeSummary(m)];"
        " m.added.push('g_fin'); out.push(changeSummary(m));"
        " m.added.push('g_legal'); m.removed['g_dp'] = true; m.removed['g_emea'] = true; out.push(changeSummary(m));",
        "out.map(s => [s.text, s.saveLabel, s.dirty])",
        state=_AGENT_STATE,
    )
    assert cases[0] == ["No changes yet.", "Save", False]
    assert cases[1] == [
        "Saving asks an admin about 1 group. You'll get a notification when an admin decides.",
        "Send request",
        True,
    ]
    assert cases[2][0].startswith("Saving asks an admin about 2 groups, removes 1 group and withdraws 1 request.")
    assert cases[2][1] == "Send 2 requests"


def test_withdrawing_and_removing_are_undoable_marks_not_deletions():
    out = _dialog(
        "m.removed['g_emea'] = true; m.removed['g_dp'] = true;",
        "buildRows(m).filter(r => r.removing).map(r => [r.status, r.actions[0].label])",
        state=_AGENT_STATE,
    )
    assert out == [["Will be withdrawn", "Undo"], ["Will lose access", "Undo"]]


def test_library_items_give_access_without_approval_and_say_when_it_goes_private():
    opts = {"resourceType": "collection"}
    out = _dialog(
        "var a = changeSummary(m); m.removed['g_fin'] = true; var b = changeSummary(m);"
        " m.removed = {}; m.added.push('g_legal'); var c = changeSummary(m);",
        "[buildRows(m).map(r => r.status), a.text, b.text, c.text, c.saveLabel]",
        opts=opts,
        state={"group_ids": ["g_fin"]},
    )
    assert out[0] == ["Will get access", "Can see"]
    assert out[1] == "No changes yet."
    assert out[2] == "Saving removes 1 group. Only you will see it."
    assert out[3] == "Saving gives 1 group access."
    assert out[4] == "Save"


def test_artifact_levels_count_as_changes_and_ride_on_rows():
    out = _dialog(
        "var before = buildRows(m)[0].level; m.levels['g_fin'] = 'manage';",
        "[before, buildRows(m)[0].level, changeSummary(m).text]",
        opts={"resourceType": "artifact"},
        state={"group_ids": ["g_fin"], "levels": {}},
    )
    assert out == ["read", "manage", "Saving changes access for 1 group."]


def test_search_offers_unlisted_groups_everyone_first_and_filters():
    out = _dialog(
        "",
        "[availableGroups(m, '').map(g => g.id), availableGroups(m, 'leg').map(g => g.id)]",
        state=_AGENT_STATE,
    )
    assert out[0] == ["everyone", "g_fin", "g_legal"]
    assert out[1] == ["g_legal"]


def test_library_items_never_claim_only_you_while_others_can_see_them():
    # A group the owner can't share into (an admin added it) is a locked row,
    # and an artifact's own audience is a row too; neither lets the footer
    # say the item is about to become private.
    out = _dialog(
        "m.removed['g_fin'] = true;",
        "[buildRows(m).map(r => [r.name, r.status, r.actions.length]), changeSummary(m).text]",
        opts={"resourceType": "artifact"},
        state={
            "group_ids": ["g_fin"],
            "locked_groups": [{"group_id": "g_x", "name": "Partners"}],
            "audience": "everyone",
        },
    )
    assert out[0] == [
        ["Finance", "Will lose access", 1],
        ["Everyone in the organization", "Can see", 0],
        ["Partners", "Can see", 0],
    ]
    assert out[1] == "Saving removes 1 group."


def test_declines_offer_ask_again_only_for_shareable_groups_and_never_twice():
    out = _dialog(
        "",
        "buildRows(m).filter(r => r.kind === 'declined').map(r => [r.name, r.actions.map(a => a.label)])",
        state={
            "group_ids": ["g_fin"],
            "declined": [
                {"group_id": "g_left", "group_name": "Old team"},
                {"group_id": "g_fin", "group_name": "Finance"},
            ],
        },
    )
    assert out == [["Old team", ["Dismiss"]]]


def test_everyone_is_named_not_counted_as_a_group():
    out = _dialog(
        "m.added.push('everyone'); m.added.push('g_fin');",
        "changeSummary(m).text",
    )
    assert out.startswith("Saving asks an admin about Everyone and 1 group.")


def test_dialog_does_not_clear_declines_on_open():
    assert "markDeclinesSeen" not in DIALOG
    assert "group_id: groupId" in DIALOG
    assert "Dismiss" in DIALOG


def test_dialog_agent_copy():
    for line in (
        "Added by an admin · only an admin can remove it",
        "People in these groups can chat with this agent and read how it's set up. They can't change it.",
        "It answers with your data access, limited to what you attached.",
        " Approval also covers changes you make to this agent later.",
        "This agent is still a draft. People you share it with will see it as a draft.",
        "You can share with groups you're in. Need another team? Ask an admin.",
        "Will be withdrawn",
        "Will ask again",
        "Send request",
        "You can only share with groups you're in.",
        "You can't change sharing for this agent.",
        "Sharing couldn't be saved. Try again.",
        "Request withdrawn.",
        "Only you can use it now.",
    ):
        assert line in DIALOG, line


def test_the_group_list_opens_on_intent_not_on_focus():
    # The dialog focuses the search on open; a list dropping over the current
    # state before the owner has read it hid what they came to see.
    assert "els.search.addEventListener('focus'" not in DIALOG
    assert "els.search.addEventListener('click', function () { renderOptions(true); });" in DIALOG


def test_library_toasts_unchanged():
    assert "'Sharing updated'" in DIALOG and "'Sharing turned off'" in DIALOG
    assert re.search(r"isAgent\s*\?\s*agentToast", DIALOG)
