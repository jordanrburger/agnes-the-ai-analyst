"""The error page finishes the job `admin_elevation_paused` was created for.

`app/auth/access.py` raises a DISTINCT `admin_elevation_paused` detail
instead of a generic 403 so the page can offer "Re-enable admin mode"
instead of a bare refusal. The server classifies the detail into the
shell's `error.reason`; `web/src/features/error-page/ErrorPage.tsx` draws
the remedy from it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ERROR_PAGE = ROOT / "web" / "src" / "features" / "error-page" / "ErrorPage.tsx"
_BOOTSTRAP_SCRIPT = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


def _error(response) -> dict:
    match = _BOOTSTRAP_SCRIPT.search(response.text)
    assert match, "the error response is not the SPA shell"
    return json.loads(match.group(1))["error"]


class TestTheLinkTargetExists:
    def test_the_anchor_is_on_the_settings_page(self):
        anchors = re.findall(r"/settings/access#([\w-]+)", ERROR_PAGE.read_text(encoding="utf-8"))
        assert anchors, "error page links to /settings/access without an anchor"
        sections = (ROOT / "web" / "src" / "features" / "me-profile").rglob("*.tsx")
        source = "".join(path.read_text(encoding="utf-8") for path in sections)
        for anchor in anchors:
            assert f"'{anchor}'" in source, f"#{anchor} has no target on the settings page"


class TestRenderedPage:
    def test_paused_admin_sees_the_remedy(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.auth.elevation.elevation_paused", lambda *_: True)
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        r = c.get("/admin/news", headers={"Accept": "text/html"})

        assert r.status_code == 403
        assert '<meta name="agnes-page-error" content="403">' in r.text
        assert _error(r)["reason"] == {"kind": "admin_elevation_paused"}

    def test_an_ordinary_403_does_not_offer_it(self, seeded_app):
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["analyst_token"])
        r = c.get("/admin/news", headers={"Accept": "text/html"})

        if r.status_code == 403:
            assert _error(r)["reason"] is None
