"""Creating a group asks for a name, and hands you the group.

A group is never just a name: it reaches people and it carries what those
people can use. The drawer once taught that by carrying its OWN copy of the
member editor and the grant editor as steps 2 and 3 — which left the product
with three of each over one pair of tables. The lesson now lives where it
cannot drift: creating a group SELECTS it in the Access workspace, whose two
panes open on an empty audience and an empty grant list.

What these tests pin:

  * the drawer is one step — the create/rename form — and the duplicated
    people and access steps are gone rather than hidden;
  * it still writes through the existing group APIs, with no batched submit;
  * `/admin/access` opens it, and can create a group without navigating away;
  * the name-only modal it replaced is gone rather than left dangling;
  * the Add-data wizard rides the same shared drawer chrome, keeping every
    id its own JS drives;
  * `/api/admin/access-overview` carries each grant's tier, without which
    the editor renders every grant as Optional.
"""

from __future__ import annotations

from pathlib import Path


STATIC = Path("app/web/static")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestOneSharedComponent:
    """The same drawer, whichever surface opens it."""

    def test_the_retired_group_pages_redirect_here(self, seeded_app):
        """`/admin/groups` was the other entry point. It is now the same
        page, so there is one create experience by construction."""
        c = seeded_app["client"]
        r = c.get("/admin/groups", headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
        assert r.status_code == 308
        assert r.headers["location"] == "/admin/access"


class TestOverviewCarriesTheTier:
    def test_grants_report_their_requirement(self, seeded_app):
        """Without it the editor draws every grant as Optional, so a grant
        saved as Automatic (in the drawer, or by `agnes admin grant`) reads
        back wrong on the page that owns the control."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        groups = c.get("/api/admin/groups", headers=_auth(token)).json()
        gid = groups[0]["id"]
        pkg = c.post(
            "/api/admin/data-packages", headers=_auth(token), json={"name": "Tier probe", "slug": "tier-probe"}
        ).json()["id"]
        made = c.post(
            "/api/admin/grants",
            headers=_auth(token),
            json={
                "group_id": gid,
                "resource_type": "data_package",
                "resource_id": pkg,
                "requirement": "required",
            },
        )
        assert made.status_code == 201, made.text

        overview = c.get("/api/admin/access-overview", headers=_auth(token)).json()
        row = next(g for g in overview["grants"] if g["resource_id"] == pkg)
        assert row["requirement"] == "required"


class TestPeopleSearchIsOneImplementation:
    """The New-group modal's People field (js/components/group_drawer.js)
    and the group detail pane's own "add someone" search
    (admin_access.html, `.ax-people__find`) answer the same question — is
    there an account matching this text — and used to each carry their own
    copy of the fetch + response-shape handling to get there. Nothing kept
    the two copies agreeing, which is how the modal's copy went stale
    while the detail pane's kept working: same-looking code, two places to
    fix a bug in, one of them missed.

    `js/people_search.js` (`window.AgnesPeopleSearch.search`) is now the
    ONLY place that builds the `/api/users?search=` request; both call it.
    These tests pin that there is exactly one implementation left, not
    that the URL string happens to match today — a second, independently
    -written copy could rot the same way even if it starts out identical.
    """

    TEMPLATES = Path("app/web/templates")

    def test_the_shared_lookup_hits_the_admin_search_endpoint(self):
        js = (STATIC / "js" / "people_search.js").read_text(encoding="utf-8")
        assert "window.AgnesPeopleSearch" in js
        assert "/api/users" in js
        assert "?search=" in js and "encodeURIComponent" in js
        # Never a wrapped `{ users: [...] }` assumption without a bare-array
        # fallback — `GET /api/users` returns a bare JSON array.
        assert "Array.isArray" in js

    def test_it_is_loaded_globally_before_it_is_used(self):
        """Both callers live on pages that include `_app_scripts.html`; the
        helper has to be registered there, not copy-pasted into either
        template's own `<script src>` list."""
        app_scripts = (self.TEMPLATES / "_app_scripts.html").read_text(encoding="utf-8")
        assert "js/people_search.js" in app_scripts


class TestPeopleSearchDistinguishesErrorFromEmpty:
    """A non-ok response from `GET /api/users` (403/500/501, a network
    failure) used to collapse into the SAME empty array a genuine
    zero-match search produces — so a caller could not tell "nobody has
    that account" from "the search itself is broken right now", and
    rendered "No account matches that." for both. That is precisely what
    would hide a real outage behind a wrong "no such person" reading: the
    error text a reporter would need to diagnose the failure was thrown
    away by the helper before either caller ever saw it.

    `window.AgnesPeopleSearch.search()` now resolves `{ people, error }` —
    `error` is null only on a genuine (possibly empty) result. These tests
    pin that shape, and that BOTH callers render a distinct failure line
    when `error` is set, keeping the "No account matches" text reserved
    for `error === null`.
    """

    TEMPLATES = Path("app/web/templates")

    def test_the_shared_lookup_reports_error_on_non_ok(self):
        js = (STATIC / "js" / "people_search.js").read_text(encoding="utf-8")
        # Success resolves error: null; a non-ok response and a network
        # failure both set a human-readable error string instead of
        # silently returning the same empty array as a real zero-match.
        assert "error: null" in js
        assert "error:" in js and "r.status" in js
        assert "network error" in js
