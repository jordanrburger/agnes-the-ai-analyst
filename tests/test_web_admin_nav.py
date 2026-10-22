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

import pytest

from app.web.spa import load_spa_routes
from app.web.admin_nav import (
    ADMIN_NAV_HOME,
    ADMIN_NAV_OFFNAV,
    ADMIN_NAV_SECTIONS,
    resolve_active_href,
    resolve_active_section_key,
    resolve_section_tabs,
    visible_sections,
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
ADMIN_NAV_JS = Path("app/web/static/js/admin/admin_nav.js").read_text(encoding="utf-8")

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
    prefixes = [ADMIN_NAV_HOME["href"]]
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

    def test_every_section_has_a_distinct_key_and_icon(self) -> None:
        keys = [s["key"] for s in ADMIN_NAV_SECTIONS]
        icons = [s["icon"] for s in ADMIN_NAV_SECTIONS]
        assert len(keys) == len(set(keys)), keys
        assert all(icons), "every section must carry an icon name for the collapsed rail"

class TestAdminNavActiveState:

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

    def test_only_one_item_renders_is_active_for_each_page(self, seeded_app) -> None:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        def _auth(t: str) -> dict:
            return {"Authorization": f"Bearer {t}"}

        for path, expected in (("/admin/users", "People"), ("/admin/groups", "Access"), ("/_legacy/admin/tables", "Data")):
            resp = c.get(path, headers=_auth(token))
            assert resp.status_code == 200, resp.text
            assert _active_labels(_rail_admin_menu(resp.text)) == [expected], path

        resp = c.get("/admin/mcp-sources", headers=_auth(token))
        assert _active_labels(_rail_admin_menu(resp.text)) == ["MCP sources"]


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

    def test_the_heading_treatment_is_scoped_to_the_rail_chrome(self, seeded_app) -> None:
        """The bigger title and the chip both hang off `--mode`, so the default
        chrome's uppercase label rule is the one that still applies there."""
        css = Path("app/web/static/css/admin-nav.css").read_text(encoding="utf-8")
        assert ".admin-nav__head--mode .admin-nav__title {" in css
        assert ".admin-nav__instance {" in css
        # The base rule keeps the uppercase treatment for topnav.
        base = css.split(".admin-nav__title {", 1)[1].split("}", 1)[0]
        assert "text-transform: var(--tt-label, uppercase)" in base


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
        for path in ("/_legacy/admin/mcp-sources/new", "/admin/data-packages/new", "/admin/linked-apps"):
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

    def test_toggle_js_loaded_on_every_rail_page(self, seeded_app, monkeypatch) -> None:
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        c = seeded_app["client"]
        for path in ("/admin/users", "/library"):
            text = c.get(path, headers=self._auth(seeded_app["admin_token"])).text
            assert "js/rail_toggle.js" in text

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

    def test_an_opened_section_scrolls_its_pages_into_view(self) -> None:
        handler = ADMIN_NAV_JS.split("const willOpen = !!(body && body.hidden);", 1)[1].split("writeSectionState(", 1)[0]
        assert "if (willOpen) revealBody(group);" in handler, "a section at the foot opened below the fold"
        assert "if (other !== group) setGroupOpen(other, false);" in handler, "one admin section open at a time"
        reveal = ADMIN_NAV_JS.split("function revealBody(group) {", 1)[1].split("\n  }\n", 1)[0]
        assert "scrollBy" in reveal and "prefers-reduced-motion" in reveal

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

    def test_every_other_section_keeps_the_plain_strip(self) -> None:
        """`chain` is what switches `_admin_tabs.html` to the flow variant,
        so a stray chain elsewhere would silently redraw that section."""
        from app.web.admin_nav import resolve_section_tabs

        for path in ("/admin/users", "/admin/access"):
            for tab in resolve_section_tabs(path):
                assert not tab["chain"], (path, tab["label"])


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

    counts = attention_counts([("/admin/store/submissions", 2), ("/admin/improvement", 3), ("/nowhere", 9)])
    assert counts["/admin/store/submissions"] == 2
    assert counts["/admin/improvement"] == 3
    assert counts["section:library"] == 2
    assert counts["section:improvement"] == 3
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
                resolved("memory", "action", "/admin/improvement", 3),
                resolved("lint", "warn", "/admin/store/lint", 4),
                resolved("broken", "action", "/admin/store/submissions", 0, failed=True),
            ]
        }
    )
    assert counts == {"/admin/improvement": 3, "section:improvement": 3}


