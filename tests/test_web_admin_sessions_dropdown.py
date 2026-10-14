"""Custom design-system dropdown on the Analyst sessions page's "Time range"
control (#1055).

`#sx-window` stays a real `<select>` element in the DOM (existing `winSel`
JS wiring in admin_sessions.html is untouched) with a `ds.dropdown()` custom
button+menu alongside it. Visibility between the two is a CSS theme decision,
not a template one — see `app/web/static/css/paper-skin.css`.

The two facet selects (`#sx-user`, `#sx-model`) are populated client-side
from `/api/admin/sessions/facets` and also get a paired `ds.dropdown()`
(initially just the `{'', 'Any'}` option), kept in sync with the fetched
facet options via `ds_dropdown.js`'s exported re-init hook (#1473).
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAdminSessionsDropdown:
    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/admin/sessions", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text

    def test_non_admin_gets_403(self, seeded_app):
        resp = seeded_app["client"].get("/admin/sessions", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403
