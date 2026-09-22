"""#2624: registering a `query_mode='remote'` Keboola row must make it
queryable SYNCHRONOUSLY — `app.api.admin._rebuild_keboola_remote_extract`,
wired into `register_table`'s Keboola branch, mirrors the existing
Databricks/Snowflake post-register rebuild calls.

Devin review on #2624/#2711 (BUG_..._0001): rewriting the extract alone
leaves the row unqueryable — analysts read the MASTER view in
`analytics.duckdb`, which only `SyncOrchestrator.rebuild()` creates. Every
test here stubs `SyncOrchestrator` (never lets a real one run against a
tmp/nonexistent DATA_DIR) and asserts it was actually called on a non-skip
result."""

from __future__ import annotations

from unittest.mock import MagicMock


def _stub_orchestrator(monkeypatch):
    """Stub `src.orchestrator.SyncOrchestrator` — the class is imported
    LOCALLY inside `_rebuild_keboola_remote_extract`, so the patch target is
    the source module, mirroring the same pattern already used for
    `resolve_remote_attach_token` in `tests/test_keboola_remote_attach_
    named_connection.py`."""
    import src.orchestrator as orchestrator_mod

    instance = MagicMock()
    cls = MagicMock(return_value=instance)
    monkeypatch.setattr(orchestrator_mod, "SyncOrchestrator", cls)
    return cls, instance


class TestRebuildKeboolaRemoteExtract:
    def test_delegates_to_extract_init_and_rebuilds_master_views_on_success(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {"skipped": False, "tables_extracted": 1, "tables_failed": 0, "errors": []},
        )
        cls, instance = _stub_orchestrator(monkeypatch)

        assert admin_mod._rebuild_keboola_remote_extract() is None
        cls.assert_called_once()
        instance.rebuild.assert_called_once()

    def test_a_skip_never_triggers_a_master_view_rebuild(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {"skipped": True, "reason": "no_remote_rows"},
        )
        cls, _instance = _stub_orchestrator(monkeypatch)

        assert admin_mod._rebuild_keboola_remote_extract() is None
        cls.assert_not_called()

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
        _stub_orchestrator(monkeypatch)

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

    def test_a_master_view_rebuild_failure_is_also_surfaced_not_raised(self, monkeypatch):
        from app.api import admin as admin_mod

        monkeypatch.setattr(
            "connectors.keboola.extract_init.rebuild_from_registry",
            lambda: {"skipped": False, "tables_extracted": 1, "tables_failed": 0, "errors": []},
        )
        cls, instance = _stub_orchestrator(monkeypatch)
        instance.rebuild.side_effect = RuntimeError("analytics db busy")

        message = admin_mod._rebuild_keboola_remote_extract()
        assert message is not None
        assert "master view" in message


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
