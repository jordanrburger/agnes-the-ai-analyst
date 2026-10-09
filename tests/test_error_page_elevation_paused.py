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


#: `/me/profile` renders a single template (`app/web/router.py`) since the
#: frozen pre-redesign `profile_legacy.html` was retired (Wave 0 legacy
#: retirement, 2026-08). Kept as a tuple + the guard below so a future
#: chrome variant can't silently reintroduce an unchecked template.
PROFILE_TEMPLATES = ("profile.html",)


def _template(name: str) -> str:
    return (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / name).read_text(encoding="utf-8")


class TestTheLinkTargetExists:
    @pytest.mark.parametrize("template_name", PROFILE_TEMPLATES)
    def test_every_profile_chrome_carries_the_anchor(self, template_name):
        """A link to `#admin-mode` is only useful if something has that id.

        Both panels previously carried `aria-label="Admin mode"` and no id,
        so the anchor would have scrolled nowhere — the same silent dead end
        this change set is fixing elsewhere.
        """
        error_page = TEMPLATE.read_text(encoding="utf-8")
        anchors = re.findall(r"/me/profile#([\w-]+)", error_page)
        assert anchors, "error page links to /me/profile without an anchor"

        profile = _template(template_name)
        for anchor in anchors:
            assert f'id="{anchor}"' in profile, (
                f"#{anchor} has no target in {template_name} — the 403 link is dead "
                f"on the {'rail' if template_name == 'profile.html' else 'topnav (default)'} chrome"
            )

    def test_the_guard_covers_every_template_the_route_can_render(self):
        """Pin the template set against the route, so a third chrome cannot
        be added with the anchor guard silently still checking only two."""
        router = (Path(__file__).resolve().parents[1] / "app" / "web" / "router.py").read_text(encoding="utf-8")
        rendered = set(re.findall(r'"(profile(?:_\w+)?\.html)"', router))
        assert rendered, "could not find the profile template choice in the router"
        assert rendered <= set(PROFILE_TEMPLATES), (
            f"route can render {sorted(rendered - set(PROFILE_TEMPLATES))}, which this guard does not check"
        )


class TestRenderedPage:
    def test_paused_admin_sees_the_remedy(self, seeded_app, monkeypatch):
        """End to end: pause elevation, hit an admin page, read the response."""
        # `*_` because the real signature takes an optional SUBJECT (the pause
        # applies to the person who paused, not to whoever is being asked
        # about) — a zero-arg stub broke the moment a second caller passed one.
        monkeypatch.setattr("app.auth.elevation.elevation_paused", lambda *_: True)
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["admin_token"])
        r = c.get("/admin/server-config/classic", headers={"Accept": "text/html"})

        assert r.status_code == 403
        body = r.text
        assert "/me/profile" in body, "403 page does not point at the fix"
        assert "Data Analyst Portal" not in body

    def test_an_ordinary_403_does_not_offer_it(self, seeded_app):
        """A non-admin hitting an admin page is not told to un-pause anything."""
        c = seeded_app["client"]
        c.cookies.set("access_token", seeded_app["analyst_token"])
        r = c.get("/admin/server-config/classic", headers={"Accept": "text/html"})

        if r.status_code == 403:
            assert "Re-enable admin mode" not in r.text
