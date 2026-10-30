"""Route tests for the generic authoring-agent studio pages."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def studio_on(monkeypatch):
    """Studio is OFF by default since the admin cleanup retired the surface.

    Every test in this module is about what the surface DOES when exposed, so
    they turn it on rather than assert against the shipped default. The two
    tests that check the disabled behavior override this — one by patching
    `app.web.router.get_studio_enabled`, which wins over the env var because it
    replaces the reader itself, the other by setting the env var it owns.
    """
    monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")


DOMAINS = ["data-package", "mcp", "marketplace", "corporate-memory"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("domain", DOMAINS)
def test_studio_renders_for_non_admin_in_submit_mode(seeded_app, domain):
    c = seeded_app["client"]
    resp = c.get(f"/_legacy/admin/studio/{domain}", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    body = resp.text
    assert "isAdmin: false" in body
    assert "Submit for approval" in body  # non-admin sees the suggestion action


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("/admin/studio/data-package", id="studio"),
        pytest.param("/skills", id="skills_index"),
        pytest.param("/admin/studio", id="studio_index"),
    ],
)
def test_requires_login(seeded_app, path):
    c = seeded_app["client"]
    resp = c.get(path, follow_redirects=False)
    assert resp.status_code in (302, 307, 401, 403)
    if resp.status_code in (302, 307):
        assert "/login" in resp.headers.get("location", "")


def test_studio_serves_the_spa_shell(seeded_app):
    resp = seeded_app["client"].get("/admin/studio/mcp", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text


def test_studio_unknown_domain_404s(seeded_app):
    c = seeded_app["client"]
    resp = c.get("/admin/studio/nope", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 404


def test_suggestions_review_page_requires_admin(seeded_app):
    c = seeded_app["client"]
    resp = c.get(
        "/admin/studio/suggestions",
        headers=_auth(seeded_app["analyst_token"]),
        follow_redirects=False,
    )
    assert resp.status_code in (302, 307, 401, 403)


def test_skill_domain_registered_as_direct_submit():
    from app.web.studio import STUDIO_DOMAINS, get_domain

    spec = get_domain("skill")
    assert spec is not None
    assert spec.submit_directly is True
    assert spec.endpoint == "/api/store/entities/from-markdown"
    assert spec.profile == "skill-author"
    assert [f.key for f in spec.fields] == ["name", "description", "category", "skill_md"]
    # every other domain except "agent" (the store's other direct-submit
    # type) still routes through the suggestions queue
    assert all(not d.submit_directly for s, d in STUDIO_DOMAINS.items() if s not in ("skill", "agent"))


def test_agent_domain_registered_as_direct_submit():
    from app.web.studio import get_domain

    spec = get_domain("agent")
    assert spec is not None
    assert spec.submit_directly is True
    assert spec.endpoint == "/api/store/entities/from-markdown"
    assert spec.profile == "agent-author"
    assert [f.key for f in spec.fields] == ["name", "description", "category", "skill_md"]


def test_agent_studio_renders_publish_for_non_admin(seeded_app):
    c = seeded_app["client"]
    resp = c.get("/_legacy/admin/studio/agent", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    body = resp.text
    assert "isAdmin: false" in body
    assert "submitDirect: true" in body
    assert ">Publish<" in body
    assert "Submit for approval" not in body


def test_skill_studio_renders_publish_for_non_admin(seeded_app):
    c = seeded_app["client"]
    resp = c.get("/_legacy/admin/studio/skill", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    body = resp.text
    assert "isAdmin: false" in body
    assert "submitDirect: true" in body
    assert ">Publish<" in body  # direct-submit domains publish, not suggest
    assert "Submit for approval" not in body
    assert "store" in body.lower()  # footer explains the store review pipeline


def test_global_toast_is_announced_and_dismissable(seeded_app):
    """The shared toast primitive (window.appToast) is the builder's receipt
    channel, so it has to be one: announced to a screen reader, dismissable by
    keyboard, capped, and tolerant of the bare-string call shape eight existing
    call sites already use (which rendered an EMPTY toast before this)."""
    app_js = (Path("app/web/static/app.js")).read_text(encoding="utf-8")

    assert 'c.setAttribute("aria-live", "polite")' in app_js
    assert 'c.setAttribute("role", "status")' in app_js
    assert 'if (typeof opts === "string") opts = { msg: opts };' in app_js
    assert "TOAST_MAX" in app_js  # a repeated action can't paper over the page
    assert 'close.className = "toast-x"' in app_js
    assert 'close.setAttribute("aria-label", "Dismiss")' in app_js
    # Hovering is how a long receipt gets read — it must not expire mid-sentence.
    assert 'el.addEventListener("mouseenter"' in app_js

    css = (Path("app/web/static/style-custom.css")).read_text(encoding="utf-8")
    assert ".toast-x {" in css
    assert ".toast-msg {" in css
    assert "@media (prefers-reduced-motion: reduce)" in css.split(".toast-container {")[1]


def test_existing_domains_keep_suggestion_flow(seeded_app):
    c = seeded_app["client"]
    resp = c.get("/_legacy/admin/studio/data-package", headers=_auth(seeded_app["analyst_token"]))
    assert "submitDirect: false" in resp.text
    assert "Submit for approval" in resp.text


def test_studio_is_reachable_from_the_admin_nav(seeded_app):
    from app.web.admin_nav import ADMIN_NAV_SECTIONS, _section_entries

    entries = [e for s in ADMIN_NAV_SECTIONS for e in _section_entries(s) if e["href"] == "/admin/studio"]
    assert entries, "/admin/studio is not in the admin nav inventory"
    assert entries[0].get("when") == "can_studio", (
        "the Studio row must stay gated on can_studio, or an opted-out instance shows a row that redirects home"
    )

    resp = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert '"href": "/admin/studio"' in resp.text

    # The page itself still renders for a signed-in caller.
    assert seeded_app["client"].get("/admin/studio", headers=_auth(seeded_app["analyst_token"])).status_code == 200


# --- Instance-level enable/disable toggle (studio.enabled / AGNES_STUDIO_ENABLED) ---


def test_studio_routes_redirect_when_disabled(seeded_app, monkeypatch):
    from app.web import spa

    # get_studio_enabled is imported into the router namespace and consulted by
    # every studio handler + both chrome builders — patch it there.
    monkeypatch.setattr("app.web.router.get_studio_enabled", lambda: False)
    monkeypatch.setitem(spa.GUARDS, "studio", lambda: False)
    c = seeded_app["client"]
    for path in ("/admin/studio", "/admin/studio/data-package", "/admin/studio/suggestions"):
        resp = c.get(path, headers=_auth(seeded_app["admin_token"]), follow_redirects=False)
        assert resp.status_code in (302, 307), path
        assert resp.headers.get("location", "") == "/", path


def test_studio_search_entry_hidden_when_disabled(seeded_app, monkeypatch):
    c = seeded_app["client"]
    page = "/library"
    resp = c.get(page, headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert '"href": "/admin/studio"' in resp.text, "search entry missing while studio is enabled"

    monkeypatch.setattr("app.web.router.get_studio_enabled", lambda: False)
    resp = c.get(page, headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert '"href": "/admin/studio"' not in resp.text


class TestStudioSelectFieldDropdown:
    """Custom design-system dropdown on the "mcp" domain's Transport select
    (#1055). `#studio-f-transport` stays a real `<select>` in the DOM
    (studio.js's collectPayload() reads its `.value` unchanged) with a
    `ds.dropdown()` custom button+menu alongside it. Visibility between the
    two is a CSS theme decision (paper-skin.css), not a template one.
    """

    def test_dropdown_js_module_is_loaded(self, seeded_app):
        resp = seeded_app["client"].get(
            "/_legacy/admin/studio/mcp",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert "js/components/ds_dropdown.js" in resp.text

    def test_domains_without_a_select_field_render_unaffected(self, seeded_app):
        """data-package / marketplace / corporate-memory have no select-type
        field — no dropdown markup should appear on those pages."""
        for domain in ("data-package", "marketplace", "corporate-memory"):
            resp = seeded_app["client"].get(
                f"/_legacy/admin/studio/{domain}",
                headers=_auth(seeded_app["admin_token"]),
            )
            assert resp.status_code == 200
            assert "ds-dropdown-native" not in resp.text
            assert "ds-dropdown-target" not in resp.text
