"""``named_browse_destinations`` (default off — ``app/switches.py``) — the
rail draws Marketplace, Data Packages, Memory and Activity center as their
own named pages instead of Library bands / a hidden profile-menu page.

Design: docs/superpowers/specs/2026-09-23-named-browse-destinations-design.md

Companion suites: ``tests/test_rail_library_bands_flag.py`` (the OFF-by-
default band rows this switch supersedes when it is on) and
``tests/test_rail_nav_vocabulary.py`` (the band rows' own "on" behavior,
unaffected by this switch when it is off).
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

NEW_ROW_IDS = ("nav-marketplace", "nav-data-packages", "nav-memory", "nav-activity")
LIBRARY_ID = "nav-artefacts"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _rail(html: str) -> str:
    return html.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]


def _row(rail: str, row_id: str) -> str | None:
    m = re.search(rf'<a\b[^>]*id="{row_id}"[^>]*>.*?</a>', rail, re.DOTALL)
    return m.group(0) if m else None


def _is_on(row: str) -> bool:
    m = re.search(r'class="([^"]*)"', row)
    assert m, f"row has no class attribute: {row}"
    return "on" in m.group(1).split()


def _get(seeded_app, path: str, follow_redirects: bool = True):
    return seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=follow_redirects)


class TestOffByDefault:
    """The default posture: no rows, no new routes rendering, everything
    reachable exactly as it was before this switch existed."""

    def test_default_render_carries_none_of_the_new_ids(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        rail = _rail(_get(seeded_app, "/library").text)
        for row_id in NEW_ROW_IDS:
            assert f'id="{row_id}"' not in rail, f"{row_id} rendered while named_browse_destinations is off"

    def test_library_row_still_renders(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        rail = _rail(_get(seeded_app, "/library").text)
        assert _row(rail, LIBRARY_ID) is not None

    def test_new_pages_302_to_the_library_band(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        r = _get(seeded_app, "/data-packages", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/library?section=data_package"
        r = _get(seeded_app, "/memory", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/library?section=memory_domain"

    def test_marketplace_and_catalog_unchanged(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        r = _get(seeded_app, "/marketplace", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/library?scope=available"
        r = _get(seeded_app, "/catalog", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/library?scope=available"

    def test_library_itself_unnarrowed(self, seeded_app, monkeypatch):
        """Off: `/library` still renders every kind, tab strip included."""
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        text = _get(seeded_app, "/library").text
        assert 'id="lib-tabs"' in text


@pytest.fixture
def _named_on(monkeypatch):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")


@pytest.mark.usefixtures("_named_on")
class TestRailRowsOn:
    ITEMS = (
        ("Marketplace", "/marketplace", "nav-marketplace"),
        ("Data packages", "/data-packages", "nav-data-packages"),
        ("Memory", "/memory", "nav-memory"),
        ("Activity center", "/me/activity", "nav-activity"),
    )

    @pytest.mark.parametrize("nav_style", [None, "topbar"])
    def test_all_four_present_with_href_icon_and_label(self, seeded_app, monkeypatch, nav_style):
        if nav_style:
            monkeypatch.setenv("AGNES_NAV_STYLE", nav_style)
        rail = _rail(_get(seeded_app, "/library").text)
        icons = set()
        for label, href, row_id in self.ITEMS:
            row = _row(rail, row_id)
            assert row is not None, f"{row_id} missing"
            assert f'href="{href}"' in row, f"{label} row has the wrong href:\n{row}"
            assert "<svg" in row, f"{label} row has no icon"
            assert f'<span class="rail-i-label">{label}</span>' in row
            icons.add(re.search(r"<svg.*?</svg>", row, re.DOTALL).group(0))
        assert len(icons) == 4, "every new row must carry its own icon, never emoji or a shared glyph"

    @pytest.mark.parametrize("nav_style", [None, "topbar"])
    def test_marketplace_data_packages_memory_are_ahead_of_library(self, seeded_app, monkeypatch, nav_style):
        if nav_style:
            monkeypatch.setenv("AGNES_NAV_STYLE", nav_style)
        rail = _rail(_get(seeded_app, "/library").text)
        bottom = rail.split('class="rail-nav rail-nav-bottom"', 1)[1]
        bottom = bottom.split('class="rail-admin"', 1)[0]
        positions = {
            "marketplace": bottom.index('id="nav-marketplace"'),
            "data_packages": bottom.index('id="nav-data-packages"'),
            "memory": bottom.index('id="nav-memory"'),
            "library": bottom.index(f'id="{LIBRARY_ID}"'),
        }
        assert positions["marketplace"] < positions["library"]
        assert positions["data_packages"] < positions["library"]
        assert positions["memory"] < positions["library"]

    def test_agents_sits_with_chats_and_activity_center_closes_the_column(self, seeded_app, monkeypatch):
        _enable_chat(seeded_app, monkeypatch)
        rail = _rail(_get(seeded_app, "/library").text)
        # Flat order: Chats · Agents · [divider] Marketplace … Library · [divider] Activity center.
        order = [
            rail.index('id="nav-chats"'),
            rail.index('id="nav-agents"'),
            rail.index('id="nav-marketplace"'),
            rail.index('id="nav-artefacts"'),
            rail.index('id="nav-activity"'),
        ]
        assert order == sorted(order), order
        top = rail.split('class="rail-nav rail-nav-bottom"', 1)[0]
        assert 'id="nav-agents"' in top, "Agents belongs with New chat and Chats under the flat layout"

    def test_named_beats_bands(self, seeded_app, monkeypatch):
        """Both switches on: the band rows never render at all — no id
        collision, no duplicate destination."""
        monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")
        rail = _rail(_get(seeded_app, "/library").text)
        assert rail.count('id="nav-marketplace"') == 1
        assert rail.count('id="nav-data-packages"') == 1
        assert rail.count('id="nav-memory"') == 1
        # The href proves it's the NAMED row, not the band row the gate hid.
        assert 'href="/marketplace" id="nav-marketplace"' in rail
        assert 'href="/library?scope=available"' not in rail


@pytest.mark.usefixtures("_named_on")
class TestActiveState:
    def test_marketplace_lights_on_its_own_path(self, seeded_app):
        rail = _rail(_get(seeded_app, "/marketplace").text)
        assert _is_on(_row(rail, "nav-marketplace"))
        assert not _is_on(_row(rail, LIBRARY_ID))

    def test_data_packages_lights_on_catalog_detail_paths_too(self, seeded_app):
        from src.repositories import data_packages_repo

        pkg = data_packages_repo().create(
            name="Active State DP", slug="active-state-dp", description="d", icon=None, color=None, created_by="admin"
        )
        _grant_everyone("data_package", pkg)
        rail = _rail(_get(seeded_app, "/catalog/p/active-state-dp").text)
        assert _is_on(_row(rail, "nav-data-packages"))

    def test_memory_lights_on_domain_detail_paths(self, seeded_app):
        dom = _make_domain("active-state-mem", "Active State Mem")
        rail = _rail(_get(seeded_app, "/memory/d/active-state-mem").text)
        assert _is_on(_row(rail, "nav-memory"))
        assert dom  # created; the slug is what the route resolves on

    def test_library_does_not_light_on_named_pages(self, seeded_app):
        for path in ("/marketplace", "/data-packages", "/memory"):
            rail = _rail(_get(seeded_app, path).text)
            assert not _is_on(_row(rail, LIBRARY_ID)), f"Library wrongly lit on {path}"

    def test_activity_lights_on_its_own_path(self, seeded_app):
        rail = _rail(_get(seeded_app, "/me/activity").text)
        assert _is_on(_row(rail, "nav-activity"))


@pytest.mark.usefixtures("_named_on")
class TestRedirectsOn:
    """Design doc §3.7, the switch-on column."""

    def test_library_section_bands_redirect_to_their_destination(self, seeded_app):
        cases = {
            "/library?section=data_package": "/data-packages",
            "/library?section=recipe": "/data-packages#recipes",
            "/library?section=memory_domain": "/memory",
            "/library?section=skill": "/marketplace?section=skill",
            "/library?section=plugin": "/marketplace?section=plugin",
            "/library?section=agent": "/marketplace?section=agent",
            "/library?scope=available": "/marketplace",
        }
        for src, dest in cases.items():
            r = _get(seeded_app, src, follow_redirects=False)
            assert r.status_code == 302, src
            assert r.headers["location"] == dest, f"{src} -> {r.headers['location']!r}, want {dest!r}"

    def test_library_own_sections_do_not_redirect(self, seeded_app):
        for src in ("/library?section=files", "/library?section=data_app", "/library?stack=in_stack"):
            r = _get(seeded_app, src, follow_redirects=False)
            assert r.status_code == 200, src

    def test_catalog_goes_to_data_packages(self, seeded_app):
        r = _get(seeded_app, "/catalog", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/data-packages"

    def test_corporate_memory_goes_to_memory_unconditionally(self, seeded_app):
        r = _get(seeded_app, "/corporate-memory", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/memory"

    def test_marketplace_renders_instead_of_redirecting(self, seeded_app):
        r = _get(seeded_app, "/marketplace", follow_redirects=False)
        assert r.status_code == 200

    def test_marketplace_tab_my_maps_to_stack_toggle(self, seeded_app):
        r = _get(seeded_app, "/marketplace?tab=my", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/marketplace?stack=in_stack"

    def test_activity_alias_redirects_in_both_states(self, seeded_app, monkeypatch):
        r = _get(seeded_app, "/activity", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/me/activity"
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        r = _get(seeded_app, "/activity", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/me/activity"

    def test_activity_center_untouched(self, seeded_app):
        """The permanently-cached 308 to /admin/activity is left exactly as
        it is — never repointed at /me/activity."""
        r = _get(seeded_app, "/activity-center", follow_redirects=False)
        assert r.status_code == 308
        assert r.headers["location"] == "/admin/activity"

    def test_apps_and_stack_unchanged(self, seeded_app):
        r = _get(seeded_app, "/stack", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/library?stack=in_stack"


@pytest.mark.usefixtures("_named_on")
class TestDestinationPages:
    def test_marketplace_heading_and_lede(self, seeded_app):
        text = _get(seeded_app, "/marketplace").text
        assert '<h1 class="page-title">Marketplace</h1>' in text
        assert "Skills, plugins and agent templates" in text

    def test_data_packages_heading_and_lede(self, seeded_app):
        text = _get(seeded_app, "/data-packages").text
        assert '<h1 class="page-title">Data packages</h1>' in text
        assert "Governed data you can query" in text

    def test_memory_heading_and_lede(self, seeded_app):
        text = _get(seeded_app, "/memory").text
        assert '<h1 class="page-title">Memory</h1>' in text
        assert "Good knowledge gets better shared" in text

    def test_library_narrows_to_files_and_apps(self, seeded_app):
        text = _get(seeded_app, "/library").text
        assert '<h1 class="page-title">Library</h1>' in text

    def test_library_on_state_has_no_tab_strip(self, seeded_app):
        text = _get(seeded_app, "/library").text
        assert 'id="lib-tabs"' not in text

    def test_marketplace_has_no_knowledge_capabilities_strip_either(self, seeded_app):
        text = _get(seeded_app, "/marketplace").text
        # The Marketplace's `#lib-tabs` is its OWN Verified/Community strip;
        # the shared Knowledge/Capabilities pair must not render here.
        assert 'data-own="knowledge"' not in text
        assert 'data-own="capabilities"' not in text

    def test_destination_pages_default_to_grid(self, seeded_app):
        for path in ("/marketplace", "/data-packages", "/memory", "/library"):
            text = _get(seeded_app, path).text
            assert "defaultView: 'grid'" in text, path

    def test_library_off_default_view_is_table(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        text = _get(seeded_app, "/library").text
        assert "defaultView: 'table'" in text

    def test_memory_empty_state_copy(self, seeded_app):
        text = _get(seeded_app, "/memory").text
        if 'data-lib-sec="memory_domain"' not in text:
            assert "Nothing in Memory yet" in text

    def test_marketplace_empty_state_copy(self, seeded_app):
        text = _get(seeded_app, "/marketplace").text
        if 'data-lib-sec="skill"' not in text and 'data-lib-sec="plugin"' not in text:
            assert "Nothing in the marketplace yet" in text


def _skill_entity(*, owner: str, owner_name: str, name: str, verified: bool) -> str:
    from src.db import get_system_db
    from src.repositories.store_entities import StoreEntitiesRepository

    conn = get_system_db()
    eid = uuid.uuid4().hex
    repo = StoreEntitiesRepository(conn)
    repo.create(
        id=eid,
        owner_user_id=owner,
        owner_username=owner_name,
        type="skill",
        name=name,
        description=f"{name} description",
        category="Productivity",
        version="1.0.0",
        visibility_status="approved",
    )
    if verified:
        repo.set_verification(eid, "verified", by_user_id="admin1")
    return eid


def _make_domain(slug: str, name: str) -> str:
    from src.db import get_system_db
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = get_system_db()
    return MemoryDomainsRepository(conn).create(
        slug=slug, name=name, description=f"{name} desc", icon="🎯", color="#dcfce7", created_by="test"
    )


def _grant_everyone(resource_type: str, resource_id: str):
    """Grant *resource_id* to the Everyone group, REQUIRED tier, and add the
    admin test user as an explicit member — seeded_app's admin does not
    carry the auto-membership real Google/email sign-in stamps at login, and
    the grant-backed kinds (data packages, memory domains, ...) stay grant-
    scoped even for an admin (see `library_page`'s own docstring)."""
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    row = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()
    assert row, "Everyone group must be seeded"
    UserGroupMembersRepository(conn).add_member("admin1", row[0], source="test")
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
        "requirement, assigned_at, assigned_by) VALUES (?, ?, ?, ?, 'required', CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), row[0], resource_type, resource_id],
    )


