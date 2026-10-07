"""Guard tests for the grouped `/admin` sidebar (`_admin_nav.html`).

(a) Inventory-driven coverage: every ``require_admin``-gated, template-
    rendering GET route registered in ``app/web/router.py`` must be
    reachable from an entry in ``app/web/admin_nav.py`` — the seven
    ``ADMIN_NAV_SECTIONS`` or the ``ADMIN_NAV_HOME`` row. A future admin
    page shipped without a nav entry fails this test — that is the point.
(b) Active-state: visiting a page marks its own nav row active, and only
    that one. The hub row is active on ``/admin`` EXACTLY, never as a
    prefix, or the column would show two active rows on every admin page.
(c) The sidebar renders for admins on admin pages only — never for a
    non-admin (403 before the template body even runs), and never on a
    non-admin page.
(d) Section disclosure: the section containing the current page renders
    expanded server-side (no ``hidden`` on its body, ``aria-expanded="true"``
    on its header); every other section renders collapsed. This is what
    keeps first paint honest — a client-side-only default would flash the
    full ~31-row list before JS could collapse it.
(e) The column does NOT collapse. The whole-sidebar toggle, its 56px icon
    strip, the per-section hover flyouts and the stored preference behind
    them are retired — the rail beside it owns collapse/expand for the
    window, and two collapsible columns made "how do I get back?" a
    two-step puzzle. ``TestAdminNavDoesNotCollapse`` pins that, since the
    pieces reappear one accessor at a time if nothing watches.
(f) The rail's Admin row is one plain link to ``/admin`` on every page —
    the data-driven area flyout it used to open is gone, along with the
    second, drifted copy of the admin inventory that fed it.
"""

from __future__ import annotations

from pathlib import Path
import re

from app.web.spa import load_spa_routes
from app.web.admin_nav import (
    ADMIN_NAV_HOME,
    ADMIN_NAV_REQUESTS,
    ADMIN_NAV_OFFNAV,
    ADMIN_NAV_SECTIONS,
    resolve_active_href,
    resolve_active_section_key,
    resolve_home_active,
    resolve_requests_active,
    resolve_section_tabs,
)

ROUTER_SRC = Path("app/web/router.py").read_text(encoding="utf-8")
# Admin pages whose routes are NOT declared in the web router. `/admin/chat` is
# a content-negotiated JSON/HTML route on a router with its own
# `prefix="/admin/chat"`, so neither `_ROUTE_RE` nor the path literal appears
# in ROUTER_SRC. It became a nav entry when /admin's card grid was replaced by
# the dashboard (the grid was the only place it was linked from), so the
# reverse guard below has to know it exists or it reads as a dead link.
# Add a module here only when it genuinely serves an admin PAGE.
_EXTERNAL_ADMIN_ROUTE_MODULES = ("app/api/admin_chat.py",)
RAIL_CSS = Path("app/web/static/css/rail.css").read_text(encoding="utf-8")
RAIL_HTML = Path("app/web/templates/_app_rail.html").read_text(encoding="utf-8")
# The bottom-docked filter toolbar — fixed chrome the rail's peek has to
# outrank; read here so the guard compares the two z-indexes for real
# instead of pinning a literal that can drift on either side.
FILTER_TOOLBAR_CSS = Path("app/web/static/css/filter_toolbar.css").read_text(encoding="utf-8")
ADMIN_NAV_JS = Path("app/web/static/js/admin/admin_nav.js").read_text(encoding="utf-8")
RAIL_TOGGLE_JS = Path("app/web/static/js/rail_toggle.js").read_text(encoding="utf-8")
RAIL_MENU_JS = Path("app/web/static/js/rail_menu.js").read_text(encoding="utf-8")
ADMIN_NAV_HTML = Path("app/web/templates/_admin_nav.html").read_text(encoding="utf-8")

# Routes deliberately outside the sidebar's scope — see admin_nav.py's module
# docstring for why each is excluded.
_OUT_OF_SCOPE_PATHS = {
    # NOTE: "/admin" is deliberately NOT here — the hub is the sidebar's first
    # row (ADMIN_NAV_HOME), so it is covered like every other page.
    "/admin/studio",  # get_current_user, not require_admin — a different surface
    "/admin/studio/{domain}",  # ditto
    "/admin/usage",  # redirect -> /admin/telemetry
    "/admin/grants",  # redirect -> /admin/access
    "/admin/scheduler-runs",  # redirect -> /admin/activity
    "/admin/agent-prompt",  # redirect -> /admin/prompts
    "/admin/workspace-prompt",  # redirect -> /admin/prompts
}

_ROUTE_RE = re.compile(r'@router\.get\("(/admin[^"]*)"')


def _admin_get_routes() -> list[tuple[str, str]]:
    """``(path, function_body)`` for every ``@router.get("/admin...")`` in
    the web router — the function body is the source from the decorator to
    the next ``@router.`` (or ``def `` at column 0), enough to sniff
    ``require_admin`` + whether it renders a template vs. a bare redirect."""
    lines = ROUTER_SRC.split("\n")
    routes: list[tuple[str, str]] = []
    for i, line in enumerate(lines):
        m = _ROUTE_RE.search(line)
        if not m:
            continue
        path = m.group(1)
        j = i + 1
        body_lines: list[str] = []
        while j < len(lines):
            nxt = lines[j]
            if nxt.startswith("@router.") or nxt.startswith("def ") or nxt.startswith("async def "):
                # Stop once we've reached the NEXT route (only if we've
                # already consumed this route's own `def` line).
                if body_lines and any("def " in bl for bl in body_lines):
                    break
            body_lines.append(nxt)
            j += 1
            if len(body_lines) > 120:
                break
        routes.append((path, "\n".join(body_lines)))
    return routes


_PREFIX_RE = re.compile(r'APIRouter\(\s*prefix="(/admin[^"]*)"')
_SUBPATH_RE = re.compile(r'@(?:\w+)\.get\("([^"]*)"')


def _external_admin_route_literals() -> set[str]:
    """Admin route paths declared outside `app/web/router.py`.

    Reads each module in `_EXTERNAL_ADMIN_ROUTE_MODULES`, joins its router
    prefix onto each GET sub-path, and returns the resulting literals. Only
    feeds the REVERSE guard (is this nav href real?) — the forward guard
    stays scoped to the web router, whose job is catching a new PAGE shipped
    without a nav entry.
    """
    out: set[str] = set()
    for mod in _EXTERNAL_ADMIN_ROUTE_MODULES:
        src = Path(mod).read_text(encoding="utf-8")
        prefix_m = _PREFIX_RE.search(src)
        if not prefix_m:
            continue
        prefix = prefix_m.group(1)
        out.add(prefix)
        for sub in _SUBPATH_RE.findall(src):
            out.add((prefix + sub).rstrip("/") or prefix)
    return out


def _is_admin_gated(body: str) -> bool:
    return "require_admin" in body


def _renders_template(body: str) -> bool:
    return "templates.TemplateResponse(" in body


def _in_scope_admin_page_routes() -> list[str]:
    """Every GET ``/admin/...`` route that is admin-gated, renders a
    template (not a bare redirect), and isn't explicitly out of scope."""
    out = []
    for path, body in _admin_get_routes():
        if path in _OUT_OF_SCOPE_PATHS:
            continue
        if _is_admin_gated(body) and _renders_template(body):
            out.append(path)
    return out


def _route_literal_prefix(path: str) -> str:
    """The literal (non-templated) portion of a route path, e.g.
    ``/admin/users/{user_id}`` -> ``/admin/users``."""
    return path.split("{")[0].rstrip("/")


def _section_entries(section: dict) -> list[dict]:
    """A section's navigable children in EITHER tier — its ``tabs`` (a
    destination: one page with a tab strip) or its ``items`` (a legacy
    disclosure group). Mirrors ``admin_nav._section_entries`` so the guards
    walk exactly what the sidebar and the tab strip render between them."""
    return section.get("tabs") or section.get("items") or []


def _all_nav_prefixes() -> list[str]:
    # The hub row first — it is a nav entry like any other now, just one that
    # lives above the sections rather than inside one.
    prefixes = [ADMIN_NAV_HOME["href"], *ADMIN_NAV_REQUESTS["match"]]
    for section in ADMIN_NAV_SECTIONS:
        # A tabless destination (Access) carries its own `match` and has no
        # children, so the section's own prefixes count too.
        prefixes.extend(section.get("match") or [])
        for entry in _section_entries(section):
            prefixes.extend(entry["match"])
    # Pages deliberately in neither tier, each with a recorded reason for where
    # it IS reached from (see ADMIN_NAV_OFFNAV). Counted as covered so the guard
    # stays a coverage check rather than a nav-shape check — but an entry has to
    # be added to that list by hand, which is the point.
    prefixes.extend(entry["href"] for entry in ADMIN_NAV_OFFNAV)
    return prefixes


def _rail_admin_menu(text: str) -> str:
    return text.split('class="rail-nav rail-admin-nav"', 1)[1].split('class="rail-overflow"', 1)[0]


def _active_labels(menu: str) -> list[str]:
    found = []
    for cls, body in re.findall(r'<a class="([^"]*)"[^>]*>(.*?)</a>', menu, re.S):
        if "on" not in cls.split():
            continue
        label = re.search(r'class="(?:rail-i-label|rail-admin-group__label)">([^<]+)<', body)
        if label:
            found.append(label.group(1).strip())
    return found


