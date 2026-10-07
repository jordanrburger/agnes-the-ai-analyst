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


class TestIssuePagesServeTheSpaShell:
    def test_canonical_paths_serve_the_shell(self, seeded_app, monkeypatch):
        from app.web import spa

        monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
        monkeypatch.setitem(spa.GUARDS, "issue_reports", lambda: True)
        for path, token_key in (("/me/issues", "analyst_token"), ("/admin/issues", "admin_token")):
            client = _auth_client(seeded_app, seeded_app[token_key])
            try:
                shell = client.get(path)
                legacy = client.get(f"/_legacy{path}")
            finally:
                client.cookies.clear()
            assert shell.status_code == 200, path
            assert 'id="agnes-spa"' in shell.text and 'id="agnes-bootstrap"' in shell.text, path
            assert legacy.status_code == 404, path


class TestAdminNavEntry:
    def test_issue_reports_row_registered(self):
        from app.web.admin_nav import ADMIN_NAV_SECTIONS, _section_entries

        rows = [entry for section in ADMIN_NAV_SECTIONS for entry in _section_entries(section)]
        matches = [r for r in rows if r["href"] == "/admin/issues"]
        assert len(matches) == 1, "expected exactly one /admin/issues entry in ADMIN_NAV_SECTIONS"
        assert matches[0]["when"] == "can_report_issue"

    def test_row_renders_only_when_flag_is_true(self, seeded_app, monkeypatch):
        client = _auth_client(seeded_app, seeded_app["admin_token"])
        try:
            monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
            resp_on = client.get("/admin/users")
            assert resp_on.status_code == 200, resp_on.text
            assert 'href="/admin/issues"' in resp_on.text

            monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: False)
            resp_off = client.get("/admin/users")
            assert resp_off.status_code == 200, resp_off.text
            assert 'href="/admin/issues"' not in resp_off.text
        finally:
            client.cookies.clear()
