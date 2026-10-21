"""Custom design-system dropdown on the Telemetry page's "Time range" and
"Group by" controls (#1055).

`#u-window` / `#u-groupby` stay real `<select>` elements in the DOM (existing
`winSel`/`groupSel` JS wiring in admin_usage.html is untouched) with a
`ds.dropdown()` custom button+menu alongside each. Visibility between the two
is a CSS theme decision, not a template one — see
`app/web/static/css/paper-skin.css`.

The four facet selects (`#u-user`, `#u-tool`, `#u-source`, `#u-event-type`)
are populated client-side from `/api/admin/telemetry/facets` and also get a
paired `ds.dropdown()` (initially just the `{'', 'Any'}` option), kept in
sync with the fetched facet options via `ds_dropdown.js`'s exported re-init
hook (#1473).
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestAdminUsageDropdown:
    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/admin/telemetry", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text

    def test_non_admin_gets_403(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/admin/telemetry", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403
