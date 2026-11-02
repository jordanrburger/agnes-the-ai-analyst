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

import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("server_rail")

NEW_ROW_IDS = ("nav-marketplace", "nav-data-packages", "nav-memory", "nav-activity")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _get(seeded_app, path: str, follow_redirects: bool = True):
    return seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=follow_redirects)


class TestOffByDefault:
    """The default posture: no rows, no new routes rendering, everything
    reachable exactly as it was before this switch existed."""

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


@pytest.mark.usefixtures("_named_on")
class TestRedirectsOn:
    """Design doc §3.7, the switch-on column."""

    def test_library_section_bands_redirect_to_their_destination(self, seeded_app):
        cases = {
            "/library?section=data_package": "/data-packages",
            "/library?section=recipe": "/data-packages?section=recipe",
            "/library?section=memory_domain": "/memory",
            "/library?section=skill": "/marketplace?section=skill",
            "/library?section=plugin": "/marketplace?section=plugin",
            "/library?section=agent": "/agents?view=templates",
            "/library?scope=available": "/marketplace",
            "/library?view=connections&sel=mcp_source%3Alinear": "/settings/connections?source=linear",
            "/library?view=connections": "/settings/connections",
            "/library?view=connections&sel=mcp_source%3Alinear&connect_error=as_denied&retry=linear": (
                "/settings/connections?source=linear&connect_error=as_denied&retry=linear"
            ),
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
    def test_marketplace_serves_the_spa_shell(self, seeded_app):
        assert 'id="agnes-spa"' in _get(seeded_app, "/marketplace").text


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


@pytest.mark.usefixtures("_named_on")
class TestBuilderHandOff:
    """The skill/plugin builders redirect to `/library?new=<id>`. Under the
    switch that Library holds no skills, so the arrival is routed to the
    destination that owns the item, on the tab that shows it (Devin Review
    on #2756). Off, `/library?new=` renders the Library exactly as before."""

    def test_new_store_entity_redirects_to_marketplace(self, seeded_app):
        eid = _skill_entity(owner="analyst1", owner_name="analyst", name="Fresh Skill", verified=False)
        r = seeded_app["client"].get(
            f"/library?new={eid}", headers=_auth(seeded_app["analyst_token"]), follow_redirects=False
        )
        assert r.status_code == 302
        assert r.headers["location"] == f"/marketplace?new={eid}"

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


@pytest.mark.usefixtures("_named_on")
class TestQaWalkBackLinks:
    """Back links and rail state found wrong by the 2026-09-24 browse QA walk
    of a live instance with the switch on."""

    def test_community_item_back_link_opens_community_tab(self, seeded_app):
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Community Skill", verified=False)
        back = _get(seeded_app, f"/api/marketplace/flea/{eid}/viewer").json()["back"]
        assert back["href"] == "/marketplace?tab=community"
        assert back["label"] == "All community skills"

    def test_verified_item_back_link_opens_verified_tab(self, seeded_app):
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Verified Skill", verified=True)
        back = _get(seeded_app, f"/api/marketplace/flea/{eid}/viewer").json()["back"]
        assert back["href"] == "/marketplace?tab=verified"
        assert back["label"] == "All verified skills"

    def test_off_state_flea_back_link_unchanged(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
        eid = _skill_entity(owner="admin1", owner_name="admin", name="QA Off Skill", verified=False)
        back = _get(seeded_app, f"/api/marketplace/flea/{eid}/viewer").json()["back"]
        assert back["href"] == "/library?section=skill"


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