class TestAdminNavInventoryCoverage:
    def test_finds_a_realistic_number_of_admin_page_routes(self) -> None:
        """Sanity check on the parser itself — if this drops to near-zero
        the regex/route-walking above broke silently and the coverage test
        below would pass vacuously."""
        routes = _in_scope_admin_page_routes()
        assert len(routes) >= 25, routes

    def test_every_admin_page_route_has_a_nav_entry(self) -> None:
        prefixes = _all_nav_prefixes()
        uncovered = []
        for path in _in_scope_admin_page_routes():
            literal = _route_literal_prefix(path)
            hit = any(literal == p or literal.startswith(p + "/") or p == literal for p in prefixes)
            if not hit:
                uncovered.append(path)
        assert not uncovered, (
            f"admin page route(s) with no sidebar entry in app/web/admin_nav.py::ADMIN_NAV_SECTIONS: {uncovered}"
        )

    def test_every_nav_href_is_a_real_admin_route(self) -> None:
        """The reverse direction: a nav entry pointing at a URL the router
        doesn't serve would be a dead link in the sidebar."""
        routes = {p for p, _ in _admin_get_routes()}
        route_literals = {_route_literal_prefix(p) for p in routes}
        route_literals |= _external_admin_route_literals()
        route_literals |= {r.path for r in load_spa_routes() if r.spa}
        dead = []
        hrefs = []
        for section in ADMIN_NAV_SECTIONS:
            # A destination row is a link too — a dead one is worse than a dead
            # item, since it is the only way into the whole section.
            if section.get("href"):
                hrefs.append(section["href"])
            hrefs.extend(entry["href"] for entry in _section_entries(section))
        hrefs.extend(entry["href"] for entry in ADMIN_NAV_OFFNAV)
        for href in hrefs:
            # A tab may address a LENS on a page rather than a page of its own
            # (`/admin/access?lens=simulate`). The router serves the path; the
            # query only picks which pane opens, so the query is not part of
            # what "is this a real route" asks.
            path = href.split("?", 1)[0]
            if path not in route_literals and path not in routes:
                dead.append(href)
        assert not dead, f"nav entr(ies) point at a URL with no matching router route: {dead}"

    def test_a_destination_row_lands_on_its_own_first_tab(self) -> None:
        """Clicking the sidebar row and clicking the strip's first tab must go
        to the same place. They are two affordances for one destination, and a
        row that lands somewhere the strip then marks as "not this tab" is the
        column and the page disagreeing about where you are."""
        for section in ADMIN_NAV_SECTIONS:
            tabs = section.get("tabs")
            if not tabs:
                continue
            assert section["href"] == tabs[0]["href"], section["key"]

    def test_no_section_is_both_tiers(self) -> None:
        """`tabs` and `items` are the two shapes a section can take and the
        template branches on which is present — carrying both would render one
        and silently orphan the other's pages."""
        for section in ADMIN_NAV_SECTIONS:
            assert not (section.get("tabs") and section.get("items")), section["key"]

    def test_offnav_pages_record_where_they_are_reached_from(self) -> None:
        """The escape hatch has to stay expensive to use: an entry without a
        stated door is just the coverage guard switched off for one page."""
        for entry in ADMIN_NAV_OFFNAV:
            assert entry.get("reached_from"), entry
            assert entry["href"].startswith("/admin/"), entry

    def test_offnav_pages_have_a_literal_door_in_some_template(self) -> None:
        """`reached_from` is prose; this checks the door is real. An off-nav
        page's href must appear as a literal `href` in at least one template
        or static script — the one place a click can actually start from.

        The gap this closes: `/admin/extraction` shipped with
        ``reached_from: "… — pending"`` and no link anywhere, and the prose
        check above was satisfied. A page whose only door is a promise is a
        page reachable by typed URL, which is the exact failure this
        inventory exists to make impossible."""
        corpus = "\n".join(
            path.read_text(encoding="utf-8")
            for root in (Path("app/web/templates"), Path("app/web/static/js"))
            for path in root.rglob("*")
            if path.suffix in (".html", ".js")
        )
        doorless = [
            entry["href"]
            for entry in ADMIN_NAV_OFFNAV
            if f'href="{entry["href"]}"' not in corpus and f"href='{entry['href']}'" not in corpus
        ]
        assert not doorless, (
            "off-nav page(s) with no literal href in any template/script — "
            f"the recorded door is a promise, not a link: {doorless}"
        )

    def test_exactly_the_decided_sections_in_order(self) -> None:
        """The IA is a decision, not a projection — pin the section
        keys/labels and their order so a future edit that reshuffles them
        (or quietly drops one) fails loudly.

        The shape is the admin redesign's: three INTENT sections first
        (People, Data, Access — get people in, get data in, get the data to
        the people), then the maintenance half behind the divider (Content,
        Instance, Activity).

        `library` keeps its KEY with a "Content" label on purpose: the key is
        the localStorage collapse anchor, and the old label collided with the
        analyst Library while meaning marketplaces/moderation/curation (the
        2026-08-18 IA investigation's F8)."""
        assert [(s["key"], s["label"]) for s in ADMIN_NAV_SECTIONS] == [
            ("people", "People"),
            ("data", "Data"),
            ("access", "Access"),
            ("library", "Content"),
            ("instance", "Instance"),
            ("activity", "Activity"),
        ]

    def test_the_two_halves_are_labelled(self) -> None:
        """The manage/maintain split is part of the pinned IA: exactly two
        sections carry `divider_before` — the first of each half — and each
        carries the half's WORDING, so neither the label text nor which row it
        sits above can drift into the template."""
        labelled = [(s["key"], s["divider_before"]) for s in ADMIN_NAV_SECTIONS if s.get("divider_before")]
        assert labelled == [("people", "Manage"), ("library", "Maintain")]

    def test_every_section_has_a_distinct_key_and_icon(self) -> None:
        keys = [s["key"] for s in ADMIN_NAV_SECTIONS]
        icons = [s["icon"] for s in ADMIN_NAV_SECTIONS]
        assert len(keys) == len(set(keys)), keys
        assert all(icons), "every section must carry an icon name for the collapsed rail"