def test_agents_item_carries_its_own_tab_strip():
    """Agents is one sidebar row (an item of a group) with a two-tab strip on
    its pages: the inventory and the share requests waiting for a decision."""

    def strip(path):
        return [(t["label"], t["href"], t["active"]) for t in resolve_section_tabs(path)]

    assert strip("/admin/agents") == [
        ("All agents", "/admin/agents", True),
        ("Requests", "/admin/agents/requests", False),
    ]
    assert strip("/admin/agents/requests") == [
        ("All agents", "/admin/agents", False),
        ("Requests", "/admin/agents/requests", True),
    ]
    # The sidebar still lights the one Agents row on both pages.
    assert resolve_active_href("/admin/agents/requests") == "/admin/agents"
    # Other group items stay strip-less.
    assert resolve_section_tabs("/admin/issues") == []


def test_there_is_no_standalone_requests_page_or_menu_row():
    hrefs = [e["href"] for s in ADMIN_NAV_SECTIONS for e in _section_entries(s)]
    assert "/admin/requests" not in hrefs
    agents = next(
        e for s in ADMIN_NAV_SECTIONS for e in s.get("items", ()) if e["href"] == "/admin/agents"
    )
    assert agents["gloss"] == "Every agent people built, and requests to share one"


IMPROVEMENT_TABS = [
    ("Review", "/admin/improvement"),
    ("Corporate memory", "/admin/improvement/items"),
    ("Conflicts", "/admin/improvement/conflicts"),
    ("Source gaps", "/admin/improvement/source-gaps"),
    ("Open questions", "/admin/improvement/questions"),
    ("Loop health", "/admin/improvement/health"),
    ("Impact", "/admin/improvement/impact"),
]


def _labelled_halves(sections: list[dict]) -> list[tuple[str, str]]:
    return [(s["divider_before"], s["key"]) for s in sections if s.get("divider_before")]


def test_the_two_halves_are_labelled():
    assert _labelled_halves(ADMIN_NAV_SECTIONS) == [("Manage", "people"), ("Maintain", "library")]


def test_improvement_is_its_own_destination_in_the_manage_half():
    keys = [s["key"] for s in ADMIN_NAV_SECTIONS]
    assert keys.index("access") < keys.index("improvement") < keys.index("library")
    section = next(s for s in ADMIN_NAV_SECTIONS if s["key"] == "improvement")
    assert section["href"] == "/admin/improvement"
    assert "items" not in section
    assert [(t["label"], t["href"]) for t in section["tabs"]] == IMPROVEMENT_TABS
    content = next(s for s in ADMIN_NAV_SECTIONS if s["key"] == "library")
    assert "Improvement" not in [i["label"] for i in content["items"]]


def test_a_section_level_when_drops_the_whole_section():
    assert "improvement" in [s["key"] for s in visible_sections(lambda flag: True)]
    off = visible_sections(lambda flag: flag != "can_corporate_memory")
    assert "improvement" not in [s["key"] for s in off]
    assert _labelled_halves(off) == [("Manage", "people"), ("Maintain", "library")]


def test_a_dropped_section_hands_its_divider_to_the_next_visible_one():
    import app.web.admin_nav as nav

    opener = {"key": "a", "label": "A", "icon": "x", "href": "/admin/a", "divider_before": "Half", "when": "off"}
    follower = {"key": "b", "label": "B", "icon": "x", "href": "/admin/b"}
    original = nav.ADMIN_NAV_SECTIONS
    nav.ADMIN_NAV_SECTIONS = [opener, follower]
    try:
        assert nav.visible_sections(lambda flag: False) == [{**follower, "divider_before": "Half"}]
        assert follower.get("divider_before") is None
    finally:
        nav.ADMIN_NAV_SECTIONS = original


def test_entry_level_when_still_filters_rows_and_badges_still_land():
    studio_off = visible_sections(lambda flag: flag != "can_studio")
    content = next(s for s in studio_off if s["key"] == "library")
    assert "Studio" not in [i["label"] for i in content["items"]]
    assert "Marketplaces" in [i["label"] for i in content["items"]]