@pytest.mark.usefixtures("_named_on")
class TestSectionsAreActuallyNarrowed:
    """A destination's page must hold ONLY its own kinds — not merely the
    right heading over the same unnarrowed inventory."""

    def test_data_packages_page_excludes_memory_and_marketplace_rows(self, seeded_app):
        from src.repositories import data_packages_repo

        pkg = data_packages_repo().create(
            name="DP Scope Check", slug="dp-scope-check", description="d", icon=None, color=None, created_by="admin"
        )
        _grant_everyone("data_package", pkg)
        dom = _make_domain("dp-scope-mem", "DP Scope Memory")
        _grant_everyone("memory_domain", dom)
        _skill_entity(owner="admin1", owner_name="admin", name="DP Scope Skill", verified=False)

        text = _get(seeded_app, "/data-packages").text
        assert "DP Scope Check" in text
        assert "DP Scope Memory" not in text
        assert "DP Scope Skill" not in text

    def test_memory_page_excludes_data_packages_and_marketplace_rows(self, seeded_app):
        from src.repositories import data_packages_repo

        dom = _make_domain("mem-scope-check", "Mem Scope Check")
        _grant_everyone("memory_domain", dom)
        pkg = data_packages_repo().create(
            name="Mem Scope Package",
            slug="mem-scope-package",
            description="d",
            icon=None,
            color=None,
            created_by="admin",
        )
        _grant_everyone("data_package", pkg)
        _skill_entity(owner="admin1", owner_name="admin", name="Mem Scope Skill", verified=False)

        text = _get(seeded_app, "/memory").text
        assert "Mem Scope Check" in text
        assert "Mem Scope Package" not in text
        assert "Mem Scope Skill" not in text

    def test_marketplace_verified_and_community_tabs_split_correctly(self, seeded_app):
        _skill_entity(owner="admin1", owner_name="admin", name="Verified Skill X", verified=True)
        _skill_entity(owner="admin1", owner_name="admin", name="Community Skill X", verified=False)

        def _row(text: str, name: str) -> str:
            # The `<tr class="lib-row …">` that names the item.
            for chunk in text.split('<tr class="lib-row')[1:]:
                row = chunk.split("</tr>", 1)[0]
                if name in row:
                    return row
            raise AssertionError(f"no row for {name}")

        verified_text = _get(seeded_app, "/marketplace?tab=verified").text
        # BOTH tabs' rows are in the document — that is what lets a search on
        # one tab count its matches on the other — each tagged with its trust
        # tab, and the other tab's rows arrive hidden so first paint shows the
        # open tab alone.
        v_row = _row(verified_text, "Verified Skill X")
        c_row = _row(verified_text, "Community Skill X")
        assert 'data-tab="verified"' in v_row and " hidden" not in v_row.split(">", 1)[0]
        assert 'data-tab="community"' in c_row and " hidden" in c_row.split(">", 1)[0]

        community_text = _get(seeded_app, "/marketplace?tab=community").text
        assert " hidden" in _row(community_text, "Verified Skill X").split(">", 1)[0]
        assert " hidden" not in _row(community_text, "Community Skill X").split(">", 1)[0]

        # The strip IS the filter engine's segmented control (`#lib-tabs`,
        # `data-own`) so the cross-tab notice works, and each tab is still a
        # real URL.
        strip = verified_text.split('id="lib-tabs"', 1)[1].split("</div>", 1)[0]
        assert (
            'data-url-param="tab"' in verified_text.split('id="lib-tabs"', 1)[0][-200:]
            or 'data-url-param="tab"' in verified_text
        )
        assert 'href="/marketplace?tab=verified"' in strip and 'data-own="verified"' in strip
        assert 'href="/marketplace?tab=community"' in strip and 'data-own="community"' in strip
        assert 'id="lib-crosstab"' in verified_text