class TestAdminNavHalfLabels:
    """Both halves of the column are named on screen. The inventory pin above
    is the decision; this is the rendering of it."""

    def test_both_dividers_render_in_order_below_the_hub_row(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        nav = _rail_admin_menu(resp.text)
        labels = re.findall(r'<div class="rail-admin-nav__label"[^>]*><span>([^<]+)</span>', nav)
        assert labels == ["Manage", "Maintain"], labels
        assert nav.index('href="/admin"') < nav.index("rail-admin-nav__label")
        assert nav.index("rail-admin-nav__label") < nav.index('href="/admin/users"')

class TestAdminNavActiveState:
    def test_active_href_resolves_own_section_item(self) -> None:
        assert resolve_active_href("/admin/users") == "/admin/users"
        # Access has no child entries at all now — no tabs, no items — so
        # there is no entry href to return. The sidebar row lights off
        # `resolve_active_section_key`, which is what a destination without
        # children has always relied on.
        assert resolve_active_href("/admin/access") is None
        assert resolve_active_href("/admin/tokens") == "/admin/tokens"

    def test_active_href_follows_detail_pages_to_the_parent_entry(self) -> None:
        assert resolve_active_href("/admin/users/abc123") == "/admin/users"
        assert resolve_active_href("/admin/mcp-tools/tool1/grants") == "/admin/mcp-sources"
        # `/admin/groups/{id}` is a REDIRECT, not a page, so it resolves the
        # way `/admin/grants` does: the section lights, no tab claims it.
        # See test_access_and_its_legacy_url_light_the_access_row.
        assert resolve_active_section_key("/admin/groups/grp-1") == "access"
        assert resolve_active_href("/admin/groups/grp-1") is None

    def test_active_href_does_not_confuse_parent_and_child_sections(self) -> None:
        """/admin/store (the moderation hub) and /admin/store/submissions
        each carry their own row — a sub-page must not also leave its
        parent lit."""
        assert resolve_active_href("/admin/store") == "/admin/store"
        assert resolve_active_href("/admin/store/submissions") == "/admin/store/submissions"
        assert resolve_active_href("/admin/store/submissions/sub-1") == "/admin/store/submissions"
        # Lint no longer has a row of its own (ADMIN_NAV_OFFNAV — it is reached
        # from the Submissions toolbar), so longest-prefix correctly falls back
        # to its parent instead of lighting nothing. That is the fallback
        # working, not the confusion this test guards against: the rule is that
        # a sub-page must not leave its parent lit ON TOP of its own row, and
        # lint has no own row to compete with.
        assert resolve_active_href("/admin/store/lint") == "/admin/store"

    def test_hub_page_has_no_active_section(self) -> None:
        assert resolve_active_href("/admin") is None

    def test_access_and_its_legacy_url_light_the_access_row(self) -> None:
        """`/admin/access` is the section's only page; `/admin/grants` and
        both `/admin/groups` URLs 308 onto it. All of them light Access —
        a redirect is still a path something may have to resolve."""
        assert resolve_active_section_key("/admin/access") == "access"
        assert resolve_active_section_key("/admin/groups") == "access"
        # The redirect carries no tab of its own, so it lands on the section
        # via the section's own `match` rather than a child's.
        assert resolve_active_section_key("/admin/grants") == "access"
        assert resolve_active_href("/admin/grants") is None
        # Access has no children now, so nothing resolves as an entry href —
        # the section itself owns `/admin/access` as a match prefix.
        assert resolve_active_href("/admin/access") is None
        assert resolve_active_section_key("/admin/access") == "access"

    def test_the_section_renders_no_tab_strip(self) -> None:
        """Replaces `test_the_simulate_lens_is_a_tab_resolved_off_the_query`.

        Access had two tabs and both stopped being true. "Groups" named one
        of the ways the page groups its list — the other is by bundle — so
        the label promised a destination where there was a grouping. And
        Simulate is the third way of reading the same grants, by person,
        which makes it a position in the page's own switch rather than a
        second page.

        `?lens=simulate` still resolves into the section (every existing link
        and each group row's "See it as a person" keeps working); it just no
        longer lights a tab, because there is no strip to light.
        """
        assert resolve_section_tabs("/admin/access") == []
        assert resolve_section_tabs("/admin/access", "lens=simulate") == []
        assert resolve_active_section_key("/admin/access") == "access"

    def test_only_one_item_renders_is_active_for_each_page(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        def _auth(t: str) -> dict:
            return {"Authorization": f"Bearer {t}"}

        for path, expected in (("/admin/users", "People"), ("/admin/groups", "Access"), ("/admin/tables", "Data")):
            resp = c.get(path, headers=_auth(token))
            assert resp.status_code == 200, resp.text
            assert _active_labels(_rail_admin_menu(resp.text)) == [expected], path

        resp = c.get("/admin/mcp-sources", headers=_auth(token))
        assert _active_labels(_rail_admin_menu(resp.text)) == ["MCP sources"]

class TestAdminNavActiveSection:
    """`resolve_active_section_key` picks the ONE section that should render
    expanded by default — the one containing `resolve_active_href`'s pick."""

    def test_active_section_matches_the_active_item_s_section(self) -> None:
        assert resolve_active_section_key("/admin/users") == "people"
        assert resolve_active_section_key("/admin/access") == "access"
        assert resolve_active_section_key("/admin/tables") == "data"
        # Content (key "library"), not Instance: an MCP source is a source of
        # things analysts reach, like a marketplace — not instance plumbing.
        assert resolve_active_section_key("/admin/mcp-sources") == "library"
        assert resolve_active_section_key("/admin/linked-apps") == "library"
        assert resolve_active_section_key("/admin/store/lint") == "library"
        assert resolve_active_section_key("/admin/news") == "library"
        assert resolve_active_section_key("/admin/server-config") == "instance"
        assert resolve_active_section_key("/admin/activity") == "activity"

    def test_hub_page_has_no_active_section_key(self) -> None:
        assert resolve_active_section_key("/admin") is None

    def test_only_the_active_section_renders_expanded_server_side(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        text = resp.text

        # The active section's header carries aria-expanded="true" and its
        # body carries no `hidden` attribute; every other section's header
        # carries aria-expanded="false" and its body IS hidden.
        groups = re.findall(
            r'data-admin-nav-group="([\w-]+)">\s*'
            r'<button type="button" class="rail-i rail-admin-group__hd" data-admin-nav-toggle\s*'
            r'aria-expanded="(true|false)"',
            text,
        )
        group_sections = [s for s in ADMIN_NAV_SECTIONS if s.get("items")]
        assert len(groups) == len(group_sections), groups
        assert "docs" not in dict(groups), groups
        assert 'id="railDocsTrigger"' in text
        by_key = dict(groups)
        for key in [s["key"] for s in group_sections]:
            assert by_key[key] == "false", key

        # A page inside a group does expand that one, and only it.
        #
        # The expected key is RESOLVED from the inventory rather than written
        # here: this test is about the expand-one-group rule, not about which
        # section owns /admin/mcp-sources, and hard-coding the pair meant a
        # row moving between sections failed this test for the wrong reason.
        probe_path = "/admin/mcp-sources"
        probe_key = resolve_active_section_key(probe_path)
        assert probe_key is not None, probe_path
        resp2 = c.get(probe_path, headers={"Authorization": f"Bearer {token}"})
        groups2 = dict(
            re.findall(
                r'data-admin-nav-group="([\w-]+)">\s*'
                r'<button type="button" class="rail-i rail-admin-group__hd" data-admin-nav-toggle\s*'
                r'aria-expanded="(true|false)"',
                resp2.text,
            )
        )
        assert groups2[probe_key] == "true"
        for key in [s["key"] for s in group_sections]:
            if key != probe_key:
                assert groups2[key] == "false", key

        # The active section's body has no `hidden`; the rest do.
        bodies = re.findall(
            r'<div class="rail-admin-group__body" data-admin-nav-body id="admin-nav-body-([\w-]+)"( hidden)?>',
            text,
        )
        by_body_key = dict(bodies)
        # Same story for the bodies: no group is open on a destination's page.
        for key in [s["key"] for s in group_sections]:
            assert by_body_key[key] == " hidden", key


class TestAdminNavDoesNotCollapse:
    """The column is the primary navigation of every page that renders it, and
    the rail beside it already owns collapse/expand for the window — two
    collapsible columns made "how do I get back?" a two-step puzzle. What was
    here (a toggle, a 56px icon strip, seven hover flyouts, a stored
    preference) is retired; these pin that it stays retired, since the pieces
    reappear one accessor at a time if nothing watches."""

    def test_no_collapse_toggle_icon_strip_or_flyouts(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        text = resp.text
        for gone in (
            "data-admin-nav-collapse-toggle",
            "data-admin-nav-rail-btn",
            "data-admin-nav-flyout",
            "admin-nav__rail",
            "admin-nav__flyout",
            "admin-nav__collapse",
        ):
            assert gone not in text, gone
        # ...nor the stored preference, nor the inline first-paint script that
        # applied it before the aside painted.
        assert "agnes.adminNav.collapsed" not in text
        # The JS may still NAME the retired key in its header comment (that is
        # the record of what went and why); what it must not do is read or
        # write it, or toggle the class it drove.
        assert 'getItem("agnes.adminNav.collapsed")' not in ADMIN_NAV_JS
        assert 'setItem("agnes.adminNav.collapsed"' not in ADMIN_NAV_JS
        assert "is-collapsed" not in ADMIN_NAV_JS

    def test_admin_mode_in_the_rail_does_not_collapse_either(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
        admin_text = c.get("/admin/users", headers=headers).text
        assert '<nav class="rail rail-admin-mode"' in admin_text
        assert 'id="rail-toggle"' not in admin_text, "admin mode offers a collapse it does not have"
        assert 'id="rail-toggle"' in c.get("/library", headers=headers).text
        boot = RAIL_HTML.split("var nav = document.currentScript.parentNode;", 1)[1].split("var KEY", 1)[0]
        assert "nav.classList.contains('rail-admin-mode')" in boot, "a stored collapse would squeeze admin mode to icons"
        bail = RAIL_TOGGLE_JS.split('const KEY = "agnes.rail.collapsed";', 1)[0]
        assert 'rail.classList.contains("rail-admin-mode")) return;' in bail, "the shortcut would collapse admin mode"
        for gone in ("is-flyout", "rail-icon-mode", "placeFlyout", "stripMode"):
            assert gone not in ADMIN_NAV_JS, gone
        assert ".rail-icon-mode .rail-admin" not in RAIL_CSS
        assert "is-flyout" not in RAIL_CSS

    def test_search_keeps_its_place_when_the_sidebar_switches_modes(self) -> None:
        exit_rule = RAIL_CSS.split('html[data-ui-layout="rail"] .rail-i.rail-exit {', 1)[1].split("}", 1)[0]
        assert "margin" not in exit_rule, "Exit admin must take the same room as New chat, or Search moves"

    def test_the_brand_in_admin_mode_leads_to_the_admin_overview(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
        admin_text = c.get("/admin/users", headers=headers).text
        assert '<a class="rail-logo" href="/admin" aria-label="Admin overview">' in admin_text
        lib_text = c.get("/library", headers=headers).text
        assert 'class="rail-logo" href="/admin"' not in lib_text
        assert 'aria-label="Home"' in lib_text.split('class="rail-logo"', 1)[1][:200]

    def test_exit_admin_keeps_its_label_on_a_phone(self) -> None:
        selector = ".rail.rail-admin-mode:not(.is-nav-open) #rail-back .rail-i-label {"
        at = RAIL_CSS.index(selector)
        assert RAIL_CSS.rindex("@media", 0, at) == RAIL_CSS.rindex("@media (max-width: 600px) {", 0, at)
        label = RAIL_CSS[at:].split("}", 1)[0]
        assert "clip-path: none;" in label, "a lone arrow on a phone reads as the browser's back button"
        sub = RAIL_CSS.index(".rail:not(.is-nav-open) .rail-logo-sub {")
        assert RAIL_CSS.rindex("@media", 0, sub) == RAIL_CSS.rindex("@media (max-width: 600px) {", 0, sub), "the bar keeps one height in both modes"

    def test_css_carries_no_collapsed_state(self) -> None:
        css = Path("app/web/static/css/admin-nav.css").read_text(encoding="utf-8")
        assert ".admin-nav.is-collapsed" not in css
        assert ".admin-nav__rail" not in css
        assert ".admin-nav__flyout" not in css

    def test_per_section_disclosure_survives(self, seeded_app) -> None:
        """Only the WHOLE-COLUMN collapse went. A section still opens and
        closes — that is what makes the nesting legible."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert "data-admin-nav-toggle" in resp.text
        assert "agnes.adminNav.sections" in ADMIN_NAV_JS


class TestAdminNavHomeRow:
    """The hub is the sidebar's first row. It used to be reachable only by
    clicking the column's uppercase "Admin" TITLE, which nobody reads as a
    link."""

    def test_home_row_renders_first_and_is_not_inside_a_section(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        nav = _rail_admin_menu(resp.text)
        assert nav.index('href="/admin"') < nav.index("rail-admin-group__body")
        assert all(
            ADMIN_NAV_HOME["href"] != entry["href"]
            for section in ADMIN_NAV_SECTIONS
            for entry in _section_entries(section)
        )
        assert all(ADMIN_NAV_HOME["href"] != s.get("href") for s in ADMIN_NAV_SECTIONS)

    def test_admin_mode_names_itself_in_the_wordmark(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        admin_text = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"}).text
        assert '<span class="rail-logo-name">Admin</span>' in admin_text
        lib_text = c.get("/library", headers={"Authorization": f"Bearer {token}"}).text
        assert '<span class="rail-logo-name">Admin</span>' not in lib_text

    def test_home_is_active_on_the_hub_only(self) -> None:
        assert resolve_home_active("/admin") is True
        assert resolve_home_active("/admin/") is True
        # A prefix rule here would light the hub row on every admin page and
        # give the column two active rows at once.
        assert resolve_home_active("/admin/users") is False
        assert resolve_home_active("/admin/store/lint") is False

    def test_hub_page_lights_the_home_row_and_no_section_row(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        assert _active_labels(_rail_admin_menu(resp.text)) == [ADMIN_NAV_HOME["label"]]

class TestAdminNavHeadPerChrome:
    """The head is the ONE part of this column that differs by chrome.

    Under `rail` the column is the primary navigation of the page (the rail
    beside it is a 56px glyph strip), so the head is a page-level heading that
    also answers "which instance am I about to change" — a question that was
    previously only answerable from the fixed grey build stamp in the corner.
    "← Back to the app" goes with it: the collapsed strip is a complete set of
    destinations now (New chat · Chats · Library · Agents, each with an icon),
    so the row duplicated the wordmark and three of its neighbours.

    Under `topnav` — still the DEFAULT layout — nothing changes: the quiet
    uppercase label and the back row both stay, because existing instances must
    see zero difference without opting in (the rule
    tests/test_ui_layout_theme.py exists to enforce)."""

    def _get(self, seeded_app, path="/admin/users"):
        return seeded_app["client"].get(path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})

    def test_admin_mode_has_a_way_back_to_the_app(self, seeded_app) -> None:
        resp = self._get(seeded_app)
        assert resp.status_code == 200, resp.text
        nav = resp.text.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]
        back = nav.split('id="rail-back"', 1)[1].split("</a>", 1)[0]
        assert "data-rail-back" in back
        assert "Exit admin" in back
        assert 'class="rail-admin"' not in nav, "admin mode replaces the Admin row with the way back"
        assert '<aside class="admin-nav"' not in resp.text

    # `test_topnav_head_is_unchanged` was here — the other half of a
    # per-chrome pair. Wave 0 (2026-08) retired the topnav chrome, so the head
    # is unconditional and there is no second form to hold still.
    #
    # Worth recording how that removal read at first: the branch ALSO dropped
    # the `ui_layout` template-context key, and `_admin_nav.html` resolved
    # `ui_layout | default('topnav')`, so `_rail_chrome` went permanently
    # False. Every instance silently lost the head's instance chip and got the
    # retired "Back to the app" row back — pointing at /dashboard, itself a
    # redirect by then. This test passing was the symptom, which is why its
    # rail twin above is the one that stayed.

    def test_no_mode_switch_in_either_chrome(self, seeded_app, monkeypatch) -> None:
        assert "admin-nav__mode" not in self._get(seeded_app).text
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        column = self._get(seeded_app).text.split('<aside class="admin-nav"', 1)[1].split("</aside>", 1)[0]
        assert "admin-nav__mode" not in column
        assert 'class="admin-nav__sub"' in column
        css = Path("app/web/static/css/admin-nav.css").read_text(encoding="utf-8")
        assert ".admin-nav__mode-seg" not in css, "dead mode-switch rules left behind"

    def test_the_heading_treatment_is_scoped_to_the_rail_chrome(self, seeded_app) -> None:
        """The bigger title and the chip both hang off `--mode`, so the default
        chrome's uppercase label rule is the one that still applies there."""
        css = Path("app/web/static/css/admin-nav.css").read_text(encoding="utf-8")
        assert ".admin-nav__head--mode .admin-nav__title {" in css
        assert ".admin-nav__instance {" in css
        # The base rule keeps the uppercase treatment for topnav.
        base = css.split(".admin-nav__title {", 1)[1].split("}", 1)[0]
        assert "text-transform: uppercase" in base


class TestAdminNavGating:
    def test_sidebar_absent_for_non_admin(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 403
        assert "admin-nav" not in resp.text

    def test_sidebar_absent_on_a_non_admin_page(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/dashboard", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code in (200, 302)
        if resp.status_code == 200:
            assert "admin-nav__title" not in resp.text

    def test_sidebar_present_for_admin_on_admin_page(self, seeded_app, monkeypatch) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        assert 'class="rail-nav rail-admin-nav"' in resp.text
        assert '<aside class="admin-nav"' not in resp.text
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        topbar = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"}).text
        assert 'class="admin-nav"' in topbar
        assert 'class="admin-nav__title"' in topbar
        assert "rail-admin-nav" not in topbar

class TestRailCollapsePreference:
    """The rail's collapsed/expanded width is a PERSISTED USER PREFERENCE
    (localStorage `agnes.rail.collapsed`), honored on EVERY rail page —
    admin included — not derived from the request path the way it used to
    be (`_admin_page` in _app_rail.html now only supplies the default a
    caller who has never toggled starts from). Markup-level assertions live
    here; the CSS contract that makes the collapse/peek/overlay behaviour
    actually work lives in TestRailCollapseCss below."""

    def _auth(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def _enable_chat(self, seeded_app) -> None:
        """New chat / the conversation region / the onboarding row are all
        `can_chat`-gated (`_compute_can_chat`, app/web/router.py), which
        needs BOTH an explicit resource grant on a group the caller actually
        belongs to AND `app.state.chat_config.enabled` — admin god-mode
        covers neither (`has_explicit_grant` deliberately does not
        short-circuit for Admin), and with chat disabled (the default with
        no instance.yaml) every test below asserting on those blocks,
        present or absent, would pass vacuously regardless of the
        branch it means to exercise. Granted to the Admin group rather than
        Everyone: new users are no longer auto-added to Everyone
        (src/repositories/users.py), so the seeded admin (a member of Admin
        only) would not pick up a grant made there. Sets `chat_config`
        directly on the already-built app (same pattern as
        test_admin_chat.py) rather than `AGNES_CHAT_ENABLED`, which would
        re-run the full startup provider/key validation cascade in
        app/main.py for a check that only reads `.enabled`."""
        from app.chat.config import ChatConfig
        from src.db import SYSTEM_ADMIN_GROUP, get_system_db
        from src.repositories import resource_grants_repo, user_groups_repo

        conn = get_system_db()
        admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
        resource_grants_repo().create(admin_group["id"], "chat", "chat")
        conn.close()
        seeded_app["client"].app.state.chat_config = ChatConfig(enabled=True)

    def test_admin_pages_open_in_admin_mode_expanded(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        admin_text = c.get("/admin/users", headers=self._auth(seeded_app["admin_token"])).text
        assert '<nav class="rail rail-admin-mode"' in admin_text
        assert "rail-icon-mode" not in admin_text.split("<nav class=", 1)[1][:200]
        assert '<aside class="admin-nav"' not in admin_text

        lib_text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        assert '<nav class="rail"' in lib_text
        assert "rail-admin-mode" not in lib_text.split("<nav class=", 1)[1].split(">", 1)[0]

    def test_every_builder_keeps_the_app_rail_not_the_admin_default(self, seeded_app, monkeypatch) -> None:
        """The JS builders live under /admin/* for routing reasons but are
        authoring surfaces reached from the Library, so they are exempt from
        the collapsed admin default AND from the admin-scoped remembered width
        — an author who expanded the rail on /library must not watch it
        collapse mid-task.

        Parametrized over ALL of them because the exemption was keyed on
        `_path.endswith('/new')`, which silently excluded the apps builder:
        /admin/linked-apps IS its own route, so it got the admin rail while
        the other two did not. Add a builder → add it here."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        # The apps builder's route is gated on the same predicate that hides
        # the apps hub, and 404s without it — a 404 body has no rail, so the
        # assertions below would fail for the wrong reason.
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        c = seeded_app["client"]
        for path in ("/admin/mcp-sources/new", "/admin/data-packages/new", "/admin/linked-apps"):
            resp = c.get(path, headers=self._auth(seeded_app["admin_token"]))
            assert resp.status_code == 200, f"{path} → {resp.status_code}"
            text = resp.text
            nav = text[text.index("<nav class=") :]
            head = nav[: nav.index(">") + 1]
            assert "rail-icon-mode" not in head, f"{path} renders a collapsed rail"
            assert "rail-admin-mode" not in head, f"{path} renders the admin menu instead of the app rail"
            assert 'data-rail-context="app"' in head, f"{path} is on the admin-scoped remembered width"
            # The admin sidebar is the other half of "treated as an admin
            # page" — a builder must not render it either.
            assert 'class="admin-nav"' not in text, f"{path} renders the admin sidebar"
            opened = c.get(path + "?from=admin", headers=self._auth(seeded_app["admin_token"])).text
            opened_head = opened[opened.index("<nav class=") :]
            opened_head = opened_head[: opened_head.index(">") + 1]
            assert "rail-admin-mode" in opened_head, f"{path}?from=admin drops the caller out of admin mode"
            assert 'data-rail-context="admin"' in opened_head

    def test_preference_bootstrap_script_renders_on_every_rail_page(self, seeded_app, monkeypatch) -> None:
        """The before-first-paint bootstrap (reads localStorage, applies a
        stored preference to the `<nav>` class before the browser paints —
        same no-flash technique as _theme_resolve.html) must render on EVERY
        rail page, not just /admin — the preference applies everywhere."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        for path in ("/admin/users", "/library"):
            text = c.get(path, headers=self._auth(seeded_app["admin_token"])).text
            assert "agnes.rail.collapsed" in text
            assert "document.currentScript.parentNode" in text
            # The bootstrap script is the FIRST thing inside <nav> — before
            # any visible chrome — so it runs before that subtree paints.
            nav_open = text.index("<nav class=")
            script_pos = text.index("<script>", nav_open)
            logo_pos = text.index('class="rail-logo-row"', nav_open)
            assert nav_open < script_pos < logo_pos

    def test_one_consolidated_toggle_with_correct_aria(self, seeded_app, monkeypatch) -> None:
        """ONE `#rail-toggle` in the logo row, not two separate controls —
        the old admin-only `#rail-icon-toggle` tap affordance is gone
        entirely, replaced by this single control."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        admin_text = c.get("/admin/users", headers=self._auth(seeded_app["admin_token"])).text
        assert 'id="rail-icon-toggle"' not in admin_text
        assert "js/rail_icon_mode.js" not in admin_text
        assert 'id="rail-toggle"' not in admin_text

        lib_text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        assert 'id="rail-icon-toggle"' not in lib_text
        assert "js/rail_icon_mode.js" not in lib_text
        assert lib_text.count('id="rail-toggle"') == 1
        assert 'aria-expanded="true"' in lib_text.split('id="rail-toggle"', 1)[1][:200]
        assert "Collapse navigation" in lib_text.split('id="rail-toggle"', 1)[1][:200]

    def test_toggle_js_loaded_on_every_rail_page(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        for path in ("/admin/users", "/library"):
            text = c.get(path, headers=self._auth(seeded_app["admin_token"])).text
            assert "js/rail_toggle.js" in text

    def test_rail_admin_entry_is_a_plain_active_link_not_a_flyout(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        nav = text.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
        assert "rail-admin-summary" not in nav
        assert "rail-admin-flyout" not in nav
        assert 'href="/admin" id="rail-admin-link"' in nav
        assert re.search(r'<a class="rail-i ?" href="/admin"', nav)

    def test_rail_keeps_destinations_and_profile_when_collapsed(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        self._enable_chat(seeded_app)
        c = seeded_app["client"]
        admin_text = c.get("/admin/users", headers=self._auth(seeded_app["admin_token"])).text
        for anchor in ('class="rail-orb"', 'id="rail-back"', 'id="rail-search-trigger"', 'id="userMenuTrigger"'):
            assert anchor in admin_text, f"admin mode is missing {anchor}"
        lib_text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        for anchor in ('class="rail-orb"', 'id="new-chat"', 'id="rail-search-trigger"', 'href="/library"', 'id="userMenuTrigger"'):
            assert anchor in lib_text, f"app rail is missing {anchor}"

    def test_admin_mode_swaps_the_conversations_for_the_admin_menu(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        self._enable_chat(seeded_app)
        c = seeded_app["client"]
        admin_text = c.get("/admin/users", headers=self._auth(seeded_app["admin_token"])).text
        assert 'id="rail-history"' not in admin_text
        assert 'id="nav-chats"' not in admin_text
        assert 'class="rail-nav rail-admin-nav"' in admin_text
        lib_text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        assert 'id="rail-history"' in lib_text
        assert 'id="nav-chats"' in lib_text
        assert "rail-admin-nav" not in lib_text

    def test_the_analyst_onboarding_row_is_not_on_admin_pages(self, seeded_app, monkeypatch) -> None:
        """It measures the ANALYST's journey, and it is the only element in the
        rail with a coloured progress arc — so on an admin page it pulled the eye
        hardest of anything on screen while measuring something that has nothing to
        do with the work. Its anatomy is unchanged where it does render (a `.rail-i`
        whose icon is a progress ring, fixed size in both collapse states, so the
        row's height never differs); this is a scoping change, not a redesign.

        The exclusion is of that JOURNEY, not of the slot: the admin's own
        setup chain now uses it, and the reason above is exactly why that is
        the right way round — on an admin page the chain measures the work in
        front of you. It is stood down here so this test keeps checking the
        scoping rule it was written for."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        self._enable_chat(seeded_app)
        import app.web.router as _router

        monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)
        c = seeded_app["client"]
        text = c.get("/admin/users", headers=self._auth(seeded_app["admin_token"])).text
        assert "rail-getstarted" not in text
        assert 'id="railGetStarted"' not in text
        # The module that writes its progress goes with it — nothing to write to.
        assert "js/chat_onboarding.js" not in text
        # rail_history.js stays: it also wires the ≤1024px nav collapse toggle,
        # which an admin page needs as much as any other.
        assert "js/rail_history.js" in text

        # Intact on an app page, count and all.
        lib_text = c.get("/library", headers=self._auth(seeded_app["admin_token"])).text
        for anchor in (
            'id="railGetStarted"',
            'id="rail-getstarted-toggle"',
            'id="rail-getstarted-title"',
            'id="rail-getstarted-count"',
        ):
            assert anchor in lib_text, anchor
        # Retired anatomy stays retired — no bar, no chevron.
        assert "rail-getstarted-bar" not in lib_text
        assert "rail-getstarted-chev" not in lib_text

    def test_non_admin_rail_page_keeps_the_full_rail_and_a_plain_admin_link(self, seeded_app, monkeypatch) -> None:
        """A rail page outside /admin/* keeps the full-width rail and the
        conversation region — and, since the flyout was retired, the SAME
        plain Admin link the admin pages get. The two branches converged: one
        Admin row, one destination, on every page."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        self._enable_chat(seeded_app)
        c = seeded_app["client"]
        resp = c.get("/library", headers=self._auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        text = resp.text
        assert 'class="rail-icon-mode"' not in text
        assert 'class="rail"' in text
        nav = text.split('<nav class="rail"', 1)[1].split("</nav>", 1)[0]
        assert 'id="rail-history"' in nav
        # No flyout machinery anywhere, on any page.
        for gone in (
            "rail-admin-summary",
            "rail-admin-flyout",
            "rail-admin-sub",
            "rail-admin-groups",
            "rail-admin-caret",
        ):
            assert gone not in nav, gone
        # ...and Admin is a plain link to the hub. Matched on the opening of the
        # tag rather than its whole text: the row now carries a conditional
        # `aria-label` for the remaining setup steps, and what this line is
        # about is that it is a LINK and not a disclosure.
        assert 'href="/admin" id="rail-admin-link"' in nav

    # `test_topnav_default_is_unaffected_on_admin_and_non_admin_pages` was
    # here. It asserted the rail renders on NO page under the default layout —
    # the exact inverse of what Wave 0 (2026-08) installed, since the rail is
    # now the only chrome and renders unconditionally. There is no "unaffected
    # default" left for it to describe.


class TestRailCollapseCss:
    """CSS contract for the collapsed rail — everything the markup-level
    tests above can't see (the body clearance, the ≤1024px reflow staying
    untouched, reduced motion, and the hover-capable/touch split on the
    logo-row toggle)."""

    def _desktop_block(self) -> str:
        """The `@media (min-width: 1025px)` block's body — every collapse
        rule must live inside this (or a sibling desktop-only query), never
        inside the `@media (max-width: 1024px)` block below it."""
        start = RAIL_CSS.index("@media (min-width: 1025px) {")
        end = RAIL_CSS.index("@media (max-width: 1024px)")
        return RAIL_CSS[start:end]

    def test_rail_css_braces_balance(self) -> None:
        """A stray or missing brace silently reparents every rule after it.

        An edit that inserted a block by finding "the last closing brace" put
        the Agents attention badge inside a neighbouring `(hover: none)` query
        — so it had no styling at all on an ordinary desktop — and nested its
        collapsed-strip rules inside another rule, where CSS ignores them.
        Neither showed up anywhere except on a collapsed rail.
        """
        assert RAIL_CSS.count("{") == RAIL_CSS.count("}"), "rail.css braces do not balance"

    def test_the_attention_badge_is_styled_outside_any_media_query(self) -> None:
        """Its base rule has to apply at every width the rail exists at. Nested
        one level in (a media query, or another rule) it applies at none of
        them, and the badge renders as unthemed text."""
        import re

        found = re.search(r"^html\[data-ui-layout=\"rail\"\] \.rail-i-attn \{", RAIL_CSS, re.M)
        assert found, (
            "the attention badge's base rule is indented — it has been nested inside "
            "a media query or another rule, where it no longer applies"
        )

    def test_icon_mode_rules_are_gated_to_desktop_only(self) -> None:
        """Guards against the collapse mechanism fighting the narrow-screen
        rail reflow (CLAUDE.md's design-system contract): every occurrence of
        `.rail-icon-mode` in a sizing/behavioural rule sits above the
        `max-width: 1024px` query, never inside it."""
        narrow = RAIL_CSS[RAIL_CSS.index("@media (max-width: 1024px)") :]
        assert "rail-icon-mode" not in narrow, (
            "the collapse mechanism leaked into the ≤1024px reflow — that query must win outright at narrow widths"
        )
        # The width-preference toggle itself has no job below 1025px either
        # — it is switched off there rather than left to render inertly.
        assert 'html[data-ui-layout="rail"] .rail-toggle {\n        display: none;' in narrow

    def test_collapsed_width_and_no_hover_expansion(self) -> None:
        block = self._desktop_block()
        assert 'html[data-ui-layout="rail"] .rail.rail-icon-mode {' in block
        assert "width: 56px;" in block
        css = re.sub(r"/\*.*?\*/", "", RAIL_CSS, flags=re.S)
        widening = re.findall(r"\.rail-icon-mode[^{,]*:(?:hover|focus-within)[^{,]*\{[^}]*\bwidth:\s*240px", css)
        assert not widening, widening
        for gone in ("rail-no-peek", "rail-flyout-open", "rail-pinned-open"):
            assert gone not in RAIL_CSS, gone
            assert gone not in RAIL_TOGGLE_JS, gone
        assert "releasePeek" not in RAIL_TOGGLE_JS
        assert "Pin navigation open" not in RAIL_TOGGLE_JS

    def test_hovering_a_row_names_it_in_a_label_beside_the_strip(self) -> None:
        css = re.sub(r"/\*.*?\*/", "", self._desktop_block(), flags=re.S)
        chip = re.search(r"\.rail-i:hover \.rail-i-label,\s*[^{]*\.rail-i:focus-visible \.rail-i-label \{([^}]*)\}", css)
        assert chip, "no label chip for a hovered or focused row in the collapsed strip"
        body = chip.group(1)
        assert "position: fixed;" in body, "the rail scrolls, and a scroll clip would cut an absolute chip off"
        assert "left: 62px;" in body
        assert "top: var(--rail-chip-y" in body
        assert "pointer-events: none;" in body
        assert "z-index: var(--rail-z-chip);" in body
        selector = css[: chip.start(1)].rsplit("}", 1)[-1]
        assert ":not(.rail-menu-open)" in selector, "a chip must not paint over an open rail menu"
        assert ":not(:has(.rail-getstarted.is-open))" in selector, "a chip must not paint over an open setup card"
        focus = selector.split(",", 1)[1]
        assert ":not(:hover) .rail-i:focus-visible" in focus, "a focused row and a hovered row would show two chips"
        assert '"--rail-chip-y"' in RAIL_MENU_JS
        z = int(RAIL_CSS.split("--rail-z-chip:", 1)[1].split(";", 1)[0])
        dock = re.search(r"z-index:\s*(\d+)", FILTER_TOOLBAR_CSS.split(".fbar-dock {", 1)[1])
        assert dock
        assert z > int(dock.group(1)), "the chip must float above the bottom-docked toolbar"

    def test_conversations_reach_the_strip_through_the_chat_flyout(self) -> None:
        icon_mode_section = RAIL_CSS.split("── Collapsed rail")[1].split("Small + tablet screens")[0]
        assert ".rail-icon-mode .rail-history" in icon_mode_section
        assert ".rail-icon-mode .rail-history.is-open .rail-history-panel" in icon_mode_section

    def test_one_collapse_preference_serves_both_modes(self) -> None:
        assert 'const KEY = "agnes.rail.collapsed";' in RAIL_TOGGLE_JS
        assert "data-rail-context" not in RAIL_TOGGLE_JS.split("const KEY", 1)[1].split(";", 1)[0]
        boot = RAIL_HTML.split("var KEY = 'agnes.rail.collapsed';", 1)[1].split("})();", 1)[0]
        assert "localStorage.getItem(KEY + '.app')" in boot, "an existing app-mode choice carries over"

    def test_the_shortcut_also_works_while_typing(self) -> None:
        handler = RAIL_TOGGLE_JS.split('document.addEventListener("keydown"', 1)[1]
        assert "TEXTAREA" not in handler and "isContentEditable" not in handler

    def test_the_closed_phone_bar_holds_new_chat_and_search_only(self) -> None:
        narrow = re.sub(r"/\*.*?\*/", "", RAIL_CSS[RAIL_CSS.index("@media (max-width: 1024px)") :], flags=re.S)
        hidden = narrow.split(".rail:not(.is-nav-open) .rail-collapsible > :not(.rail-nav-top),", 1)[1].split("{", 1)[0]
        assert ".rail:not(.is-nav-open) .rail-foot" in hidden, "Help, setup and the account belong in the open menu"
        assert ".rail-nav-top > :not(#new-chat, #rail-search-trigger, #rail-back)" in hidden
        assert ".rail:not(.is-nav-open) .rail-collapsible {\n        display: contents;" in narrow
        label = narrow.split(".rail:not(.is-nav-open) .rail-nav-top .rail-i-label {", 1)[1].split("}", 1)[0]
        assert "clip-path: inset(50%);" in label, "the bar's icons keep their accessible names"
        shortcut = RAIL_MENU_JS.split('if (e.key !== "?"', 1)[1]
        assert 'getElementById("rail-collapse-toggle")' in shortcut, "? must open the menu before opening Help in it"
        tablet = RAIL_CSS.split("@media (min-width: 601px) and (max-width: 1024px) {", 1)[1].split("\n}\n", 1)[0]
        assert ".rail-nav-top .rail-i-label" in tablet and "clip-path: none;" in tablet
        assert not re.search(r"(?<!\.is-nav-open )\.rail-admin[^-]", narrow), "on phones Admin lives in the open menu, not in the bar"
        assert ".rail.is-nav-open .rail-admin {\n        position: sticky;\n        bottom: 0;" in narrow, "and stays in view under a long chat list"

    def test_an_opened_section_scrolls_its_pages_into_view(self) -> None:
        handler = ADMIN_NAV_JS.split("const willOpen = !!(body && body.hidden);", 1)[1].split("writeSectionState(", 1)[0]
        assert "if (willOpen) revealBody(group);" in handler, "a section at the foot opened below the fold"
        assert "if (other !== group) setGroupOpen(other, false);" in handler, "one admin section open at a time"
        reveal = ADMIN_NAV_JS.split("function revealBody(group) {", 1)[1].split("\n  }\n", 1)[0]
        assert "scrollBy" in reveal and "prefers-reduced-motion" in reveal

    def test_api_docs_is_a_menu_whose_links_open_in_a_new_tab(self) -> None:
        rail = ADMIN_NAV_HTML.split("{% if admin_nav_placement == 'rail' %}", 1)[1].split('<aside class="admin-nav"', 1)[0]
        docs = rail.split('<div class="rail-admin-docs" id="railDocsMenu">', 1)[1]
        assert 'aria-haspopup="menu"' in docs and 'role="menu"' in docs
        assert 'target="_blank" rel="noopener"' in docs, "the docs pages would take the admin out of admin mode"
        assert "(opens in a new tab)" in docs
        scroll = rail.split("data-admin-nav-scroll>", 1)[1].split('<div class="rail-admin-docs"', 1)[0]
        assert "admin_nav_docs" not in scroll, "inside the scroll area the menu would be clipped"
        assert 'getElementById("railDocsMenu")' in RAIL_MENU_JS

    def test_both_widths_animate_and_the_page_moves_with_them(self) -> None:
        """The toggle animates in BOTH directions, and the page's clearance
        travels with the rail rather than snapping ahead of it.

        Two bugs in one guard, because they share a cause — a transition that
        only existed on ONE of the two states. The width transition used to be
        declared solely on `.rail.rail-icon-mode`, so clicking to EXPAND (which
        removes that class) dropped the rule in the same frame the width
        changed and the rail jumped 56 -> 240px with no animation at all; and
        `body`'s padding-left carried no transition either, so content landed
        184px away a full 160ms before the rail caught up."""
        block = self._desktop_block()
        base = block.split('html[data-ui-layout="rail"] .rail {', 1)[1].split("}", 1)[0]
        assert "transition: width" in base, "the expanded state needs its own width transition or it cannot animate"
        clearance = block.split('html[data-ui-layout="rail"] body:has(.rail) {', 1)[1].split("}", 1)[0]
        assert "transition: padding-left" in clearance
        # Same duration token on both, so the two edges can't drift apart.
        assert "--ds-motion-fast" in base and "--ds-motion-fast" in clearance

    def test_body_clearance_is_the_icon_width_and_constant(self) -> None:
        """The 56px reservation must NOT change on hover/focus — the peeked
        rail is an overlay, so the page's own layout never moves."""
        block = self._desktop_block()
        assert "body:has(.rail.rail-icon-mode) {" in block
        assert "padding-left: 56px;" in block
        # No hover/focus-conditioned body rule anywhere in the file.
        assert re.search(r"body:has\(\.rail\.rail-icon-mode[^)]*\)\s*:is\(", RAIL_CSS) is None
        assert "hover, .rail-icon-mode" not in RAIL_CSS  # no accidental body-level hover selector

    def test_onboarding_row_never_needs_a_height_override_in_icon_mode(self) -> None:
        """The onboarding row's icon IS the progress ring, a fixed size in
        both states — unlike the conversation region it needed no bespoke
        height/reservation rule to keep it from shifting other rows, and
        none should reappear. Its label instead rides the SAME shared
        show/hide list every other row's label does (see the next test)."""
        assert not re.search(r"\.rail-icon-mode \.rail-getstarted\s*\{[^}]*height:", RAIL_CSS)
        assert not re.search(r":is\([^)]*\)\s*\.rail-getstarted\s*\{[^}]*height:", RAIL_CSS)

    def test_onboarding_row_label_is_the_shared_label_element(self) -> None:
        """The row's label IS `.rail-i-label`, so it collapses and reveals by the
        one mechanism every other row uses. It used to be a two-line body of
        its own (`.rail-getstarted-body`) that had to be listed beside
        `.rail-i-label` in every collapse/expand selector list; the shared
        anatomy makes that bookkeeping impossible to forget."""
        assert 'class="rail-i-label rail-getstarted-title"' in RAIL_HTML
        assert "rail-getstarted-body" not in RAIL_HTML
        assert re.search(r"\.rail-getstarted-body\b(?![^{]*\*/)", re.sub(r"/\*.*?\*/", "", RAIL_CSS, flags=re.S)) is None

    def test_hidden_content_stays_in_flow(self) -> None:
        """The collapsed rail hides its labels and conversation list with
        `visibility`, NEVER `display`.

        `display: none` took them out of flow, so peeking had to put them back —
        an un-animatable relayout of the whole column on the frame the pointer
        arrived, with text laid out in a 40px box before the panel had gained a
        pixel. That is what made the peek look broken: content moving before the
        container did. `visibility: hidden` keeps the same boxes in flow, so hover
        changes nothing but the rail's width, and it keeps the strip inert (a
        hidden row takes no clicks, where `opacity: 0` alone would leave the
        conversation list clickable under the pointer)."""
        # Comments stripped first — this rule's own note recounts the bug by
        # name, and the first version of this test matched that.
        css = re.sub(r"/\*.*?\*/", "", self._desktop_block(), flags=re.S)
        hide = css.split(".rail-icon-mode .rail-logo-txt,", 1)[1].split("}", 1)[0]
        assert "visibility: hidden;" in hide
        assert "opacity: 0;" in hide, "opacity is what animates; visibility only steps behind it"
        assert "display:" not in hide, "display is back in the collapse hide rule — that is the relayout-on-hover bug"
        # `visibility` is discrete: it MUST be stepped behind the opacity it
        # guards (0s duration, delayed), or it flips at the wrong end and the
        # fade it is protecting never renders.
        assert re.search(r"visibility 0s[^;]*var\(--rail-peek-text-out\)", hide)

    def test_onboarding_row_uses_the_setup_rows_glyph_and_count(self) -> None:
        """One anatomy for both onboarding rows: the checklist glyph the
        admin's "Finish setup" row draws, and a `.rail-i-count` of steps left.
        Compared by markup, so the two cannot drift apart one path at a time."""
        setup = RAIL_HTML.split('class="rail-i rail-setup"', 1)[1].split("</button>", 1)[0]
        member = RAIL_HTML.split('class="rail-i rail-getstarted-btn"', 1)[1].split("</button>", 1)[0]
        glyph = re.search(r"<svg[^>]*>.*?</svg>", setup, re.S).group(0)
        assert glyph in member, "the Getting started row draws a different icon from Finish setup"
        assert 'class="rail-i-count' in member

    def test_completed_onboarding_retires_from_the_rail(self) -> None:
        """`.is-complete` hides the row: at 5/5 there is nothing left to
        continue, and "Skip onboarding" (which lands all five steps) tells the
        caller in its toast that the card is gone. Restarting clears the steps,
        drops the class, and the row is back."""
        assert ".rail-getstarted.is-complete {" in RAIL_CSS
        block = RAIL_CSS.split(".rail-getstarted.is-complete {", 1)[1].split("}", 1)[0]
        assert "display: none" in block

    def test_onboarding_row_height_cannot_differ_between_collapse_states(self) -> None:
        """The invariant, not the mechanism.

        The bottom zone is pinned to the foot, so if this row is a different
        height collapsed than peeked-open, those pixels slide Library / Agents /
        Admin up and down on every hover. That is what has to stay true.

        It used to be held by a hardcoded `min-height: 46px` in icon mode, which
        the row needed because its label was TWO lines and therefore taller than
        its 28px ring. The label is one line now and the ring is the icon
        column's width, so the row is `--rail-row-h` like every other row in the
        column and there is nothing left to pin — the pin would in fact be the
        bug, since a hardcoded height here is exactly what a changed row ladder
        would silently stop matching.

        So: no state-conditional height on this row at all, in either
        direction."""
        icon_mode = 'html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-getstarted-btn {'
        if icon_mode in RAIL_CSS:
            btn = RAIL_CSS.split(icon_mode, 1)[1].split("}", 1)[0]
            for prop in ("min-height", "height", "padding-left"):
                assert prop not in btn, f"{prop} on the collapsed onboarding row re-introduces the drift"
        # …and the row takes the shared ladder like its neighbours.
        base = RAIL_CSS.split('html[data-ui-layout="rail"] .rail-i {', 1)[1].split("}", 1)[0]
        assert "min-height: var(--rail-row-h)" in base

    def test_reduced_motion_disables_the_width_and_toggle_transitions(self) -> None:
        assert "@media (min-width: 1025px) and (prefers-reduced-motion: reduce)" in RAIL_CSS
        reduced = RAIL_CSS[RAIL_CSS.index("@media (min-width: 1025px) and (prefers-reduced-motion: reduce)") :]
        reduced = reduced[: reduced.index("\n}") + 2]
        assert "rail-icon-mode" in reduced
        assert "rail-toggle" in reduced
        assert "transition: none;" in reduced

    def test_toggle_hidden_on_hover_reveals_on_touch(self) -> None:
        """A mouse already peeks the rail open on hover, and a keyboard
        caller already gets `:focus-within` — the toggle stays invisible at
        rest there, appearing only on hover/focus of the logo row. Touch has
        neither, so the `(hover: none)` override shows it unconditionally
        instead — this is the ONE control, not a second bolted-on one."""
        block = self._desktop_block()
        # At rest, collapsed: invisible. Two rules share the
        # `.rail.rail-icon-mode .rail-toggle` selector (one just declares the
        # opacity transition, alongside `.rail-logo`) — match the specific
        # rule that sets `opacity: 0`, not the first one textually.
        rest = re.search(
            r'html\[data-ui-layout="rail"\] \.rail\.rail-icon-mode \.rail-toggle \{([^}]*opacity: 0[^}]*)\}',
            block,
        )
        assert rest, "no rule sets the collapsed toggle to invisible at rest"
        # Hover/focus on the logo row reveals it.
        reveal = re.search(
            r"\.rail-logo-row:hover \.rail-toggle,\s*"
            r'html\[data-ui-layout="rail"\] \.rail\.rail-icon-mode \.rail-logo-row:focus-within \.rail-toggle\s*'
            r"\{([^}]*)\}",
            block,
        )
        assert reveal and "opacity: 1" in reveal.group(1)
        # Touch: no hover event at all, so it defaults to visible instead.
        assert "@media (min-width: 1025px) and (hover: none)" in RAIL_CSS
        touch = RAIL_CSS[RAIL_CSS.index("@media (min-width: 1025px) and (hover: none)") :]
        touch = touch[: touch.index("\n}\n") + 2]
        assert ".rail-toggle" in touch
        assert "opacity: 1" in touch

    def test_no_second_toggle_control_left_behind(self) -> None:
        """The old admin-only `#rail-icon-toggle` tap affordance is gone in
        CSS too, as a selector — the name may still appear in a comment
        recording why it was retired (history, not a live rule)."""
        for selector in (".rail-icon-toggle {", ".rail-icon-toggle:", ".rail-icon-toggle "):
            assert selector not in RAIL_CSS, selector


class TestDataLensFlowStrip:
    """The Data section's strip is a PIPELINE, not a set of categories.

    Sources, Tables and Packages are one flow seen from three places — where
    data comes in, what there is, who receives it. Drawn as a flat row of tabs
    they read as peers, and "why is Sources next to Packages?" is a fair
    question with no answer. The strip carries each stage's purpose and runs
    arrows between the chained members.

    Semantic is deliberately NOT chained: `metric_definitions` is ONE
    instance-wide registry several Keboola projects write into, so it sits
    ACROSS the pipeline rather than after Packages in it.
    """

    def _data_tabs(self) -> list[dict]:
        from app.web.admin_nav import resolve_section_tabs

        return resolve_section_tabs("/admin/tables")

    def test_the_three_pipeline_stages_are_chained(self) -> None:
        tabs = self._data_tabs()
        chained = [t for t in tabs if t["chain"]]
        assert [t["label"] for t in chained] == ["Sources", "Tables", "Data packages"]

    def test_semantic_sources_is_named_in_full_and_not_in_the_chain(self) -> None:
        """ "Semantic" is an adjective with no noun, and "Packages" collides
        with the marketplace's plugin packages — both shipped with a caption
        under them explaining what they meant, which is the tell that the name
        was doing too little. The names carry it now; there are no captions.

        "Semantic sources" is named in full rather than plain "Semantic"
        because three pages wore that shorter name at once — see
        tests/test_semantic_page_names_contract.py."""
        tabs = self._data_tabs()
        semantic = next(t for t in tabs if t["label"] == "Semantic sources")
        assert semantic["chain"] is False

    def test_semantic_layer_health_is_pulled_from_the_strip(self) -> None:
        """Unfinished feature (coverage/health/mute/feedback), pulled off the
        strip so it doesn't read as a finished destination — see the "Semantic
        layer health" comment on the Data section's tabs and its entry in
        ADMIN_NAV_OFFNAV. The page itself still renders; it's just not one of
        the tabs here."""
        tabs = self._data_tabs()
        assert all(t["label"] != "Semantic layer health" for t in tabs)

    def test_no_tab_carries_a_purpose_caption(self) -> None:
        """A label that needs a gloss should be relabelled, not annotated."""
        for tab in self._data_tabs():
            assert "purpose" not in tab, tab["label"]

    def test_every_other_section_keeps_the_plain_strip(self) -> None:
        """`chain` is what switches `_admin_tabs.html` to the flow variant,
        so a stray chain elsewhere would silently redraw that section."""
        from app.web.admin_nav import resolve_section_tabs

        for path in ("/admin/users", "/admin/access"):
            for tab in resolve_section_tabs(path):
                assert not tab["chain"], (path, tab["label"])

    def test_data_pages_render_the_flow_and_others_render_ds_tabs(self, seeded_app) -> None:
        c = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}

        data_html = c.get("/admin/tables", headers=headers).text
        # `tab-strip tab-flow`: the flow variant IS a tab strip that adds
        # connectors. The item look is the shared component's now — four
        # copies of it had drifted, which is why People and Access rendered a
        # different blue from this page while using the same markup.
        assert 'class="tab-strip tab-flow"' in data_html
        assert "tab-flow__arrow" in data_html
        # The break sits between Packages and Semantic — exactly one.
        assert data_html.count("tab-flow__break") == 1
        assert "Data packages" in data_html
        # No captions under the names.
        assert "tab-flow__purpose" not in data_html

        people_html = c.get("/admin/users", headers=headers).text
        assert 'class="tab-strip"' in people_html
        # Same items, no connectors: People is a row of peers, not a pipeline.
        assert "tab-flow__item" not in people_html
        assert "tab-flow__arrow" not in people_html


# `TestTopnavAdminMenuCoversTheInventory` was here. It held the topnav's Admin
# mega-menu (`#adminMenuPanel`) to one row per `admin_nav.py` entry — the menu
# had fallen behind the inventory, shipping a default instance the new IA
# behind a menu describing the old one.
#
# The menu went with the topnav chrome in Wave 0 (2026-08), and with it the
# whole failure mode: there is no second copy of the admin inventory to fall
# behind. `app/web/admin_nav.py` is read directly by the only surface that
# renders it, and `TestAdminPageCoverage::test_every_admin_page_route_has_a_nav_entry`
# above still holds every live admin page to an entry in it.


ADMIN_HUB_HTML = Path("app/web/templates/admin_hub.html").read_text(encoding="utf-8")
CHAT_CSS = Path("app/web/static/css/chat.css").read_text(encoding="utf-8")
RAIL_MENU_SRC = Path("app/web/static/js/rail_menu.js").read_text(encoding="utf-8")


def test_an_open_chat_fills_the_screen_on_phones_and_tablets():
    narrow = CHAT_CSS.split("@media (max-width: 1024px) {\n  html[data-ui-layout=\"rail\"] body.chat-page-body {", 1)[1]
    container = narrow.split('html[data-ui-layout="rail"] body.chat-page-body .container {', 1)[1].split("}", 1)[0]
    assert "width: 100%;" in container, "the auto-margin container shrank to its content and an open chat rendered 0px wide"


def test_picking_a_chat_closes_the_menu_it_was_picked_from():
    flyout = RAIL_MENU_SRC.split("chatsPanel.addEventListener(\"click\"", 1)[1].split("}, true);", 1)[0]
    assert ".cloud-chat-list-link" in flyout and "flyout.close(false)" in flyout
    nav = RAIL_MENU_SRC.split("function wirePhoneMenu(rail) {", 1)[1].split("\n  }\n", 1)[0]
    assert ".cloud-chat-list-link" in nav, "on /chat a picked chat opens in place, so the phone menu stayed over it"
    assert '"Escape"' in nav and "rail.contains(e.target)) return;" in nav, "the phone menu closes on Escape and an outside tap"
    assert 'e.target.closest("dialog")) return;' in nav, "a tap inside Search must not close the menu Search was opened from"


def test_the_chats_heading_stays_in_view_while_the_list_scrolls():
    head = RAIL_CSS.split('html[data-ui-layout="rail"] .rail-chatsec-hd {', 1)[1].split("}", 1)[0]
    assert "position: sticky;" in head and "top: 0;" in head and "background: var(--ds-surface);" in head
    assert ".rail-history-body.is-fade-top:not(:has(.rail-chatsec-hd))" in RAIL_CSS, "the top fade would wash out the pinned heading"


def test_a_name_label_waits_until_it_knows_where_its_row_is():
    css = re.sub(r"/\*.*?\*/", "", RAIL_CSS, flags=re.S)
    chip = css.split(".rail-i:focus-visible .rail-i-label {", 1)[1].split("}", 1)[0]
    assert "visibility: var(--rail-chip-visibility, hidden);" in chip, "after a navigation the label painted mid-screen"
    assert '"--rail-chip-visibility", "visible"' in RAIL_MENU_SRC


def test_the_admin_overview_does_not_point_at_a_column():
    assert "column on the left" not in ADMIN_HUB_HTML, "on a phone or tablet there is no column on the left"


def test_attention_counts_land_on_the_row_that_opens_the_queue():
    from app.web.admin_nav import attention_counts

    counts = attention_counts([("/admin/store/submissions", 2), ("/admin/corporate-memory", 3), ("/nowhere", 9)])
    assert counts["/admin/store/submissions"] == 2
    assert counts["/admin/corporate-memory"] == 3
    assert counts["section:library"] == 5
    assert "/nowhere" not in counts


def test_only_decisions_waiting_on_an_admin_are_counted():
    from app.services.admin_dashboard import ResolvedSignal
    from app.web.admin_signals import ZONE_NEEDS_YOU, Signal
    from app.web.router import _admin_nav_attention

    def resolved(key, severity, href, count, failed=False):
        signal = None if failed else Signal(count=count, href=href, blurb="")
        return ResolvedSignal(key=key, title=key, zone=ZONE_NEEDS_YOU, severity=severity, signal=signal, failed=failed)

    counts = _admin_nav_attention(
        {
            "needs_you": [
                resolved("memory", "action", "/admin/corporate-memory", 3),
                resolved("lint", "warn", "/admin/store/lint", 4),
                resolved("broken", "action", "/admin/store/submissions", 0, failed=True),
            ]
        }
    )
    assert counts == {"/admin/corporate-memory": 3, "section:library": 3}


def test_pinned_and_recent_chats_are_split_by_a_rule():
    assert "#pinned-chat-list:has(li[data-id]) + #chat-list:has(li[data-id])::before" in RAIL_CSS


def test_rail_chat_rows_only_mark_chats_with_a_named_agent():
    css = Path("app/web/static/css/agent_mark.css").read_text(encoding="utf-8")
    rule = css.split(".rail-history .cloud-chat-list-link > :is(.agent-mark--default, .agent-mark--none) {", 1)[1]
    assert "display: none;" in rule.split("}", 1)[0]


def test_the_phone_menu_is_a_drawer_over_the_page():
    after = RAIL_CSS.split("@keyframes rail-drawer-in", 1)[1]
    scoped = after.split("@media (max-width: 1024px) {", 1)[1].split(
        "@media (max-width: 1024px) and (prefers-reduced-motion", 1
    )[0]
    narrow = re.sub(r"/\*.*?\*/", "", scoped, flags=re.DOTALL)
    assert 'html[data-ui-layout="rail"] .rail.is-nav-open {' not in after.split("@media (max-width: 1024px) {", 1)[0]
    body = narrow.split('html[data-ui-layout="rail"] .rail.is-nav-open .rail-collapsible {', 1)[1].split("}", 1)[0]
    assert "overflow-y: auto;" in body, "only the middle scrolls; the header and the account stay on screen"
    drawer = narrow.split('html[data-ui-layout="rail"] .rail.is-nav-open {', 1)[1].split("}", 1)[0]
    assert "position: fixed;" in drawer and "flex-direction: column;" in drawer
    lock = narrow.split('html[data-ui-layout="rail"] body:has(.rail.is-nav-open) {', 1)[1].split("}", 1)[0]
    assert "overflow: hidden;" in lock and "padding-top: var(--rail-bar-h" in lock, (
        "the page jumped up under the drawer"
    )
    assert "body:has(.rail.is-nav-open)::before" in narrow, "no scrim to tap"
    nav = RAIL_MENU_JS.split("function wirePhoneMenu(rail) {", 1)[1].split("\n  }\n", 1)[0]
    assert '"Close menu"' in nav
    assert 'e.key !== "Tab"' in nav and "first.focus();" in nav and "last.focus();" in nav, "Tab escaped behind the drawer"
    assert 'matchMedia("(max-width: 1024px)")' in nav
def test_the_requests_row_badge_is_the_sum_of_the_request_signals():
    from app.services.admin_dashboard import ResolvedSignal
    from app.web.admin_signals import ZONE_NEEDS_YOU, Signal
    from app.web.router import _admin_nav_attention

    def resolved(key, severity, href, count):
        signal = Signal(count=count, href=href, blurb="")
        return ResolvedSignal(key=key, title=key, zone=ZONE_NEEDS_YOU, severity=severity, signal=signal)

    counts = _admin_nav_attention(
        {
            "needs_you": [
                resolved("agent_share_requests", "action", "/admin/requests", 2),
                resolved("store_submissions", "action", "/admin/store/submissions", 3),
                resolved("memory_items", "action", "/admin/corporate-memory", 4),
                # Hygiene, not a request: never part of the Requests badge.
                resolved("ungranted_plugins", "warn", "/admin/access", 7),
            ]
        }
    )
    assert counts["/admin/requests"] == 9
    # The queues that own a page keep their own badge too.
    assert counts["/admin/store/submissions"] == 3
    assert counts["/admin/corporate-memory"] == 4


def test_the_requests_row_sits_right_after_overview_with_its_gloss(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    resp = c.get("/admin/users", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    nav = _rail_admin_menu(resp.text)
    assert nav.index('href="/admin"') < nav.index('href="/admin/requests"') < nav.index("rail-admin-nav__label")
    assert f'title="{ADMIN_NAV_REQUESTS["gloss"]}"' in nav
    assert ADMIN_NAV_REQUESTS["gloss"] == "Everything waiting for an admin decision"
    assert resolve_requests_active("/admin/requests") is True
    assert resolve_requests_active("/admin/agents") is False


