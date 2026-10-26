"""The error page finishes the job `admin_elevation_paused` was created for.

`app/auth/access.py` raises a DISTINCT `admin_elevation_paused` detail
instead of a generic 403, and says why in its own comment: "so clients can
offer a 're-enable admin mode' action instead of a generic 403." The HTML
error page never implemented that half. An admin who paused their own
elevation and then clicked an admin link landed on a bare 403 showing the
raw machine string, with Go home / Back as the only actions — the one
control that resolves it lives on `/me/profile`, which the page does not
mention.

Also fixed here: `error.html` was the last template still titling itself
"Data Analyst Portal" while every other page uses `config.INSTANCE_NAME`,
so the browser tab changed brand on the error path.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "error.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


class TestTitleUsesInstanceName:
    def test_title_uses_the_same_source_as_every_other_page(self, markup):
        title = re.search(r"\{%\s*block title\s*%\}(.*?)\{%\s*endblock\s*%\}", markup, re.S)
        assert title, "no title block"
        assert "config.INSTANCE_NAME" in title.group(1)


class TestTheLinkTargetExists:
    def test_the_anchor_is_on_the_settings_page(self, markup):
        anchors = re.findall(r"/settings/access#([\w-]+)", markup)
        assert anchors, "error page links to /settings/access without an anchor"
        sections = (Path(__file__).resolve().parents[1] / "web" / "src" / "features" / "me-profile").rglob("*.tsx")
        source = "".join(path.read_text(encoding="utf-8") for path in sections)
        for anchor in anchors:
            assert f"'{anchor}'" in source, f"#{anchor} has no target on the settings page"


class TestRenderedPage:
    def test_paused_admin_sees_the_remedy(self, seeded_app, monkeypatch):
        """End to end: pause elevation, hit an admin page, read the response."""
        # `*_` because the real signature takes an optional SUBJECT (the pause
        # applies to the person who paused, not to whoever is being asked
        # about) — a zero-arg stub broke the moment a second caller passed one.
        monkeypatch.setattr("app.auth.elevation.elevation_paused", lambda *_: True)
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        r = c.get("/admin/news", headers={"Accept": "text/html"})

        assert r.status_code == 403
        body = r.text
        assert "/settings/access" in body, "403 page does not point at the fix"
        assert "Data Analyst Portal" not in body

    def test_an_ordinary_403_does_not_offer_it(self, seeded_app):
        """A non-admin hitting an admin page is not told to un-pause anything."""
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["analyst_token"])
        r = c.get("/admin/news", headers={"Accept": "text/html"})

        if r.status_code == 403:
            assert "Re-enable admin mode" not in r.text
