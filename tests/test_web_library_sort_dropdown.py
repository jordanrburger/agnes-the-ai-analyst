"""Custom design-system dropdown on the Library's "Sort library" control (#1055).

`#lib-sort` stays a real `<select>` in the DOM (existing `sortSelect`/toolbar
engine wiring in library.html is untouched) with a `ds.dropdown()` custom
button+menu alongside it, inside the same `#lib-sortwrap` container so grid/
table-view visibility toggling (driven by `filter_toolbar.js`) still governs
both together. Visibility between select and custom dropdown is a CSS theme
decision, not a template one — see `app/web/static/css/paper-skin.css`.
"""

from __future__ import annotations
import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """The dropdown conversion landed on the rail redesign's library.html;
    topnav renders the frozen library_legacy.html (spec 2026-08-07 wave 2),
    which the "no new features on the legacy path" policy keeps untouched —
    guarded by tests/test_ui_layout_theme.py::TestDefaultContentParity."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestLibrarySortDropdown:
    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/library", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text