@pytest.mark.parametrize(
    "path",
    [
        "/admin/improvement",
        "/admin/improvement/proposals/abc-123",
        "/admin/improvement/items",
        "/admin/improvement/items/mem-1",
        "/admin/improvement/conflicts",
        "/admin/improvement/source-gaps",
        "/admin/improvement/questions",
        "/admin/improvement/health",
        "/admin/improvement/impact",
    ],
)
def test_every_improvement_page_lights_the_section_and_one_tab(path):
    assert resolve_active_section_key(path) == "improvement"
    tabs = resolve_section_tabs(path)
    assert [(t["label"], t["href"]) for t in tabs] == IMPROVEMENT_TABS
    assert sum(t["active"] for t in tabs) == 1


def test_the_proposal_detail_page_keeps_the_review_tab_lit():
    active = [t["label"] for t in resolve_section_tabs("/admin/improvement/proposals/abc") if t["active"]]
    assert active == ["Review"]


def _rail_for(seeded_app, monkeypatch, path, memory_on):
    from app.web import spa

    monkeypatch.setattr("app.web.router.delivery_enabled", lambda: memory_on)
    monkeypatch.setitem(spa.GUARDS, "corporate_memory_v2", lambda: memory_on)
    resp = seeded_app["client"].get(
        path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}", "Accept": "text/html"}
    )
    assert resp.status_code == 200, resp.text
    return resp.text


class TestImprovementSectionRendering:
    def test_the_rail_shows_improvement_as_a_flat_row_when_memory_is_on(self, seeded_app, monkeypatch) -> None:
        html = _rail_for(seeded_app, monkeypatch, "/admin/users", True)
        menu = _rail_admin_menu(html)
        assert 'href="/admin/improvement"' in menu
        assert "Improvement" in menu
        assert menu.index("Access") < menu.index('href="/admin/improvement"') < menu.index(">Maintain<")

    def test_the_rail_has_no_improvement_row_when_memory_is_off(self, seeded_app, monkeypatch) -> None:
        html = _rail_for(seeded_app, monkeypatch, "/admin/users", False)
        menu = _rail_admin_menu(html)
        assert 'href="/admin/improvement"' not in menu
        assert ">Maintain<" in menu and ">Manage<" in menu

    def test_content_no_longer_lists_improvement(self, seeded_app, monkeypatch) -> None:
        html = _rail_for(seeded_app, monkeypatch, "/admin/marketplaces", True)
        body = html.split('id="admin-nav-body-library"', 1)[1].split("</div>", 1)[0]
        assert "/admin/improvement" not in body


class TestCuratorImprovementEntry:
    def _decide(self, monkeypatch, *, admin, reachable, user=None):
        from app.web.router import _memory_review_nav_enabled

        monkeypatch.setattr("app.auth.access.is_admin_session", lambda u: admin)
        monkeypatch.setattr("src.corporate_memory.curation.memory_review_reachable", lambda u: reachable)
        return _memory_review_nav_enabled({"id": "u1"} if user is None else user)

    def test_a_curator_gets_the_entry(self, monkeypatch) -> None:
        assert self._decide(monkeypatch, admin=False, reachable=True) is True

    def test_a_plain_user_gets_nothing(self, monkeypatch) -> None:
        assert self._decide(monkeypatch, admin=False, reachable=False) is False

    def test_an_admin_keeps_the_admin_menu_instead(self, monkeypatch) -> None:
        assert self._decide(monkeypatch, admin=True, reachable=True) is False

    def test_no_user_gets_nothing(self, monkeypatch) -> None:
        from app.web.router import _memory_review_nav_enabled

        assert _memory_review_nav_enabled(None) is False

    def test_a_failing_lookup_hides_the_entry(self, monkeypatch) -> None:
        from app.web.router import _memory_review_nav_enabled

        def boom(user):
            raise RuntimeError("down")

        monkeypatch.setattr("src.corporate_memory.curation.memory_review_reachable", boom)
        monkeypatch.setattr("app.auth.access.is_admin_session", lambda u: False)
        assert _memory_review_nav_enabled({"id": "u1"}) is False


def test_by_person_lights_only_on_its_own_lens():
    from app.web.admin_nav import resolve_section_tabs

    lit = {t["label"]: t["active"] for t in resolve_section_tabs("/admin/access", "by=person")}
    bare = {t["label"]: t["active"] for t in resolve_section_tabs("/admin/access", "")}

    assert lit["By person"] is True and lit["By group"] is False
    assert bare["By person"] is False and bare["By group"] is True
