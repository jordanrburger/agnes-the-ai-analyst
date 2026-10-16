"""Custom design-system dropdown on /store/new's "Category" control (#1055).

`#category` stays a real `<select>` in the DOM (the JS in store_upload.html
reads `.value` at submit time — untouched) with a `ds.dropdown()` custom
button+menu alongside it. Visibility between the two is a CSS theme decision,
not a template one — see `app/web/static/css/paper-skin.css`.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestStoreUploadCategoryDropdown:
    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/store/new", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text
