"""``/me/issues`` and ``/admin/issues`` — the reporter and admin-queue pages
for issue reports, served by the SPA shell and gated on
``_issue_reporting_available()`` (issue reports are a Postgres-only table
pair, A3 PG-first ratchet), the same flag as the rail's "Report a problem"
button (tests/test_issue_dialog_template.py).
"""

from __future__ import annotations


def _auth_client(seeded_app, token: str):
    client = seeded_app["client"]
    client.cookies.set("access_token", token)
    return client


class TestMeIssuesPage:
    def test_redirects_home_when_reporting_unavailable(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/me/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 302, resp.text
        assert resp.headers["location"] == "/"

    def test_requires_sign_in(self, seeded_app):
        client = seeded_app["client"]
        client.cookies.clear()
        resp = client.get("/me/issues", follow_redirects=False)
        assert resp.status_code in (302, 303, 401)


class TestAdminIssuesPage:
    def test_redirects_home_when_reporting_unavailable(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            resp = client.get("/admin/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 302, resp.text
        assert resp.headers["location"] == "/"

    def test_refuses_non_admin(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        client = _auth_client(seeded_app, seeded_app["analyst_token"])
        try:
            resp = client.get("/admin/issues", follow_redirects=False)
        finally:
            client.cookies.clear()
        assert resp.status_code == 403, resp.text


class TestAdminNavEntry:
    def test_issue_reports_row_registered(self):
        from app.web.admin_nav import ADMIN_NAV_SECTIONS, _section_entries

        rows = [entry for section in ADMIN_NAV_SECTIONS for entry in _section_entries(section)]
        matches = [r for r in rows if r["href"] == "/admin/issues"]
        assert len(matches) == 1, "expected exactly one /admin/issues entry in ADMIN_NAV_SECTIONS"
        assert matches[0]["when"] == "can_report_issue"
