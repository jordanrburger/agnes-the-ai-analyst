"""Admin dashboard page (GET /admin).

`/admin` used to be a card grid indexing every admin surface — a second copy
of the sidebar (`app/web/admin_nav.py`) rendered beside the first. The grid is
gone; the page now answers "what needs my attention?" from the signal registry
in `app/web/admin_signals.py`, and the sidebar is the only admin navigation.

This suite covers the three things that consolidation put at risk:

  * the gate still holds (unchanged);
  * the dashboard renders its zones, and an instance with empty queues gets an
    explicit all-clear rather than a wall of zeros;
  * NOTHING became unreachable when the grid was deleted — every destination
    it carried, including the three that were not sidebar entries before, is
    still linked from this page.
"""

from __future__ import annotations

from pathlib import Path

_HUB_SRC = Path("app/web/templates/admin_hub.html").read_text(encoding="utf-8")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAdminDashboard:
    def test_admin_sees_both_zones(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/_legacy/admin", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        body = resp.text
        assert "Needs you" in body
        assert "Needs fixing" in body

    def test_empty_queues_render_an_explicit_all_clear(self, seeded_app):
        """A seeded instance has nothing pending. Rule 1 of the registry: a
        clear signal renders NOTHING, and the zone collapses to one line — a
        dashboard of zeros is one nobody reads."""
        c = seeded_app["client"]
        body = c.get("/_legacy/admin", headers=_auth(seeded_app["admin_token"])).text
        assert "Nothing needs your attention." in body

    def test_needs_fixing_is_not_resolved_in_the_render_path(self, seeded_app):
        """Zone 2 reads the unbounded audit/history tables, so it must be
        fetched after first paint — not inlined. The skeleton + the script tag
        are what prove the split is still in place."""
        c = seeded_app["client"]
        body = c.get("/_legacy/admin", headers=_auth(seeded_app["admin_token"])).text
        assert "data-adash-fixing" in body
        assert "js/admin/admin_dashboard.js" in body

    def test_non_admin_gets_403(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403


class TestOverviewWearsTheAdminPagePattern:
    """Overview was the last admin surface still carrying a bordered hero card
    above its content, and the only one whose setup chain was a bespoke panel.

    It is not in `test_web_admin_page_pattern.py`'s `SECTION_PAGES` — that guard
    also asserts the h1 names the SECTION, and Overview is the hub rather than a
    lens of one — so the two head rules it does share are pinned here.
    """

    def test_a_healthy_step_does_not_render_a_green_all_is_well_line(self, seeded_app) -> None:
        """`ok` health lines are resolved (the service still owns them) and
        deliberately NOT drawn: green reassurance under five finished steps
        teaches the eye to skip the slot where the amber one appears. The warn
        line still renders — that is the half worth the row."""
        from app.services.admin_dashboard import resolve_journey

        body = seeded_app["client"].get("/_legacy/admin", headers=_auth(seeded_app["admin_token"])).text
        for s in resolve_journey()["setup"]["steps"]:
            health = s.get("health")
            if not health:
                continue
            if health["level"] == "ok":
                assert health["text"] not in body, f"{s['key']} draws its ok-health line"

    def test_a_signal_row_carries_no_card_of_its_own(self, seeded_app) -> None:
        """The LIST is the panel; a row inside it is whitespace and a hairline.
        Nine bordered cards with severity stripes read as nine alarms of equal
        rank, and the stripe was the only thing ranking them — severity is the
        count's ink now."""
        assert ".adash-row.is-error .adash-row__count" in _HUB_SRC
        # The declaration, not the word: the sheet's comments still explain why
        # the stripe and the bordered "why" quote were dropped.
        assert "border-left:" not in _HUB_SRC, "the per-row severity stripe is retired"


class TestGridDeletionLeftNothingStranded:
    """The card grid was the ONLY link to several surfaces. Deleting it
    without moving them would have made them reachable by typed URL only —
    the exact regression these assertions exist to catch."""

    def _body(self, seeded_app) -> str:
        return seeded_app["client"].get("/_legacy/admin", headers=_auth(seeded_app["admin_token"])).text

    def test_sync_is_reached_from_the_surface_that_owns_it(self, seeded_app):
        """/admin/sync is deliberately OFF the nav — a sync run is per-source,
        so a nav row would imply a cross-source page that does not exist. It is
        reached from a source card's SYNC cell instead, which `ADMIN_NAV_OFFNAV`
        records. It was in the list above while the /admin card grid linked
        everything; the grid is gone and the entry is the door now."""
        from app.web.admin_nav import ADMIN_NAV_OFFNAV

        entry = next((e for e in ADMIN_NAV_OFFNAV if e["href"] == "/admin/sync"), None)
        assert entry is not None, "/admin/sync left ADMIN_NAV_OFFNAV without gaining a nav row"
        assert entry.get("reached_from"), "an off-nav page must record the door it IS reached from"

    def test_api_docs_moved_into_the_sidebar_footer(self, seeded_app):
        """Not /admin routes at all, so they ride a footer DISCLOSURE rather than
        an eighth section (see ADMIN_NAV_DOCS).

        All three are in the markup and all three are reachable — the group is
        rendered collapsed, not conditional, so `hidden` on the body is a default
        state a click undoes, never a link that isn't there. These URLs lost their
        home once when /admin's card grid was retired; this is the guard that
        noticed."""
        body = self._body(seeded_app)
        for href in ("/documentation/api", "/docs", "/redoc"):
            assert f'href="{href}"' in body, f"{href} lost its home in the sidebar"
        assert 'id="railDocsTrigger"' in body
        assert 'id="railDocsPanel" role="menu" aria-label="API docs" hidden' in body
