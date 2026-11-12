"""Every CLI surface that gates by ``can_access_table`` returns the
SAME actionable 403 detail string when an analyst hits a table not in
their stack.

Stack-gated RBAC removed per-table ``resource_grants`` as a visibility
path for analysts. The new failure mode — analyst queries a table that
isn't in any data package they've subscribed to — must surface as a
consistent, copy-able error so the user knows to ask an admin to wrap
the table in a Data Package.

This test fans out across the four CLI-facing endpoints that all hit
``can_access_table``:
  * GET  /api/data/{table_id}/download
  * POST /api/data/{table_id}/check-access
  * POST /api/v2/sample
  * POST /api/v2/schema
plus the in-process helper ``src.rbac.table_not_in_stack_message`` that
all of them route through.
"""

from __future__ import annotations

from src.rbac import table_denial


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register_table(client, admin_token: str, table_id: str) -> None:
    """Admin registers a table WITHOUT wrapping it in any data_package
    so every analyst-side gate fires."""
    r = client.post(
        "/api/admin/register-table",
        json={
            "name": table_id, "source_type": "keboola",
            "query_mode": "local",
        },
        headers=_auth(admin_token),
    )
    assert r.status_code in (200, 201, 409), r.text


def _expect_stack_message(detail: object, table_id: str) -> None:
    """Assert the 403 detail contains the standard stack-gated copy."""
    if isinstance(detail, dict):
        detail = detail.get("detail") or detail.get("message") or ""
    detail = str(detail)
    assert table_id in detail, f"missing table id in 403 detail: {detail!r}"
    assert "stack" in detail.lower() or "data package" in detail.lower(), (
        f"403 detail must mention stack / Data Package — got {detail!r}"
    )


class TestTableNotInStackMessage:

    def test_data_download_returns_stack_gated_403(self, seeded_app):
        _register_table(seeded_app["client"], seeded_app["admin_token"], "secret_data")
        r = seeded_app["client"].get(
            "/api/data/secret_data/download",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 403
        _expect_stack_message(r.json().get("detail"), "secret_data")

    def test_check_access_returns_stack_gated_403(self, seeded_app):
        _register_table(seeded_app["client"], seeded_app["admin_token"], "secret_data2")
        r = seeded_app["client"].get(
            "/api/data/secret_data2/check-access",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 403
        _expect_stack_message(r.json().get("detail"), "secret_data2")

    def test_a_granted_package_not_in_the_stack_is_named_with_the_command_to_add_it(self, seeded_app, monkeypatch):
        from src.db import get_system_db
        from tests.conftest import grant_table_via_package

        monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "0")
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
        client = seeded_app["client"]
        _register_table(client, seeded_app["admin_token"], "addable_data")
        _register_table(client, seeded_app["admin_token"], "other_data")
        conn = get_system_db()
        try:
            pkg_id = grant_table_via_package(conn, "addable_data", "analyst1", requirement="available")
            other_pkg_id = grant_table_via_package(
                conn, "other_data", "admin1", group_name="not-the-analysts", requirement="available"
            )
        finally:
            conn.close()

        def denial(table):
            r = client.post("/api/query", json={"sql": f"SELECT * FROM {table}"}, headers=_auth(seeded_app["analyst_token"]))
            assert r.status_code == 403, r.text
            detail = r.json().get("detail")
            return str(detail.get("message") if isinstance(detail, dict) else detail)

        assert pkg_id in denial("addable_data")
        assert pkg_id in denial("main.addable_data")
        assert other_pkg_id not in denial("other_data")

        analyst = {"id": "analyst1"}
        addable = table_denial("addable_data", analyst)
        assert (addable.reason, addable.addable_packages) == ("package_addable", 1)
        ungranted = table_denial("other_data", analyst)
        assert (ungranted.reason, ungranted.table_id) == ("package_not_granted", "other_data")
        assert table_denial("typed_by_a_person", analyst).reason == "unregistered"

        from app.auth.session_principal import SessionPrincipal

        scoped = SessionPrincipal(
            session_id="chat_scoped",
            participant_user_ids=["analyst1"],
            participant_emails=["analyst@example.com"],
            intersection={},
        )
        outside = table_denial("other_data", scoped)
        assert (outside.reason, outside.addable_packages) == ("outside_scope", 0)


class TestEffectiveAccessStackHint:
    @staticmethod
    def _classic(monkeypatch):
        monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "0")
        monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)

    @staticmethod
    def _grant(table_id, user_id, **kwargs):
        from src.db import get_system_db
        from tests.conftest import grant_table_via_package

        conn = get_system_db()
        try:
            return grant_table_via_package(conn, table_id, user_id, requirement="available", **kwargs)
        finally:
            conn.close()

    @staticmethod
    def _read(seeded_app, table):
        r = seeded_app["client"].get(
            "/api/me/effective-access", params={"table": table}, headers=_auth(seeded_app["analyst_token"])
        )
        assert r.status_code == 200, r.text
        return r.json()

    def test_a_granted_package_not_in_the_stack_is_named_until_it_is_subscribed(self, seeded_app, monkeypatch):
        self._classic(monkeypatch)
        client = seeded_app["client"]
        _register_table(client, seeded_app["admin_token"], "hint_data")
        pkg_id = self._grant("hint_data", "analyst1")

        before = self._read(seeded_app, "HINT_DATA")
        assert before["table_stack_hint"]["table_id"] == "hint_data"
        assert [p["id"] for p in before["table_stack_hint"]["available_in"]] == [pkg_id]
        assert "hint_data" not in {t["table_id"] for t in before["tables"]}

        r = client.post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": pkg_id},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 200, r.text

        after = self._read(seeded_app, "hint_data")
        assert after["table_stack_hint"] is None
        assert "hint_data" in {t["table_id"] for t in after["tables"]}

    def test_a_package_the_caller_is_not_granted_answers_like_a_table_that_does_not_exist(
        self, seeded_app, monkeypatch
    ):
        self._classic(monkeypatch)
        _register_table(seeded_app["client"], seeded_app["admin_token"], "foreign_data")
        self._grant("foreign_data", "admin1", group_name="not-the-analysts")

        foreign = self._read(seeded_app, "foreign_data")
        missing = self._read(seeded_app, "no_such_table")

        assert foreign["table_stack_hint"] is None
        assert foreign == missing

    def test_auto_membership_has_nothing_to_hint_because_the_table_is_already_readable(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")
        _register_table(seeded_app["client"], seeded_app["admin_token"], "auto_data")
        self._grant("auto_data", "analyst1")

        body = self._read(seeded_app, "auto_data")

        assert body["table_stack_hint"] is None
        assert "auto_data" in {t["table_id"] for t in body["tables"]}