@pytest.mark.usefixtures("_named_on")
class TestEmptyDestinationOutranksUngrantedLibraryCopy:
    """A member on /memory with an ungranted collection somewhere in the
    workspace reads Memory's own empty state, not the Library-wide "Nothing
    has been shared with you yet" with an Upload a file button whose upload
    would land in the Library (Devin Review on #2756)."""

    def test_memory_member_sees_memory_copy_not_upload(self, seeded_app):
        _make_domain("ungranted-dom", "Ungranted Domain")
        page = seeded_app["client"].get("/memory", headers=_auth(seeded_app["analyst_token"])).text
        assert "Nothing in Memory yet" in page
        assert "Nothing has been shared with you yet" not in page
        empty = page.split('class="lib-empty"', 1)[1].split("</div>", 1)[0]
        assert "Upload a file" not in empty


@pytest.mark.usefixtures("_named_on")
class TestDraftsBelongToMarketplace:
    def test_drafts_host_only_where_skills_are_built(self, seeded_app):
        assert 'id="lib-drafts"' in _get(seeded_app, "/marketplace").text
        # The on-state Library builds nothing (its "+ Add" has no Build entry),
        # so a skill draft has no home there either.
        assert 'id="lib-drafts"' not in _get(seeded_app, "/library").text
        assert 'id="lib-drafts"' not in _get(seeded_app, "/data-packages").text
        assert 'id="lib-drafts"' not in _get(seeded_app, "/memory").text

    def test_off_state_library_keeps_drafts(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        assert 'id="lib-drafts"' in _get(seeded_app, "/library").text


@pytest.mark.usefixtures("_named_on")
class TestBuilderHandOff:
    """The skill/plugin builders redirect to `/library?new=<id>`. Under the
    switch that Library holds no skills, so the arrival is routed to the
    destination that owns the item, on the tab that shows it (Devin Review
    on #2756). Off, `/library?new=` renders the Library exactly as before."""

    def test_new_store_entity_redirects_to_marketplace_on_its_tab(self, seeded_app):
        eid = _skill_entity(owner="analyst1", owner_name="analyst", name="Fresh Skill", verified=False)
        r = seeded_app["client"].get(
            f"/library?new={eid}", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
        )
        assert r.status_code == 302
        assert r.headers["location"] == f"/marketplace?new={eid}"
        page = _get(seeded_app, r.headers["location"]).text
        # The Community tab is open (the author's own skill is not verified)…
        strip = page.split('id="lib-tabs"', 1)[1].split("</div>", 1)[0]
        assert 'data-own="community"' in strip.split("is-active", 1)[0] or (
            "is-active" in strip.split('data-own="community"', 1)[0].rsplit("<a", 1)[-1]
        )
        # …and the new row is in the document for the reveal to find.
        assert f'data-item-id="{eid}"' in page

    def test_unknown_new_id_stays_on_the_library(self, seeded_app):
        r = seeded_app["client"].get(
            "/library?new=does-not-exist", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
        )
        assert r.status_code == 200

    def test_off_state_new_id_is_untouched(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        eid = _skill_entity(owner="analyst1", owner_name="analyst", name="Off Skill", verified=False)
        r = seeded_app["client"].get(
            f"/library?new={eid}", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
        )
        assert r.status_code == 200


def _enable_chat(seeded_app, monkeypatch) -> None:
    """Chat enabled AND an explicit grant — the rail gates its whole chat zone
    on `has_explicit_grant`, which admin god-mode does not short-circuit (same
    recipe as tests/test_ui_layout_theme.py::TestRailChatsDestination)."""
    from types import SimpleNamespace

    from app.auth import access

    monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)


class TestFlatRailLayout:
    """`named_browse_destinations` also flattens the rail: no conversation
    list in the column, Chats is an ordinary row (not the collapsed-only
    stand-in), one divider, then the destinations directly beneath.

    The off state must be byte-for-byte today's rail: the list renders, the
    Chats row folds away when the rail is expanded, no `rail-flat` class.
    """

    @pytest.mark.usefixtures("_named_on")
    @pytest.mark.parametrize("nav_style", [None, "topbar"])
    def test_on_drops_the_list_and_flattens(self, seeded_app, monkeypatch, nav_style):
        if nav_style:
            monkeypatch.setenv("AGNES_NAV_STYLE", nav_style)
        _enable_chat(seeded_app, monkeypatch)
        resp = _get(seeded_app, "/marketplace")
        assert resp.status_code == 200, resp.text
        rail = _rail(resp.text)
        nav_open = rail.split(">", 1)[0]
        assert "rail-flat" in nav_open, nav_open
        assert 'class="rail-history"' not in rail
        assert 'id="rail-history"' not in rail
        assert 'class="rail-history-all"' not in rail
        chats = _row(rail, "nav-chats")
        assert chats is not None
        assert "rail-i--collapsed-only" not in chats, chats
        # Order: New chat, then Chats, then the first destination.
        positions = [rail.index('href="/chat"'), rail.index('id="nav-chats"'), rail.index('id="nav-marketplace"')]
        assert positions == sorted(positions), positions
        # A divider sits between the browse destinations and Activity center.
        assert rail.count('class="rail-divider"') == 1
        assert rail.index('id="nav-artefacts"') < rail.index('class="rail-divider"') < rail.index('id="nav-activity"')

    @pytest.mark.usefixtures("_named_on")
    def test_on_divider_and_bottom_pinning_are_styled(self):
        from pathlib import Path

        css = Path("app/web/static/css/rail.css").read_text()
        flat_bottom = css.split(".rail.rail-flat .rail-nav-bottom {", 1)[1].split("}", 1)[0]
        assert "border-top: 1px solid var(--ds-border)" in flat_bottom
        # Admin follows Activity center as a row of the same group: no divider
        # of its own, no bottom pinning (the foot keeps that).
        flat_admin = css.split(".rail.rail-flat .rail-admin {", 1)[1].split("}", 1)[0]
        assert "border-top: 0" in flat_admin
        assert "margin-top: auto" not in flat_admin

    def test_off_keeps_the_list_and_the_folding_chats_row(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        _enable_chat(seeded_app, monkeypatch)
        resp = _get(seeded_app, "/library")
        rail = _rail(resp.text)
        assert "rail-flat" not in rail.split(">", 1)[0]
        assert 'class="rail-divider"' not in rail
        assert 'class="rail-history"' in rail
        assert 'class="rail-history-all"' in rail
        chats = _row(rail, "nav-chats")
        assert chats is not None and "rail-i--collapsed-only" in chats


@pytest.mark.usefixtures("_named_on")
class TestFlatRailWithoutChat:
    """A reader without a chat grant (chat is default-deny) must still get the
    Agents row under the flat layout, and no divider drawn under nothing.
    Found on a Postgres preview where the admin had no grant yet."""

    def test_agents_row_renders_without_a_chat_grant(self, seeded_app):
        text = _get(seeded_app, "/library").text  # seeded_app has no chat grant
        assert 'id="nav-agents"' in text
        assert "data-first-zone" not in text  # Agents opened zone 1, so the divider has something above it

    def test_no_orphan_divider_when_nothing_renders_above(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_AGENT_PROFILES_ENABLED", "0")
        text = _get(seeded_app, "/library").text
        assert 'id="nav-agents"' not in text
        assert "data-first-zone" in text
        css = Path("app/web/static/css/rail.css").read_text(encoding="utf-8")
        assert ".rail.rail-flat .rail-nav-bottom[data-first-zone]" in css

    def test_recipes_anchor_exists_for_the_section_redirect(self):
        # `/library?section=recipe` → `/data-packages#recipes`; the fragment needs a target.
        lib = Path("app/web/templates/library.html").read_text(encoding="utf-8")
        assert "{% if sec.key == 'recipe' %} id=\"recipes\"{% endif %}" in lib

    def test_data_packages_empty_state_speaks_to_the_admin(self):
        from app.web.browse_destinations import DATA_PACKAGES

        assert DATA_PACKAGES.empty_body_admin.startswith("You are the admin here")
        assert DATA_PACKAGES.empty_actions[0]["href"] == "/admin/data-sources"
        assert DATA_PACKAGES.empty_actions[0]["admin_only"] is True


class TestTourSwitchStamp:
    """The welcome tour describes a different Library under the switch, and
    tour.js learns which from one flag `_app_scripts.html` stamps."""

    def test_switch_on_stamps_true(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
        text = _get(seeded_app, "/library").text
        assert "window._agNamedDestinations = true;" in text

    def test_switch_off_stamps_false(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        text = _get(seeded_app, "/library").text
        assert "window._agNamedDestinations = false;" in text


@pytest.mark.usefixtures("_named_on")
class TestAuditFollowUps:
    """Findings from the hands-on UX audit, pinned so they stay fixed."""

    def test_definitions_page_belongs_to_data_packages(self, seeded_app):
        resp = _get(seeded_app, "/semantic-layer")
        assert resp.status_code == 200, resp.text
        assert 'href="/data-packages"' in resp.text.split("</h1>", 1)[0] or 'href="/data-packages"' in resp.text
        rail = _rail(resp.text)
        assert _is_on(_row(rail, "nav-data-packages"))
        assert not _is_on(_row(rail, "nav-artefacts"))

    def test_memory_empty_state_speaks_to_the_admin_as_the_admin(self, seeded_app):
        text = _get(seeded_app, "/memory").text
        assert "You are the admin here" in text
        assert "Ask on your team channel" not in text
        assert ">Create memory</a>" in text

    def test_library_add_menu_has_no_empty_heading(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_DATA_APPS_ENABLED", raising=False)
        text = _get(seeded_app, "/library").text
        menu = text.split('id="lib-new-menu"', 1)[1].split("</div>\n      </div>", 1)[0]
        # With data apps off, the only workspace-level entry the on-state
        # Library could offer is gone — so its heading must be gone too.
        assert "Create for the workspace" not in menu
        assert "Upload a file" in menu

    def test_destination_pages_do_not_persist_a_folded_group(self, seeded_app):
        text = _get(seeded_app, "/data-packages").text
        assert "const PERSIST_COLLAPSE = false;" in text


@pytest.mark.usefixtures("_named_on")
class TestQaWalkBackLinks:
    """Back links and rail state found wrong by the 2026-09-24 browse QA walk
    of a live instance with the switch on."""

    def test_memory_card_back_link_returns_to_memory(self, seeded_app):
        dom = _make_domain("qa-back-mem", "QA Back Memory")
        _grant_everyone("memory_domain", dom)
        page = _get(seeded_app, "/memory").text
        # The card no longer claims the reader came from the Library …
        assert "/memory/d/qa-back-mem?source=library" not in page
        assert "/memory/d/qa-back-mem?source=memory" in page
        # … so the detail page's back link returns to /memory, not /library.
        detail = _get(seeded_app, "/memory/d/qa-back-mem?source=memory").text
        assert "Back to library" not in detail
        assert 'href="/memory"' in detail

    def test_memory_card_off_state_keeps_library_source(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        dom = _make_domain("qa-back-mem-off", "QA Back Memory Off")
        _grant_everyone("memory_domain", dom)
        assert "/memory/d/qa-back-mem-off?source=library" in _get(seeded_app, "/library").text

    def test_community_item_back_link_opens_community_tab(self, seeded_app):
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Community Skill", verified=False)
        page = _get(seeded_app, f"/marketplace/flea/{eid}?from=library").text
        assert 'href="/marketplace?tab=community"' in page
        assert "All community skills" in page

    def test_verified_item_back_link_opens_verified_tab(self, seeded_app):
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Verified Skill", verified=True)
        page = _get(seeded_app, f"/marketplace/flea/{eid}").text
        assert 'href="/marketplace?tab=verified"' in page
        assert "All verified skills" in page

    def test_off_state_flea_back_link_unchanged(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Off Skill", verified=False)
        page = _get(seeded_app, f"/marketplace/flea/{eid}").text
        assert "/marketplace?tab=community" not in page
        assert 'href="/library?section=skill"' in page

    def test_builder_belongs_to_marketplace(self, seeded_app):
        page = _get(seeded_app, "/skills?type=skill").text
        assert '<a class="sk-back" href="/marketplace">← Marketplace</a>' in page
        rail = _rail(page)
        assert _is_on(_row(rail, "nav-marketplace"))
        assert not _is_on(_row(rail, LIBRARY_ID))

    def test_builder_off_state_goes_back_to_library(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        page = _get(seeded_app, "/skills?type=skill").text
        assert '<a class="sk-back" href="/library">← Library</a>' in page

    def test_section_redirect_opens_the_band(self, seeded_app):
        page = _get(seeded_app, "/marketplace?section=skill").text
        assert 'const OPEN_SEC = "skill";' in page


class TestCollapsedStripNamesEveryRow:
    """The user-collapsed 56px strip parked every `.rail-i-label` at
    `visibility: hidden`, which also drops it from the accessibility tree, so
    screen readers met a column of unnamed links. The label stays the row's
    one name source (no `aria-label` copy — tests/test_web_admin_nav.py), so
    the strip keeps it `visible` and hides it by opacity. The lit row says so
    to assistive tech with `aria-current="page"` (browse QA walk, 2026-09-24)."""

    def test_collapsed_row_labels_stay_in_the_accessibility_tree(self):
        css = (Path(__file__).resolve().parents[1] / "app/web/static/css/rail.css").read_text()
        rule = css.split('html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-i-label {', 1)[1].split("}", 1)[0]
        assert "visibility: visible" in rule
        # It must come AFTER the shared hide rule it overrides (same specificity).
        hide = css.index('html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-i-label,')
        assert hide < css.index('html[data-ui-layout="rail"] .rail.rail-icon-mode .rail-i-label {')

    def test_active_row_carries_aria_current(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
        rail = _rail(_get(seeded_app, "/me/activity").text)
        assert 'aria-current="page"' in _row(rail, "nav-activity")
        assert rail.count('aria-current="page"') == 1


@pytest.mark.usefixtures("_named_on")
class TestSectionHandOffOpensTheTabThatHoldsIt:
    """`/library?section=skill` showed Verified and Community skills together;
    its redirect to `/marketplace?section=skill` must not land on an empty
    Verified band when the only skill is Community (Devin Review on #2844)."""

    def _active_tab(self, page: str) -> str:
        strip = page.split('id="lib-tabs"', 1)[1].split("</div>", 1)[0]
        for a in re.findall(r"<a\b[^>]*>", strip):
            if "is-active" in a:
                return re.search(r'data-own="(\w+)"', a).group(1)
        raise AssertionError("no active tab")

    def test_community_only_band_opens_community(self, seeded_app):
        _skill_entity(owner="admin1", owner_name="admin", name="Lonely Community Skill", verified=False)
        assert self._active_tab(_get(seeded_app, "/marketplace?section=skill").text) == "community"

    def test_band_with_verified_rows_opens_verified(self, seeded_app):
        _skill_entity(owner="admin1", owner_name="admin", name="Band Verified Skill", verified=True)
        _skill_entity(owner="admin1", owner_name="admin", name="Band Community Skill", verified=False)
        assert self._active_tab(_get(seeded_app, "/marketplace?section=skill").text) == "verified"

    def test_explicit_tab_wins(self, seeded_app):
        _skill_entity(owner="admin1", owner_name="admin", name="Explicit Tab Skill", verified=False)
        assert self._active_tab(_get(seeded_app, "/marketplace?section=skill&tab=verified").text) == "verified"
