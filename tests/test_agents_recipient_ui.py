"""Recipient side of agent sharing on /agents (TEAG-292 PR 2).

The pure renderers (via text, shared card, About callouts, reach rows) run
under node from the shipped template; wiring that needs a browser (the click
handlers, the fetches) is pinned on the source.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests.fixtures.agents_page.js_extract import extract_function, extract_var

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
PREVIEW = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_preview.js").read_text(encoding="utf-8")
SHELL = (ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js").read_text(encoding="utf-8")
PROFILE = (ROOT / "app" / "web" / "templates" / "profile.html").read_text(encoding="utf-8")
DOCS = (ROOT / "app" / "user_docs" / "agents.md").read_text(encoding="utf-8")

FNS = [
    "cardOf",
    "mayEdit",
    "isRecipient",
    "isPaused",
    "ownerLabel",
    "ownerFirstName",
    "viaGroupsText",
    "viaEveryone",
    "viaCardText",
    "sharedMetaHtml",
    "canChatWith",
    "callButtonHtml",
    "statusPill",
    "runStatusWords",
    "headerStatusPill",
    "possessive",
    "aboutCallout",
    "aboutStateCallout",
    "aboutViaLineHtml",
    "aboutToolsHtml",
    "reachAreaHtml",
    "reachInnerHtml",
    "aboutActionsHtml",
    "withheldCardLine",
    "metaLineHtml",
    "trailingControlHtml",
    "agentName",
    "agentMarkHtml",
    "attentionLineHtml",
    "agentCounts",
    "plannedSurfaces",
    "sharingSummary",
    "isSharedOrWaiting",
    "sharingStatusHtml",
    "sharingTip",
    "sharingChips",
    "sharingChip",
    "sharingChipHtml",
    "sharingFactHtml",
    "trailingControlHtml",
    "statusPill",
    "withheldCardLine",
    "agentCard",
    "ownedByHtml",
]


def _run(body: str, prelude: str = "") -> object:
    parts = [
        extract_var(SHELL, "ENTITIES"),
        extract_function(SHELL, "esc"),
        "var FACT_ICONS = { knowledge: '', tools: '', schedules: '', planned: '', sharing: '', lock: '', waiting: '', warning: '', chat: '', phone: '' };",
        "var SURFACE_DEFS = [];",
        "var AVA_SVG = '';",
        "var CHAT_ENABLED = true, CAN_CHAT = true, aboutPreview = false;",
        "var aboutReach = { id: null, state: 'idle', data: null };",
        "var runStatus = {};",
        "var AREA_ORDER = ['data', 'skills', 'connections', 'memory'];",
        "var AREA_LABEL = { data: 'Data', skills: 'Skills', connections: 'Connections', memory: 'Memory' };",
        prelude,
    ]
    for name in FNS:
        try:
            parts.append(extract_function(TEMPLATE, name))
        except AssertionError:
            continue
    parts.append(body)
    with tempfile.TemporaryDirectory(prefix="agents_recipient_ui_") as tmp:
        f = Path(tmp) / "h.js"
        f.write_text("\n".join(parts), encoding="utf-8")
        out = subprocess.run(["node", str(f)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _row(**over) -> dict:
    ownership = {
        "kind": "shared",
        "owner_name": "Dana Novak",
        "owner_active": True,
        "via_groups": [{"id": "g1", "name": "Sales Ops"}],
        "via_everyone": False,
    }
    ownership.update(over.pop("ownership", {}))
    row = {
        "id": "a1",
        "slug": "pipeline",
        "name": "Pipeline digest",
        "mine": False,
        "status": "ready",
        "card": {"status": "ready", "role": "Digests the pipeline", "counts": {}, "ownership": ownership},
    }
    row.update(over)
    return row


def _out(expr: str, row: dict | None = None, prelude: str = "") -> object:
    body = f"var a = {json.dumps(row or _row())}; process.stdout.write(JSON.stringify({expr}));"
    return _run(body, prelude)


@pytest.mark.parametrize(
    ("groups", "everyone", "expected"),
    [
        (["Sales Ops"], False, "via Sales Ops"),
        (["Sales Ops", "Finance"], False, "via Sales Ops and Finance"),
        (["Sales Ops", "Finance", "Legal"], False, "via Sales Ops +2"),
        ([], True, "shared with everyone"),
        (["Sales Ops"], True, "via Sales Ops"),  # a named group wins over Everyone
        ([], False, ""),
    ],
)
def test_via_text(groups, everyone, expected):
    row = _row(ownership={"via_groups": [{"id": n, "name": n} for n in groups], "via_everyone": everyone})
    assert _out("viaCardText(a)", row) == expected


def test_via_absent_when_the_backend_field_is_missing():
    row = _row()
    del row["card"]["ownership"]["via_groups"], row["card"]["ownership"]["via_everyone"]
    assert _out("viaCardText(a)", row) == ""
    assert "Dana Novak" in _out("sharedMetaHtml(a)", row)


def test_meta_line_names_owner_and_via_and_flags_a_deactivated_owner():
    html = _out("sharedMetaHtml(a)")
    assert "Dana Novak" in html and "via Sales Ops" in html
    gone = _out("sharedMetaHtml(a)", _row(ownership={"owner_active": False}))
    assert "Dana Novak (deactivated)" in gone


def test_shared_card_has_a_menu_slot_no_counts_and_chat_when_allowed():
    html = _out("agentCard(a)")
    assert 'data-ag-menu="a1"' in html
    assert "ag-facts" not in html and "ag-fact" not in html
    assert 'href="/chat?agent=pipeline"' in html
    assert "Draft" not in html


def test_shared_card_without_chat_access_has_no_chat_link():
    html = _out("agentCard(a)", prelude="CAN_CHAT = false;")
    assert "/chat?agent=" not in html
    assert _out("agentCard(a)", prelude="CHAT_ENABLED = false;").count("/chat?agent=") == 0


def test_shared_draft_wears_the_chip_and_unavailable_tools_a_warning_chip():
    row = _row(status="draft", tools_unavailable=[{"name": "x", "detail": "d"}])
    row["card"]["status"] = "draft"
    html = _out("agentCard(a)", row)
    assert "Draft · may still change" in html
    assert "1 tool isn't available to you" in html and "ag-warn-chip" in html


def test_list_bands_keep_shared_out_of_own_bands():
    m = re.search(r"function renderList\(\) \{(.*?)\n  \}", TEMPLATE, re.DOTALL)
    body = m.group(1)
    assert "var sharedIn = agents.filter(isRecipient)" in body
    assert "own.filter(function (a) { return cardOf(a).status === 'ready'; })" in body
    assert "own.filter(function (a) { return cardOf(a).status !== 'ready'; })" in body
    ready, shared, drafts = (body.index(x) for x in ("group('Ready'", "group('Shared with you'", "group('Drafts'"))
    assert ready < shared < drafts
    assert (
        "Built by colleagues. You can chat with them and see how they\\u2019re set up; only the owner can change them."
        in body
    )


def test_about_via_line_variants():
    assert _out("aboutViaLineHtml(a)") == "Shared with you by <b>Dana Novak</b> · via <b>Sales Ops</b>"
    ev = _row(ownership={"via_groups": [], "via_everyone": True})
    assert _out("aboutViaLineHtml(a)", ev) == "Shared with everyone by <b>Dana Novak</b>"
    dead = _row(ownership={"owner_active": False})
    assert "Dana Novak (deactivated)" in _out("aboutViaLineHtml(a)", dead)


def _callout_kinds(row, prelude=""):
    html = _out("aboutStateCallout(a)", row, prelude)
    return re.findall(r'data-ag-abt-callout="([a-z-]+)"', html)


def test_callouts_show_the_agent_state_and_always_the_chat_reason():
    draft = _row(status="draft", ownership={"owner_active": False})
    draft["card"]["status"] = "draft"
    assert _callout_kinds(draft, "CHAT_ENABLED = false;") == ["deactivated", "chat-off"]
    draft2 = _row()
    draft2["card"]["status"] = "draft"
    assert _callout_kinds(draft2, "CAN_CHAT = false;") == ["draft", "no-chat"]
    assert _callout_kinds(draft2) == ["draft"]
    assert _callout_kinds(_row(), "CHAT_ENABLED = false; CAN_CHAT = false;") == ["chat-off"]
    assert _callout_kinds(_row(), "CAN_CHAT = false;") == ["no-chat"]
    assert _callout_kinds(_row()) == []


def test_callout_copy():
    dead = _out("aboutStateCallout(a)", _row(ownership={"owner_active": False}))
    assert "Paused because Dana left. An admin can transfer it to someone or delete it." in dead
    assert "callout-b" not in dead
    off = _out("aboutStateCallout(a)", prelude="CHAT_ENABLED = false;")
    assert "Web chat is off on this instance" in off
    assert "Nobody can talk to agents here until an admin turns it on." in off
    nochat = _out("aboutStateCallout(a)", prelude="CAN_CHAT = false;")
    assert "None of your groups has web chat yet, so you can’t talk to this agent." in nochat


def test_admin_who_may_edit_a_granted_system_agent_is_not_a_recipient():
    admin = _row()
    admin["card"]["management"] = {"edit": {"available": True}}
    assert _out("isRecipient(a)", admin) is False
    assert _out("isRecipient(a)") is True
    assert _out("isRecipient(a)", _row(mine=True, ownership={"kind": "mine"})) is False


def test_owner_cards_follow_the_same_chat_gating_as_shared_cards():
    owner = _row(mine=True, ownership={"kind": "mine"})
    owner["card"]["sharing"] = None
    assert 'href="/chat?agent=pipeline"' in _out("agentCard(a)", owner)
    assert "/chat?agent=" not in _out("agentCard(a)", owner, "CAN_CHAT = false;")
    owner_draft = dict(owner, status="draft")
    assert "Continue" in _out("agentCard(a)", owner_draft, "CAN_CHAT = false;")


def test_call_needs_the_chat_grant_but_not_web_chat():
    """Voice tickets check only the person's chat grant, so an owner keeps Call
    on an instance with web chat switched off; Chat needs both."""
    voice = "var AgnesVoiceCall = { available: function () { return true; } };"
    owner = _row(mine=True, ownership={"kind": "mine"}, voice_enabled=True)
    owner["card"]["sharing"] = None
    chat_off = _out("agentCard(a)", owner, voice + "CHAT_ENABLED = false;")
    assert "data-ag-call=" in chat_off and "/chat?agent=" not in chat_off
    assert "data-ag-call=" not in _out("agentCard(a)", owner, voice + "CAN_CHAT = false;")
    shared = _row(voice_enabled=True)
    assert 'data-ag-call="a1"' in _out("agentCard(a)", shared, voice + "CHAT_ENABLED = false;")
    assert "data-ag-call=" not in _out("agentCard(a)", dict(shared, status="draft"), voice)


def test_chat_and_preview_are_disabled_when_the_caller_cannot_chat():
    ok = _out("aboutActionsHtml(a)")
    assert 'href="/chat?agent=pipeline"' in ok and "disabled" not in ok
    blocked = _out("aboutActionsHtml(a)", prelude="CAN_CHAT = false;")
    assert "href=" not in blocked and blocked.count("disabled") == 2


def test_reach_rows_hidden_phrase_open_ended_and_acts_as_owner():
    data = {
        "areas": [
            {"area": "memory", "open_ended": False, "items": [{"name": "Notes"}], "hidden_count": 0},
            {
                "area": "data",
                "open_ended": False,
                "items": [{"name": "Sales pipeline"}, {"name": "Churn"}],
                "hidden_count": 1,
                "hidden_label": "1 collection you can't see",
            },
            {"area": "skills", "open_ended": True, "items": [{"name": "Forecast"}], "hidden_count": 2},
        ],
        "acts_as_owner": [{"name": "Keboola"}],
    }
    prelude = f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(data)} }};"
    html = _out("reachInnerHtml(a)", prelude=prelude)
    assert "Sales pipeline · Churn · <span" in html and "1 collection you can&#39;t see" in html
    assert "2 items you can’t see" in html
    assert html.index("Data</div>") < html.index("Skills</div>") < html.index("Memory</div>")
    assert "Keboola acts as Dana" in html
    assert "Anything you change in Keboola through this agent is changed under Dana’s account." in html


def test_open_ended_agent_gets_a_callout_and_connections_merge_into_one_warning():
    data = {
        "areas": [{"area": "data", "open_ended": True, "items": [], "hidden_count": 0}],
        "acts_as_owner": [{"name": "Keboola"}, {"name": "Jira"}],
    }
    html = _out("reachInnerHtml(a)", prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(data)} }};")
    assert html.index('data-ag-abt-callout="open-ended"') < html.index("Data</div>")
    assert html.count('data-ag-abt-callout="acts-as"') == 1
    assert "Keboola, Jira act as Dana" in html
    narrowed = {
        "areas": [{"area": "data", "open_ended": False, "items": [{"name": "X"}], "hidden_count": 0}],
        "acts_as_owner": [],
    }
    assert "open-ended" not in _out(
        "reachInnerHtml(a)", prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(narrowed)} }};"
    )


def test_reach_empty_copy_depends_on_ready_or_draft():
    prelude = "aboutReach = { id: 'a1', state: 'ok', data: { areas: [], acts_as_owner: [] } };"
    ready = _out("reachInnerHtml(a)", prelude=prelude)
    assert "Nothing is attached yet, so it can’t read data." in ready
    assert "limited to" not in ready
    draft = _row()
    draft["card"]["status"] = "draft"
    assert "Nothing is attached to this agent yet." in _out("reachInnerHtml(a)", draft, prelude)


def test_hidden_acts_as_owner_connections_get_a_warning_and_degrade_when_absent():
    base = {"areas": [], "acts_as_owner": []}
    one = _out(
        "reachInnerHtml(a)",
        prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(dict(base, acts_as_owner_hidden=1))} }};",
    )
    assert "1 connection you can’t see acts as Dana" in one
    assert "Anything changed through it is changed under Dana’s account." in one
    many = _out(
        "reachInnerHtml(a)",
        prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(dict(base, acts_as_owner_hidden=3))} }};",
    )
    assert "3 connections you can’t see act as Dana" in many
    absent = _out("reachInnerHtml(a)", prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(base)} }};")
    assert "you can’t see act" not in absent and "acts-as-hidden" not in absent


def test_who_line_for_a_deactivated_owner_says_nobody_can_change_it():
    src = re.search(r"function renderAbout\(a\) \{(.*?)\n  \}\n", TEMPLATE, re.DOTALL).group(1)
    assert "Nobody can change it while ' + esc(first) + '’s account is deactivated." in src


def test_reach_loading_and_error_states():
    loading = _out("reachInnerHtml(a)", prelude="aboutReach = { id: 'a1', state: 'loading', data: null };")
    assert "data-ag-abt-reach-loading" in loading
    err = _out("reachInnerHtml(a)", prelude="aboutReach = { id: 'a1', state: 'error', data: null };")
    assert "Couldn’t load what this agent can reach. Reload to try again." in err


def test_tools_unavailable_callout():
    row = _row(tools_unavailable=[{"source_name": "Jira", "name": "create_issue", "detail": "owner kept it"}])
    html = _out("aboutToolsHtml(a)", row)
    assert "1 tool isn’t available to you" in html
    assert "Jira · <code>create_issue</code>: owner kept it" in html
    row["tools_unavailable"].append({"source_name": "Jira", "name": "x", "reason": "no_grant"})
    assert "2 tools aren’t available to you" in _out("aboutToolsHtml(a)", row)


def test_recipient_open_never_reaches_the_builder_conversation():
    m = re.search(r"function openBuilder\(id, opts\) \{(.*?)\n  \}\n", TEMPLATE, re.DOTALL)
    body = m.group(1)
    branch = body.split("if (isRecipient(opened)) {", 1)[1].split("\n    }\n", 1)[0]
    assert "loadReach(opened)" in branch and "renderBuilder()" in branch and "return;" in branch
    assert "restoreConversation" not in branch
    assert "baseline = null;" in branch and "AgentVoice.close();" in branch
    assert body.index("isRecipient(opened)") < body.index("restoreConversation(id)")
    rb = re.search(r"function renderBuilder\(\) \{(.*?)\n  \}\n", TEMPLATE, re.DOTALL).group(1)
    assert rb.index("renderAbout(a)") < rb.index("BuilderShell.workspace")


def test_about_has_no_form_or_builder_surface():
    about = re.search(r"function renderAbout\(a\) \{(.*?)\n  \}\n", TEMPLATE, re.DOTALL).group(1)
    for banned in (
        "BuilderShell.workspace",
        "BuilderShell.tabs",
        "<input",
        "<textarea",
        "data-ag-add",
        "restoreConversation",
    ):
        assert banned not in about
    assert "/api/v1/agents/' + encodeURIComponent(id) + '/reach" in TEMPLATE
    assert "How it’s instructed" in about and "<details" in about
    assert "Only ' + esc(first) + ' can change it. Changes ' + esc(first) + ' makes reach you right away." in about


def test_preview_error_copy_does_not_promise_saved_work_to_a_recipient():
    for name in ("not_configured", "chat_disabled", "chat_access_denied"):
        script = (
            "global.window = {}; require(process.argv[2]);"
            f"var f = window.BuilderPreview.errorCopy;"
            f"process.stdout.write(JSON.stringify([f('', '{name}', null, null, true), f('', '{name}', null, null, false)]));"
        )
        with tempfile.TemporaryDirectory() as tmp:
            h = Path(tmp) / "h.js"
            h.write_text(script, encoding="utf-8")
            out = subprocess.run(
                ["node", str(h), str(ROOT / "app/web/static/js/components/builder_preview.js")],
                capture_output=True,
                text=True,
                check=True,
            )
        recipient, owner = json.loads(out.stdout)
        assert "saved" not in recipient
        assert "saved" in owner
        if name == "chat_disabled":
            assert (
                recipient
                == "Web chat is off on this instance. Nobody can talk to agents here until an admin turns it on."
            )
            assert "—" not in owner


def test_profile_agent_rows_link_to_the_about_page():
    assert 'resource_type === "agent"' in PROFILE and '"/agents?open=" + encodeURIComponent(it.resource_id)' in PROFILE


def test_user_docs_describe_what_recipients_see():
    assert "Shared with you" in DOCS and "About" in DOCS and "Draft · may still change" in DOCS


def test_open_ended_heading_drops_limited_to():
    data = {"areas": [{"area": "data", "open_ended": True, "items": [], "hidden_count": 0}], "acts_as_owner": []}
    html = _out("reachInnerHtml(a)", prelude=f"aboutReach = {{ id: 'a1', state: 'ok', data: {json.dumps(data)} }};")
    assert html.strip() and "limited to" not in html


def test_paused_agent_pill_card_and_about_chat():
    dead = _row(ownership={"owner_active": False})
    assert "Unavailable" in _out("statusPill(a)", dead) and "Ready" not in _out("statusPill(a)", dead)
    card = _out("agentCard(a)", dead)
    assert "Unavailable" in card and "/chat?agent=" not in card
    about = _out("aboutActionsHtml(a)", dead)
    assert "href=" not in about and about.count("disabled") == 2
    assert "Dana Novak (deactivated)" in _out("sharedMetaHtml(a)", dead)


def test_reach_marks_a_failed_resolution_unavailable(monkeypatch):
    from app.services import agent_recipient_reach as reach

    def boom(*args, **kwargs):
        raise RuntimeError("preview down")

    monkeypatch.setattr(reach.preview_svc, "build_share_preview", boom)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    out = reach.build_recipient_reach({"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False)
    assert out["unavailable"] is True and out["areas"] == []


def test_unresolved_area_reads_as_unchecked_not_empty():
    area = {
        "area": "data",
        "open_ended": False,
        "items": [],
        "hidden_count": 0,
        "hidden_label": None,
        "unresolved": True,
    }
    prelude = f"aboutReach = {{ id: 'a1', state: 'ok', data: {{ areas: [{json.dumps(area)}], acts_as_owner: [] }} }};"
    html = _out("reachInnerHtml(a)", prelude=prelude)
    assert "data-ag-abt-reach-unresolved" in html
    assert "data-ag-abt-reach-empty" not in html


def test_reach_keeps_unresolved_marker_and_owned_collections_visible(monkeypatch):
    from app.services import agent_recipient_reach as reach

    items = [
        {"area": "data", "type": "collection", "id": "c-own", "name": "Mine"},
        {"area": "data", "type": "collection", "id": "c-other", "name": "Other"},
        {"area": "skills", "type": "skill", "id": "s1", "name": "S"},
    ]
    built = {"items": items, "everything_areas": [], "unresolved_areas": ["skills"]}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    monkeypatch.setattr("app.auth.access.accessible_collection_ids", lambda user, conn=None: frozenset({"c-own"}))
    out = reach.build_recipient_reach({"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False)
    by_area = {a["area"]: a for a in out["areas"]}
    assert by_area["skills"]["unresolved"] is True
    assert [i["name"] for i in by_area["data"]["items"]] == ["Mine"]
    assert by_area["data"]["hidden_count"] == 1


def test_reach_counts_attached_data_that_no_longer_exists(monkeypatch):
    from app.services import agent_recipient_reach as reach

    built = {"items": [], "everything_areas": [], "unresolved_areas": []}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: type(
            "A", (), {"get_scope": lambda self, agent_id: [{"item_type": "data_package", "item_id": "p-live"}]}
        )(),
    )
    monkeypatch.setattr(
        "app.api.agents_builder_shared._classify_knowledge",
        lambda ids: [("data_package", i) for i in ids if i == "p-live"],
    )
    agent = {"id": "a1", "owner_user_id": "u1", "knowledge": json.dumps(["p-gone", "p-live"])}
    out = reach.build_recipient_reach(agent, caller_id="u2", caller_is_admin=False)
    assert out["missing"] == 1


def _worded_reach() -> dict:
    from app.services.agent_recipient_reach import acts_as_words, reach_words

    return {
        "areas": [
            {
                "area": "data",
                "open_ended": False,
                "access": "owner",
                "heading": reach_words("owner", "Dana", False),
                "items": [{"name": "Sales pipeline"}],
                "hidden_count": 0,
            },
            {
                "area": "skills",
                "open_ended": True,
                "access": "owner",
                "heading": reach_words("owner", "Dana", True),
                "items": [{"name": "Forecast"}],
                "hidden_count": 0,
            },
            {
                "area": "connections",
                "open_ended": False,
                "access": "owner",
                "heading": reach_words("owner", "Dana", False),
                "items": [
                    {
                        "name": "Keboola",
                        "acts_as_owner": True,
                        "owner_state": "ok",
                        "acts_as_sentence": acts_as_words("Keboola", "Dana"),
                    },
                    {"name": "Jira"},
                ],
                "hidden_count": 0,
            },
        ],
        "acts_as_owner": [{"name": "Keboola"}],
    }


def test_reach_words_are_the_shared_sentences():
    from app.services.agent_recipient_reach import acts_as_words, reach_words

    assert reach_words("owner", "Dana", False) == "your access, within what Dana attached"
    assert reach_words("owner", "Dana", True) == "anything you and Dana can both reach"
    assert reach_words("viewer", "Dana", False) == "sign in as you"
    assert reach_words("owner", "Thomas", True) == "anything you and Thomas can both reach"
    assert acts_as_words("Keboola", "Dana") == (
        "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account."
    )


def test_reach_words_match_the_shared_fixture():
    from app.services.agent_recipient_reach import REACH_TEMPLATES

    shared = ROOT / "web/src/features/agents-list/reachWords.json"
    assert REACH_TEMPLATES == json.loads(shared.read_text(encoding="utf-8"))


def test_acts_as_words_say_when_the_owners_side_is_broken():
    from app.services.agent_recipient_reach import acts_as_words

    expected = "Keboola isn’t connected on Dana’s side, so runs that need it fail."
    assert acts_as_words("Keboola", "Dana", "expired") == expected
    assert acts_as_words("Keboola", "Dana", "not_connected") == expected


def test_acts_as_words_name_the_connection_the_way_its_chip_does():
    from app.services.agent_recipient_reach import acts_as_words

    assert acts_as_words("keboola-prod", "Dana").startswith("Keboola prod uses Dana’s account")
    assert acts_as_words("crm-api", "Dana", "expired").startswith("CRM API isn’t connected")
    assert acts_as_words("Keboola", "Dana").startswith("Keboola uses")


def _reach_with_owner_connection(monkeypatch, owner_states):
    from app.services import agent_recipient_reach as reach

    items = [
        {"area": "connections", "type": "connection", "id": "kbc", "name": "Keboola", "acts_as_owner": True},
        {"area": "connections", "type": "connection", "id": "jira", "name": "Jira"},
    ]
    built = {"items": items, "everything_areas": [], "unresolved_areas": []}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    users = type(
        "U",
        (),
        {
            "get_info_by_ids": lambda self, ids: {"u1": {"name": "Dana Novak"}},
            "get_by_id": lambda self, uid: {"id": uid} if uid == "u1" else None,
        },
    )()
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("app.api.mcp_policy.visible_mcp_source_ids", lambda caller, ids: frozenset(ids))
    monkeypatch.setattr(reach, "_openable_sources", lambda viewer: frozenset())

    def states(user):
        if user.get("id") != "u1":
            return {"jira": "connected"}
        if isinstance(owner_states, Exception):
            raise owner_states
        return owner_states

    monkeypatch.setattr("app.services.per_user_connections.connection_state_by_source", states)
    out = reach.build_recipient_reach(
        {"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False, viewer={"id": "u2"}
    )
    return {i["name"]: i for i in out["areas"][0]["items"]}


@pytest.mark.parametrize(
    ("owner_states", "state", "sentence"),
    [
        (
            {"kbc": "connected"},
            "ok",
            "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account.",
        ),
        ({"kbc": "expired"}, "expired", "Keboola isn’t connected on Dana’s side, so runs that need it fail."),
        (
            {"kbc": "sign_in_needed"},
            "not_connected",
            "Keboola isn’t connected on Dana’s side, so runs that need it fail.",
        ),
        ({}, "not_connected", "Keboola isn’t connected on Dana’s side, so runs that need it fail."),
    ],
)
def test_acts_as_items_carry_the_owners_connection_state(monkeypatch, owner_states, state, sentence):
    items = _reach_with_owner_connection(monkeypatch, owner_states)
    assert items["Keboola"]["owner_state"] == state
    assert items["Keboola"]["acts_as_sentence"] == sentence
    assert "owner_state" not in items["Jira"] and "acts_as_sentence" not in items["Jira"]


def test_an_unreadable_owner_connection_reads_as_the_plain_acts_as_sentence(monkeypatch):
    items = _reach_with_owner_connection(monkeypatch, RuntimeError("connections store down"))
    assert "owner_state" not in items["Keboola"]
    assert items["Keboola"]["acts_as_sentence"] == (
        "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account."
    )
