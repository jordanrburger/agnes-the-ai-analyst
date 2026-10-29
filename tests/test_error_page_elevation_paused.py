from __future__ import annotations

import json
import re

_BOOTSTRAP_SCRIPT = re.compile(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', re.DOTALL)


def _error(response) -> dict:
    match = _BOOTSTRAP_SCRIPT.search(response.text)
    assert match, "the error response is not the SPA shell"
    return json.loads(match.group(1))["error"]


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
