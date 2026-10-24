from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SEARCH_JS = ROOT / "app" / "web" / "static" / "js" / "global_search.js"

PAGES = [
    {"label": "New chat", "href": "/chat", "where": "Page", "keywords": "start conversation", "sub": ""},
    {"label": "Library", "href": "/library", "where": "Page", "keywords": "", "sub": ""},
    {"label": "What’s new", "href": "/whats-new", "where": "Help", "keywords": "changelog", "sub": ""},
    {"label": "People", "href": "/admin/users", "where": "Admin", "keywords": "users accounts", "sub": ""},
    {"label": "Activity › Audit log", "href": "/admin/activity", "where": "Admin", "keywords": "", "sub": ""},
]


def _groups(query: str, look: str = "", **state) -> list[dict]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    st = {"canChat": True, "askLabel": "Ask Agnes", "pages": PAGES, "chats": [], "agents": [], "asks": []}
    st.update(state)
    script = (
        "global.window = global;\n"
        + (
            "global.document = {documentElement: {dataset: {look: "
            + json.dumps(look)
            + "}}, getElementById: () => null};\n"
            if look
            else ""
        )
        + SEARCH_JS.read_text(encoding="utf-8")
        + "\nconst out = window.AgnesSearch.buildGroups("
        + json.dumps(query)
        + ", "
        + json.dumps(st)
        + ");\nconsole.log(JSON.stringify(out.map((g) => ({label: g.label, typed: !!g.typed, lead: !!g.lead, tagless: !!g.tagless, rows: g.rows.map((r) => ({title: r.title, href: r.href, ask: !!r.ask, where: r.where}))}))));"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _first_row(groups: list[dict]) -> dict:
    if groups[0]["typed"] and not groups[0]["lead"] and len(groups) > 1:
        return groups[1]["rows"][0]
    return groups[0]["rows"][0]


def test_an_exact_title_beats_asking_for_a_three_word_query():
    chats = [{"id": "c1", "title": "Q4 weighted pipeline", "message_count": 3}]
    groups = _groups("Q4 weighted pipeline", chats=chats)
    assert _first_row(groups)["title"] == "Q4 weighted pipeline"
    assert groups[0]["rows"][0]["ask"] is True, "asking stays one step above the match"


def test_a_question_with_no_matching_title_asks_first():
    groups = _groups("which deals slipped this quarter?")
    assert _first_row(groups)["ask"] is True
    assert _first_row(groups)["href"] == "/chat?q=which%20deals%20slipped%20this%20quarter%3F"


def test_a_short_query_offers_asking_above_the_results_but_opens_the_match():
    groups = _groups("library")
    assert _first_row(groups)["title"] == "Library"
    assert groups[0]["typed"] and groups[0]["rows"][0]["ask"] and not groups[0]["lead"]


def test_no_ask_row_without_chat():
    groups = _groups("which deals slipped this quarter?", canChat=False)
    assert all(not row["ask"] for g in groups for row in g["rows"])


def test_apostrophes_are_ignored_both_ways():
    for query in ("whats new", "what's new", "what’s new"):
        titles = [row["title"] for g in _groups(query) for row in g["rows"]]
        assert "What’s new" in titles, query


def test_keywords_find_a_page_by_another_name():
    titles = [row["title"] for g in _groups("users") for row in g["rows"]]
    assert "People" in titles


def test_title_matches_rank_above_description_matches():
    server = {
        "query": "rev",
        "library": [
            {
                "row": {
                    "key": "a",
                    "name": "Finance",
                    "description": "revenue tables",
                    "detail_path": "/catalog/p/finance",
                },
                "section": "Data packages",
            },
            {
                "row": {"key": "b", "name": "revenue-review", "description": "", "detail_path": "/marketplace/x"},
                "section": "Skills",
            },
        ],
    }
    library = next(g for g in _groups("rev", server=server) if g["label"] == "Library")
    assert [row["title"] for row in library["rows"]] == ["revenue-review", "Finance"]


def test_the_empty_state_leaves_out_background_runs():
    chats = [
        {"id": "r1", "title": "Nightly run", "message_count": 2, "unattended": True},
        {"id": "c1", "title": "Pipeline review", "message_count": 2},
    ]
    recent = next(g for g in _groups("", chats=chats) if g["label"] == "Recent chats")
    assert [row["title"] for row in recent["rows"]] == ["Pipeline review"]


def test_suggested_questions_carry_no_repeated_kicker():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    st = {
        "canChat": True,
        "askLabel": "Ask Agnes",
        "pages": [],
        "chats": [],
        "asks": [{"label": "Who has access?", "text": "Explain access", "area": "admin"}],
    }
    script = (
        "global.window = global;\n"
        + SEARCH_JS.read_text(encoding="utf-8")
        + "\nconst g = window.AgnesSearch.buildGroups('', "
        + json.dumps(st)
        + ");\nconsole.log(JSON.stringify(g[0].rows[0]));"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    row = json.loads(out.stdout.strip().splitlines()[-1])
    assert row["title"] == "Who has access?"
    assert row["kicker"] == ""
    assert row["href"] == "/chat?q=Explain%20access"


def test_knowledge_hits_open_their_own_page_but_only_on_this_site():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "global.window = global;\n"
        + SEARCH_JS.read_text(encoding="utf-8")
        + "\nconst h = window.AgnesSearch.knowledgeHref;\nconsole.log(JSON.stringify(["
        + "h({type: 'chunk', open: {path: '/library/notes/f/cf_1'}}),"
        + "h({type: 'chunk', open: {path: '//evil.example/x'}}),"
        + "h({type: 'table', table_id: 'orders'})]));"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == ["/library/notes/f/cf_1", "/library", "/catalog/t/orders"]


def test_the_group_holding_the_title_match_leads():
    agents = [{"id": "a1", "name": "Board Pack Writer", "description": "Drafts the monthly partner meeting pack"}]
    server = {
        "query": "Partner Meeting Pack",
        "artifacts": [{"id": "x1", "title": "Partner Meeting Pack: October", "owner_name": "Admin"}],
    }
    groups = _groups("Partner Meeting Pack", agents=agents, server=server)
    assert _first_row(groups)["title"] == "Partner Meeting Pack: October"
    assert [g["label"] for g in groups][1:3] == ["Artifacts", "Agents"]


def test_the_flyout_moves_focus_inside_when_it_opens():
    js = (ROOT / "app" / "web" / "static" / "js" / "rail_menu.js").read_text(encoding="utf-8")
    flyout = js.split("var flyout = wire({", 1)[1].split("});", 1)[0]
    assert "onOpen" in flyout and "first.focus()" in flyout


def test_a_query_with_only_the_ask_row_still_says_no_matches():
    js = SEARCH_JS.read_text(encoding="utf-8")
    assert 'rows.every((r) => r.ask)) setStatus("No matches.")' in js


def test_the_prefilled_question_leaves_the_address_bar():
    js = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text(encoding="utf-8")
    seeded = js.split('const _seededQ = new URLSearchParams(window.location.search).get("q");', 1)[1].split("_journeyEndAfterPaint", 1)[0]
    assert '_withoutQ.searchParams.delete("q")' in seeded
    assert "history.replaceState" in seeded


def test_admin_mode_suggests_admin_pages_when_idle():
    pages = PAGES + [
        {"label": "Overview", "href": "/admin", "where": "Admin", "keywords": "", "sub": ""},
        {"label": "Sync", "href": "/admin/sync", "where": "Admin", "keywords": "", "sub": "", "offnav": True},
    ]
    go_to = next(g for g in _groups("", admin=True, pages=pages) if g["label"] == "Go to")
    assert [row["title"] for row in go_to["rows"]] == ["People", "Overview"]
    app_go_to = next(g for g in _groups("", pages=pages) if g["label"] == "Go to")
    assert [row["title"] for row in app_go_to["rows"]] == ["New chat", "Library"]


ASKS = [
    {"label": "What can Agnes do for me?", "text": "a", "area": ""},
    {"label": "What data can I ask about?", "text": "b", "area": ""},
    {"label": "How do I ask a good question?", "text": "c", "area": ""},
    {"label": "How do I share a chat?", "text": "d", "area": "chats"},
    {"label": "How do agents work?", "text": "e", "area": "agents"},
    {"label": "How do I run an agent on a schedule?", "text": "f", "area": "agents"},
    {"label": "Who can see which data?", "text": "g", "area": "admin"},
]


def _picked(path: str, admin: bool) -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        "global.window = global;\n"
        + SEARCH_JS.read_text(encoding="utf-8")
        + "\nconst s = window.AgnesSearch;\nconsole.log(JSON.stringify(s.pickAsks("
        + json.dumps(ASKS)
        + ", s.areaFor("
        + json.dumps(path)
        + ", "
        + json.dumps(admin)
        + ")).map((a) => a.label)));"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_idle_questions_follow_the_page_you_are_on():
    assert _picked("/agents/schedules", False) == [
        "How do agents work?",
        "How do I run an agent on a schedule?",
        "What can Agnes do for me?",
    ]
    assert _picked("/chats", False) == ["How do I share a chat?", "What can Agnes do for me?", "What data can I ask about?"]
    assert _picked("/chat", False) == ["What can Agnes do for me?", "What data can I ask about?", "How do I ask a good question?"]
    assert _picked("/agents", True) == ["Who can see which data?"], "admin mode offers admin questions only"


def test_idle_questions_come_from_the_page_not_a_request():
    assert "/api/chat/suggestions" not in SEARCH_JS.read_text(encoding="utf-8")
    rail = (ROOT / "app" / "web" / "templates" / "_app_rail.html").read_text(encoding="utf-8")
    asks = rail.split("{% set _search_asks = [] %}", 1)[1].split("<dialog", 1)[0]
    assert asks.index("{% if can_chat %}") < asks.index("{{ _sq(")
    assert asks.index("{% if can_agent_profiles %}") < asks.index("How do agents work?")
    assert asks.index("{% if can_artifacts %}") < asks.index("How do artifacts work?")
    admin_gate = asks.index("{% if session.user.is_admin and 'member' not in dev_preview_on %}")
    assert admin_gate < asks.index("Who can see which data?")
    assert 'id="agnes-search-asks"' in rail


def test_admin_mode_puts_admin_pages_first_among_equal_matches():
    pages = PAGES + [
        {"label": "API tokens", "href": "/me/profile#tokens", "where": "Account", "keywords": "", "sub": ""},
        {"label": "People › Tokens", "href": "/admin/tokens", "where": "Admin", "keywords": "", "sub": ""},
        {"label": "Access keys", "href": "/keys", "where": "Page", "keywords": "tokens", "sub": ""},
    ]
    admin = next(g for g in _groups("tokens", admin=True, pages=pages) if g["label"] == "Pages")
    assert {row["href"]: row["where"] for row in admin["rows"]}["/keys"] == "Page"
    assert admin["rows"][0]["href"] == "/admin/tokens"
    nxt = next(g for g in _groups("tokens", look="next", admin=True, pages=pages) if g["label"] == "Places")
    assert {row["href"]: row["where"] for row in nxt["rows"]}["/keys"] == "Go to"
    app = next(g for g in _groups("tokens", pages=pages) if g["label"] == "Pages")
    assert app["rows"][0]["href"] == "/me/profile#tokens"


def test_a_suggested_question_is_sent_as_written():
    rail = (ROOT / "app" / "web" / "templates" / "_app_rail.html").read_text(encoding="utf-8")
    assert "{'label': label, 'text': label, 'area': area}" in rail, "the composer filled with a longer prompt than the row said"


def test_library_shortcuts_are_the_sections_this_person_has():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    data = {"tabs": [{"key": "knowledge", "sections": [{"key": "data_package", "label": "Data packages"}, {"key": "recipe", "label": "Recipes"}]}, {"key": "capabilities", "sections": [{"key": "skill", "label": "Skills"}]}]}
    script = (
        "global.window = global;\n"
        + SEARCH_JS.read_text(encoding="utf-8")
        + "\nconsole.log(JSON.stringify(window.AgnesSearch.librarySectionPages("
        + json.dumps(data)
        + ").map((p) => [p.label, p.href])));"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [
        ["Library › Data packages", "/library?section=data_package#lib-sec-data_package"],
        ["Library › Recipes", "/library?section=recipe#recipes"],
        ["Library › Skills", "/library?section=skill#lib-sec-skill"],
    ]
    rail = (ROOT / "app" / "web" / "templates" / "_app_rail.html").read_text(encoding="utf-8")
    unified = rail.split("{% if named_browse_destinations %}\n{{ _sp('Marketplace'", 1)[1].split("{% endif %}", 1)[0].split("{% else %}", 1)[1]
    assert "_sp('Marketplace'" not in unified, "this Library has no Marketplace; its browse view is the Not added yet filter"
    assert "Library › Not added yet" in unified
    assert "_sp('Library › Memory'" not in unified, "a fixed section list offered sections a member does not have"


def test_the_typed_question_sits_above_the_results():
    groups = _groups("inst", pages=PAGES + [{"label": "Instance settings", "href": "/admin/server-config", "where": "Admin", "keywords": "", "sub": ""}])
    assert groups[0]["typed"] and groups[0]["rows"][0]["title"] == "inst"
    assert _first_row(groups)["title"] == "Instance settings", "Enter still opens the best match"
    src = SEARCH_JS.read_text(encoding="utf-8")
    assert "groups[0].typed && !groups[0].lead && rows.length > 1 ? 1 : 0" in src
    assert "agnes-search-pinned" not in src


def _eval_search(expr: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = "global.window = global;\n" + SEARCH_JS.read_text(encoding="utf-8") + "\nconsole.log(JSON.stringify(" + expr + "));"
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_result_path_cannot_leave_the_site():
    paths = ["/library/x", "//evil.example", "/\\evil.example/p", "/a\\b", "/a\nb", "https://evil.example", "/ok?q=1#x"]
    got = _eval_search("" + json.dumps(paths) + ".map((p) => window.AgnesSearch.localPath(p))")
    assert got == ["/library/x", None, None, None, None, None, "/ok?q=1#x"]


def test_library_matches_rank_across_sections_and_keep_plugins_from_knowledge():
    data = {
        "tabs": [
            {"key": "knowledge", "sections": [{"key": "data_package", "label": "Data packages", "rows": [
                {"key": f"data_package:p{i}", "name": f"Sales pack {i}", "detail_path": f"/catalog/p/p{i}"} for i in range(6)
            ]}]},
            {"key": "capabilities", "sections": [{"key": "plugin", "label": "Plugins", "rows": [
                {"key": "plugin:m/revenue", "name": "revenue", "detail_path": "/marketplace/curated/m/revenue"},
                {"key": "plugin:m/bad", "name": "bad", "detail_path": "//evil.example"},
            ]}]},
        ]
    }
    knowledge = [
        {"type": "plugin", "id": "m/revenue", "name": "revenue", "marketplace_id": "m"},
        {"type": "plugin", "id": "m/forecast", "name": "forecast", "marketplace_id": "m"},
    ]
    got = _eval_search(
        "window.AgnesSearch.libraryMatches(" + json.dumps(data) + ", " + json.dumps(knowledge) + ", \"revenue\").map((m) => [m.row.name, m.row.detail_path, m.section])"
    )
    assert got[0] == ["revenue", "/marketplace/curated/m/revenue", "Plugins"], "a title match in a later section leads"
    assert len(got) == 6
    assert ["bad", "//evil.example", "Plugins"] not in got
    assert [g[0] for g in got].count("revenue") == 1, "a plugin both searches found is listed once"
    names = [g[0] for g in _eval_search(
        "window.AgnesSearch.libraryMatches(" + json.dumps(data) + ", " + json.dumps(knowledge) + ", \"forecast\").map((m) => [m.row.name])"
    )]
    assert names[0] == "forecast" and names.count("forecast") == 1, "a plugin only knowledge search found is added once"


def test_an_older_search_cannot_write_into_a_newer_one():
    src = SEARCH_JS.read_text(encoding="utf-8")
    run = src.split("function runServerSearch(query) {", 1)[1].split("\n  }\n", 1)[0]
    callbacks = run.split("const got =", 1)[1].split("Promise.allSettled", 1)[0]
    assert "server." not in callbacks, "a late response mutated the shared result of the next query"
    settled = run.split("Promise.allSettled", 1)[1]
    assert settled.index("if (mine !== generation) return;") < settled.index("server = {")
    assert "&limit=30" in run, "the first Library page held only five rows across every section"


def test_a_group_whose_heading_names_the_kind_drops_the_per_row_tag():
    chats = [{"id": "c1", "title": "Library cleanup", "message_count": 2}]
    groups = {g["label"]: g for g in _groups("library", chats=chats)}
    assert groups["Chats"]["tagless"] is True
    assert groups["Pages"]["tagless"] is False, "pages mix Page, Help, Account and Admin"
    assert "if (row.where && !group.tagless)" in SEARCH_JS.read_text(encoding="utf-8")
