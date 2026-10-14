"""Custom design-system dropdown on the Activity Center filter bar (#1055).

Three of the six `<select>` controls on `/admin/activity` carry a fixed,
server-rendered option list (`#obs-window`, `#f-result`, `#f-resource`) and
get a paired `ds.dropdown()` custom button+menu, following the same pattern
as My Stack's `#stk-sort` — the real `<select>` stays in the DOM (existing
JS wiring untouched) with the custom UI alongside it; visibility between the
two is a CSS theme decision, not a template one (see `paper-skin.css`).

The other three (`#f-user`, `#f-action`, `#f-source`) populate their
`<option>`s entirely at runtime from `/api/admin/observability/facets` and
also get a paired `ds.dropdown()` (initially just the `{'', 'Any'}` option),
kept in sync with the fetched facet options by `syncObsFacetDropdown()` using
`ds_dropdown.js`'s exported re-init hook (#1473).
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestActivityCenterDropdowns:
    def test_custom_dropdown_markup_present_for_resource_filter(self, seeded_app):
        """The ds.dropdown scaffolding stays; the hand-written option list does not.

        #f-resource used to ship ten hardcoded prefixes in two copies (the
        native <select> and the paired dropdown, kept in step by hand) and
        carried neither `grant:` nor `group:` — the prefixes every RBAC write
        is logged under — on a page whose own copy advertises that it records
        them. It is built at runtime from the facets endpoint's
        `resource_prefixes` bucket now, exactly like #f-user / #f-action /
        #f-source, so the server-rendered markup carries only "Any"
        (TCRD-268; the runtime fill is covered by
        tests/test_access_refusal_exits.py).
        """
        resp = seeded_app["client"].get("/_legacy/admin/activity", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        text = resp.text
        assert 'data-ds-dropdown-target="f-resource"' in text
        assert 'id="f-resource-dd-btn"' in text
        assert 'id="f-resource-dd-menu"' in text
        assert '<select id="f-resource" class="obs-select ds-dropdown-native"' in text
        for stale in ("table:", "knowledge_item:", "marketplace:", "store_submission:", "user:", "token:", "job:"):
            assert f'data-value="{stale}"' not in text, (
                f"the Resource dropdown ships a hand-written {stale!r} option again — "
                "it must come from the facets payload so it cannot go stale"
            )

    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/admin/activity", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text

    def test_non_admin_still_gets_denied(self, seeded_app):
        resp = seeded_app["client"].get("/admin/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code in (302, 303, 307, 308, 403)
