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

import re
import pytest

from tests.helpers.access_page import access_js, with_module


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAccessPage:
    def test_non_admin_is_refused(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin/access", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code in (401, 403)

    def test_it_reads_and_writes_the_canonical_grant_apis(self, seeded_app):
        """One storage, three entry points. A page that grew its own endpoint
        (or its own table) is how the group tab and this view would start
        disagreeing about who can use what."""
        c = seeded_app["client"]
        body = with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)
        assert "/api/admin/access-overview" in body
        assert "/api/admin/grants" in body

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

    def test_tiers_are_worded_as_what_they_do(self, seeded_app):
        """The label an admin reads and the word the API stores, together.

        This test used to require the OPPOSITE labels — it asserted that
        "Optional" and "Automatic" were present, while
        `tests/test_access_vocabulary.py` asserted they were absent. Both
        passed for a while only because one matched the rendered element and
        the other matched a chip's prose, so each was seeing a different half
        of the page. That is exactly the split those labels caused for
        readers too: one Required package described two ways on one screen.

        The Library's words win, per
        `docs/superpowers/specs/2026-08-28-access-page-definition.md`. That
        rule chose Required / Available in the first pass and **Automatic /
        Optional** in the reversal on 2026-08-30 (spec section 2, TCRD-208):
        the rule did not change, the Library's words moved under it. *In
        stack* / *Add to stack* became **Keep a local copy**, so "Required by
        your admin" is no longer the sentence this control mirrors — and what
        was left was *Available*'s own flaw, unweighed the first time: BOTH
        tiers are available. Both granted, both reachable, both queryable the
        moment the grant exists, which is what the tooltip on this very page
        says. The wire words are unchanged; renaming those would be a data
        migration.

        `>Required<` is deliberately not asserted absent: a memory item's
        `is_required` means *required reading*, a different axis that shares
        only the word.
        """
        c = seeded_app["client"]
        body = with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)
        assert ">Automatic<" in body and ">Optional<" in body
        assert '"available"' in body and '"required"' in body
        assert ">Available<" not in body

    def test_simulate_uses_the_effective_access_endpoint(self, seeded_app):
        """The reason chain is derived from the explicit grant graph the API
        already exposes, not recomputed in the page — recomputing it is how a
        debugging view starts disagreeing with enforcement."""
        c = seeded_app["client"]
        body = with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)
        assert "effective-access" in body
        assert "memberships" in body

    def test_admin_god_mode_is_stated_not_hidden(self, seeded_app):
        """Admins reach everything regardless of grants (`is_user_admin`
        short-circuits every check). A page about access that does not say so
        invites an admin to conclude their grants are what let them in."""
        c = seeded_app["client"]
        body = with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)
        assert "Admins can always reach everything" in body


class TestResourceView:
    @pytest.mark.parametrize(
        "legacy, target",
        [
            (
                "/admin/access?by=bundle&reach=nobody,group&tier=required&q=sales",
                "/admin/access/resources?q=sales&reach=Nobody%2CGroups&tier=Automatic",
            ),
            ("/admin/access?resource=table:orders", "/admin/access/resources?resource=table%3Aorders"),
            ("/admin/access?lens=simulate&user=u1", "/_legacy/admin/access?lens=simulate&user=u1"),
            ("/admin/access?group=g1&q=fin", "/admin/access?open=g1&q=fin"),
        ],
    )
    def test_the_resource_lens_moves_to_its_own_page(self, seeded_app, legacy, target):
        c = seeded_app["client"]
        resp = c.get(legacy, headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
        assert resp.status_code in (302, 308)
        assert resp.headers["location"] == target

    def test_the_resource_page_is_admin_only(self, seeded_app):
        c = seeded_app["client"]
        assert c.get("/admin/access/resources", headers=_auth(seeded_app["analyst_token"])).status_code in (401, 403)
        assert 'id="agnes-spa"' in c.get("/admin/access/resources", headers=_auth(seeded_app["admin_token"])).text
        assert 'id="agnes-spa"' in c.get("/admin/access", headers=_auth(seeded_app["admin_token"])).text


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


class TestAccessIsInTheNav:
    def test_the_simulate_lens_opens_server_side(self, seeded_app):
        """A deep link paints the right pane on the first byte. Rendering the
        editor and letting JS swap panes would flash the wrong lens on every
        visit to a bookmarked Simulate URL."""
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])

        # Asserted on the CLASS of each pane, not on the whole opening tag.
        # This used to match the exact literal `<div class="ax-pane is-on"
        # data-axpane="edit">`, so adding the `role="tabpanel"` / `id` /
        # `aria-labelledby` the tablist needs broke a test about server-side
        # lens selection — which is not what those attributes changed.
        def pane_classes(html: str, pane: str) -> str:
            m = re.search(rf'<div class="([^"]*)"[^>]*data-axpane="{pane}"', html)
            assert m, f"no {pane} pane in the response"
            return m.group(1)

        bare = c.get("/_legacy/admin/access", headers=auth).text
        assert "is-on" in pane_classes(bare, "edit")
        assert "is-on" not in pane_classes(bare, "sim")

        sim = c.get("/_legacy/admin/access?lens=simulate", headers=auth).text
        assert "is-on" not in pane_classes(sim, "edit")
        assert "is-on" in pane_classes(sim, "sim")


