"""#2624: registering a `query_mode='remote'` Keboola row must make it
queryable SYNCHRONOUSLY — `app.api.admin._rebuild_keboola_remote_extract`,
wired into `register_table`'s Keboola branch, mirrors the existing
Databricks/Snowflake post-register rebuild calls."""

from __future__ import annotations


class TestRebuildKeboolaRemoteExtract:
    def test_delegates_to_extract_init_and_reports_nothing_on_success(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {"skipped": False, "tables_extracted": 1, "tables_failed": 0, "errors": []},
        )

        assert admin_mod._rebuild_keboola_remote_extract() is None

    def test_a_skip_is_also_silent(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {"skipped": True, "reason": "no_rows"},
        )

        assert admin_mod._rebuild_keboola_remote_extract() is None

    def test_per_row_errors_are_surfaced_as_a_message_not_a_500(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {
                "skipped": False,
                "tables_extracted": 0,
                "tables_failed": 1,
                "errors": [{"table": "kbc_live", "error": "boom"}],
            },
        )

        message = admin_mod._rebuild_keboola_remote_extract()
        assert message is not None
        assert "1 error" in message

    def test_a_hard_failure_never_raises_out_of_registration(self, monkeypatch):
        from app.api import admin as admin_mod

        def boom():
            raise RuntimeError("could not read registry")

        monkeypatch.setattr("connectors.keboola.extract_init.rebuild_from_registry", boom)

        message = admin_mod._rebuild_keboola_remote_extract()
        assert message is not None
        assert "could not be rebuilt" in message


class TestRegisterTableWiresKeboolaRemoteRebuild:
    def test_a_remote_keboola_registration_calls_the_rebuild(self, seeded_app, monkeypatch):
        """End-to-end through the route: registering a `query_mode='remote'`
        Keboola row must call the synchronous rebuild before the response is
        returned — not merely wait for the next scheduler tick."""
        from app.api import admin as admin_mod

        called = {"n": 0}

        def fake_rebuild():
            called["n"] += 1

        monkeypatch.setattr(admin_mod, "_rebuild_keboola_remote_extract", fake_rebuild)
        monkeypatch.setattr(admin_mod, "_validate_source_type_configured", lambda source_type: None)
        monkeypatch.setattr(admin_mod, "_source_type_has_real_configuration", lambda source_type: True)

        client = seeded_app["client"]
        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "kbc_live_2624",
                "source_type": "keboola",
                "bucket": "in.c-foo",
                "source_table": "live",
                "query_mode": "remote",
            },
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )

        assert resp.status_code == 201, resp.text
        assert called["n"] == 1
