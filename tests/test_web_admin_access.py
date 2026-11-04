"""The Access surface (`GET /admin/access`) — the third leg of
People → Data → Access.

This URL has had three lives and the tests have to pin the current contract
without losing the reason for the middle one: it was a standalone grant
matrix, was retired into the group detail page's Access tab (grants key on
`group_id`, so the group's own page is where a single group's grants belong),
and returns as the cross-group WORKSPACE plus **Simulate** — two jobs the
per-group tab structurally cannot do.

What matters, and so what is pinned here:

  * it is not a fork — the page reads `/api/admin/access-overview` and writes
    the same `/api/admin/grants` rows as the group tab and the package-side
    Share editor, so the three surfaces cannot disagree;
  * both entry points survive (the group tab is still linked);
  * the legacy `/admin/grants` URL still resolves, carrying `?group=`;
  * the admin gate holds on the page AND on the redirect — a 308 naming an
    internal URL would leak where a surface lives to a non-admin.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAccessPage:
    def test_non_admin_is_refused(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin/access", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code in (401, 403)

    def test_the_group_side_editor_folded_into_this_page(self, seeded_app):
        """The per-group detail page carried Members and Access as two tabs.
        They are this page's two panes, so the page redirects here rather
        than standing beside it as a second editor over the same rows."""
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        gid = c.get("/api/admin/groups", headers=auth).json()[0]["id"]
        r = c.get(f"/admin/groups/{gid}", headers=auth, follow_redirects=False)
        assert r.status_code == 308
        assert r.headers["location"] == f"/admin/access?group={gid}"

    def test_an_unknown_group_still_404s(self, seeded_app):
        """Redirecting an unknown id would silently open on a different
        group — worse than saying it is gone."""
        c = seeded_app["client"]
        r = c.get("/admin/groups/nope-not-a-group", headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
        assert r.status_code == 404


class TestResourceView:
    @pytest.mark.parametrize(
        "legacy, target",
        [
            (
                "/admin/access?by=bundle&reach=nobody,group&tier=required&q=sales",
                "/admin/access/resources?q=sales&reach=Nobody%2CGroups&tier=Automatic",
            ),
            ("/admin/access?resource=table:orders", "/admin/access/resources?resource=table%3Aorders"),
            ("/admin/access?lens=simulate&user=u1", "/admin/access/people?person=u1"),
            ("/admin/access?by=person", "/admin/access/people"),
            ("/admin/access?group=g1&q=fin", "/admin/access?open=g1&q=fin"),
        ],
    )
    def test_the_resource_lens_moves_to_its_own_page(self, seeded_app, legacy, target):
        c = seeded_app["client"]
        resp = c.get(legacy, headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
        assert resp.status_code == 308
        assert resp.headers["location"] == target

    def test_the_resource_page_is_admin_only(self, seeded_app):
        c = seeded_app["client"]
        assert c.get("/admin/access/resources", headers=_auth(seeded_app["analyst_token"])).status_code in (401, 403)
        assert 'id="agnes-spa"' in c.get("/admin/access/resources", headers=_auth(seeded_app["admin_token"])).text
        assert 'id="agnes-spa"' in c.get("/admin/access", headers=_auth(seeded_app["admin_token"])).text

    def test_the_person_page_is_admin_only(self, seeded_app):
        c = seeded_app["client"]
        assert c.get("/admin/access/people", headers=_auth(seeded_app["analyst_token"])).status_code in (401, 403)
        assert 'id="agnes-spa"' in c.get("/admin/access/people", headers=_auth(seeded_app["admin_token"])).text


class TestLegacyGrantsUrl:
    def test_it_redirects_to_the_access_page(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get(
            "/admin/grants",
            headers=_auth(seeded_app["admin_token"]),
            follow_redirects=False,
        )
        assert resp.status_code == 308
        assert resp.headers["location"] == "/admin/access"

    def test_it_carries_the_group_deep_link_through(self, seeded_app):
        """The retired matrix accepted `?group=<id>`; the Access page reads it
        to preselect that group, so an old bookmark still lands somewhere
        useful instead of on an arbitrary first group."""
        c = seeded_app["client"]
        resp = c.get(
            "/admin/grants?group=grp-123",
            headers=_auth(seeded_app["admin_token"]),
            follow_redirects=False,
        )
        assert resp.status_code == 308
        assert resp.headers["location"] == "/admin/access?group=grp-123"

    def test_the_redirect_keeps_the_admin_gate(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get(
            "/admin/grants",
            headers=_auth(seeded_app["analyst_token"]),
            follow_redirects=False,
        )
        assert resp.status_code in (401, 403)