class TestMembersInContext:
    """A group is two things — who is in it, and what it can use. Editing the
    second while the first is a page away is where an admin loses the thread
    ("Finance can use Revenue… is Maria even in Finance?"), so the membership
    slice sits above the grants with the one write action that question leads
    to.

    It is a SLICE, not a second People section: the full roster,
    deactivation and credentials stay on People, and this pane links there.
    """

    def _body(self, seeded_app) -> str:
        c = seeded_app["client"]
        return with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)

    def test_it_uses_the_canonical_membership_endpoints(self, seeded_app):
        """Same rows the group detail page's Members tab writes — a second
        membership store is how the two surfaces would start disagreeing about
        who is in a group."""
        body = self._body(seeded_app)
        assert "/members" in body
        assert '"POST"' in body and '"DELETE"' in body

    def test_everyone_is_explained_not_enumerated(self, seeded_app):
        """`Everyone` has automatic membership — every account is in it by
        construction, so there is no audience to shape and nothing to add.
        The pane says what the group MEANS instead of listing the user table
        back at the reader."""
        body = self._body(seeded_app)
        assert "Every account" in body
        assert "every account on this instance" in body.lower()
        assert "nothing to add or remove" in body

    def test_google_managed_membership_is_read_only(self, seeded_app):
        """Workspace owns membership for synced groups and the API refuses
        writes on them, so the pane must not offer an add field that cannot
        work — it names where to do it instead."""
        body = self._body(seeded_app)
        assert "managed by Google Workspace" in body
        assert "admin.google.com" in body

    def test_the_pane_routes_to_the_owning_surfaces(self, seeded_app):
        body = self._body(seeded_app)
        assert "All people" in body


class TestTheGroupItself:
    """What the retired list and detail pages owned, and this pane had to
    absorb before either could go: the group's identity, its lifecycle, its
    full roster, and a way to find one item among everything grantable."""

    def _body(self, seeded_app) -> str:
        c = seeded_app["client"]
        return with_module(c.get("/_legacy/admin/access", headers=_auth(seeded_app["admin_token"])).text)

    def test_the_row_menu_is_a_sibling_of_the_row_button(self, seeded_app):
        """A <button> inside a <button> is invalid, and browsers resolve it by
        breaking one of the two. The kebab is positioned over the row's right
        edge as a sibling instead, with the wrapper as its menu's anchor."""
        body = self._body(seeded_app)
        assert "ax-grow" in body
        assert "ax-gkebab" in body

    def test_only_editable_groups_get_a_row_menu(self, seeded_app):
        """`Admin` and `Everyone` are renamed and deleted where they are
        owned — in the seed, or in Workspace — so offering the menu on them
        would be offering two actions the API refuses."""
        body = self._body(seeded_app)
        assert "isEditable(g) ?" in body

    def test_the_group_rows_carry_the_retired_columns(self, seeded_app):
        """Origin, member count and grant count were the list table's
        scannable columns. They ride the selector rows now."""
        body = self._body(seeded_app)
        assert "ax-orig--" in body
        assert "grant_count" in body and "member_count" in body


class TestTheRowIsOneLineAndTheGroupOpensOnItsGrants:
    """The By-group list carried four things per row — name and reach, then a
    description, a `created` stamp to the minute, and three per-family counts
    down the right. Opening a row then landed on two more closed sections, so
    the first fact was three clicks in.

    What survives is what an admin reads before deciding to open a group:
    the name, where it comes from, and "N people · N granted".
    """

    @pytest.fixture(scope="class")
    def js(self):
        return access_js()

    def test_the_per_family_counts_are_gone_from_every_row(self, js):
        assert "familyCounts" not in js or "`familyCounts()` stood here" in js
        assert 'class="ax-gs__counts"' not in js, (
            "three numbers on every row, most of them zero, none of them the one that decides whether to open a group"
        )
