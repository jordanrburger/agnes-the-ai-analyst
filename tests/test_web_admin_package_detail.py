"""The package detail page (`GET /admin/data-packages/{id}`).

The canonical path serves the React shell, is admin-gated and 404s on an
unknown id. What the page reads (tables, sharing, delivery) is asserted
through `GET /api/admin/data-packages/{id}/overview` in
`tests/test_api_package_overview.py`.
"""

from __future__ import annotations

import uuid


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _mk_pkg(name: str = "Revenue Core") -> str:
    from src.repositories import data_packages_repo

    return data_packages_repo().create(
        slug=f"pkg-{uuid.uuid4().hex[:8]}",
        name=name,
        description="The canonical revenue tables.",
        icon=None,
        color=None,
        created_by="test",
    )


class TestPageExists:
    def test_renders_for_an_admin(self, seeded_app):
        c = seeded_app["client"]
        pkg_id = _mk_pkg()
        r = c.get(f"/admin/data-packages/{pkg_id}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'id="agnes-spa"' in r.text
        assert 'id="agnes-bootstrap"' in r.text

    def test_unknown_package_is_a_404(self, seeded_app):
        c = seeded_app["client"]
        r = c.get(
            "/admin/data-packages/pkg_does_not_exist",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 404

    def test_requires_admin(self, seeded_app):
        c = seeded_app["client"]
        pkg_id = _mk_pkg()
        r = c.get(f"/admin/data-packages/{pkg_id}", follow_redirects=False)
        assert r.status_code in (302, 303, 307, 401, 403)

    def test_a_non_admin_is_refused(self, seeded_app):
        pkg_id = _mk_pkg()
        r = seeded_app["client"].get(f"/admin/data-packages/{pkg_id}", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 403


class TestPlainLanguageModes:
    def test_leads_with_meaning_and_keeps_the_system_word(self, seeded_app):
        """`query_mode` is vocabulary the admin meets again in `agnes
        catalog` and in the API, so it must survive — but "local" alone
        never said what it does. Both, in that order."""
        from app.services.package_overview import _mode_words

        assert _mode_words("local") == {"label": "Synced copy", "word": "local"}
        assert _mode_words("remote") == {"label": "Live query", "word": "remote"}
        assert _mode_words("materialized") == {"label": "Saved query", "word": "materialized"}
        # A blank mode reads as local — the schema default, and what every
        # other consumer already assumes.
        assert _mode_words("")["word"] == "local"
        assert _mode_words(None)["word"] == "local"

    def test_an_unknown_mode_reads_as_itself(self, seeded_app):
        """A mode nobody has worded yet must never be guessed into the wrong
        one — it passes through verbatim until someone names it."""
        from app.services.package_overview import _mode_words

        assert _mode_words("brand_new") == {"label": "brand_new", "word": "brand_new"}
