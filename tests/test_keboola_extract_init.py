"""#2624: `connectors.keboola.extract_init.rebuild_from_registry` — the
synchronous counterpart of `app.api.sync._run_sync`'s scheduled Keboola
dispatch, called from `app.api.admin.register_table` right after a
`query_mode='remote'` Keboola row is registered so it becomes queryable
before the request returns, rather than waiting for the next scheduler tick.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def registry_env(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("KEBOOLA_STACK_URL", "https://global.example.com")
    monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "global-token")

    from app import instance_config as ic_mod

    monkeypatch.setattr(ic_mod, "get_data_source_type", lambda: "keboola")
    monkeypatch.setattr(ic_mod, "get_value", lambda *a, **kw: kw.get("default", ""))
    yield data_dir


def _register(row: dict) -> None:
    import src.db as _db_mod
    from src.repositories.table_registry import TableRegistryRepository

    conn = _db_mod.get_system_db()
    try:
        TableRegistryRepository(conn).register(**row)
    finally:
        _db_mod.close_system_db()


def _row(id_, *, query_mode="local", connection_id=None):
    return dict(
        id=id_,
        name=id_,
        source_type="keboola",
        query_mode=query_mode,
        bucket="in.c-foo",
        source_table=id_,
        connection_id=connection_id,
    )


def _patch_run(monkeypatch):
    from connectors.keboola import extractor

    calls: list = []

    def fake_run(output_dir, table_configs, url, token, merge=False):
        calls.append({"table_configs": table_configs, "url": url, "token": token, "merge": merge})
        return {"tables_extracted": len(table_configs), "tables_failed": 0, "errors": []}

    monkeypatch.setattr(extractor, "run", fake_run)
    return calls


class TestRebuildFromRegistry:
    def test_no_local_or_remote_rows_is_a_clean_skip(self, registry_env):
        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()
        assert result == {
            "skipped": True,
            "reason": "no_rows",
            "tables_extracted": 0,
            "tables_failed": 0,
            "errors": [],
        }

    def test_materialized_only_rows_are_also_a_clean_skip(self, registry_env):
        """`run()` never touches `materialized` rows — this function has
        nothing new to say about a source with only those registered."""
        _register(_row("kbc_rollup", query_mode="materialized"))

        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()
        assert result["skipped"] is True
        assert result["reason"] == "no_rows"

    def test_single_global_connection_runs_fresh(self, registry_env, monkeypatch):
        _register(_row("kbc_orders", query_mode="local"))
        _register(_row("kbc_live", query_mode="remote"))
        calls = _patch_run(monkeypatch)

        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()

        assert result["skipped"] is False
        assert len(calls) == 1
        assert calls[0]["merge"] is False
        assert calls[0]["url"] == "https://global.example.com"
        assert calls[0]["token"] == "global-token"
        assert {tc["name"] for tc in calls[0]["table_configs"]} == {"kbc_orders", "kbc_live"}

    def test_global_group_runs_first_and_fresh_named_connection_merges(self, registry_env, monkeypatch):
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-token")

        # Deliberately registered connection-row first — dispatch order must
        # come from the None-first grouping, not registration order.
        _register(_row("conn_a_live", query_mode="remote", connection_id="conn-a"))
        _register(_row("kbc_live", query_mode="remote"))

        calls = _patch_run(monkeypatch)

        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()

        assert result["skipped"] is False
        assert len(calls) == 2
        first, second = calls
        assert first["url"] == "https://global.example.com"
        assert first["merge"] is False
        assert second["url"] == "https://a.keboola.com"
        assert second["token"] == "conn-a-token"
        assert second["merge"] is True

    def test_a_connection_with_no_resolvable_token_is_skipped_loudly(self, registry_env, monkeypatch):
        from src.repositories import source_connections_repo

        source_connections_repo().create(
            id="conn-b",
            name="Project B",
            source_type="keboola",
            config={"stack_url": "https://b.keboola.com"},
            # No token_env, nothing in the vault — unresolvable.
        )
        _register(_row("conn_b_live", query_mode="remote", connection_id="conn-b"))
        _register(_row("kbc_live", query_mode="remote"))

        calls = _patch_run(monkeypatch)

        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()

        # The healthy global group still ran.
        assert len(calls) == 1
        assert calls[0]["url"] == "https://global.example.com"
        # The broken connection's row is reported, never silently dropped.
        assert any("conn-b" in e.get("table", "") for e in result["errors"])

        from src.repositories import sync_state_repo

        state = sync_state_repo().get_table_state("conn_b_live")
        assert state is not None
        assert state["status"] == "error"
        assert state["error"] == "missing_connection_token"

    def test_a_failed_first_group_does_not_disable_pruning_for_the_next(self, registry_env, monkeypatch):
        """Devin review on #2624/#2711 (BUG_..._0002): when the FIRST
        dispatched group's credential is unresolvable, the next (healthy)
        group must still run fresh (`merge=False`) — a skipped group must
        not count as "this rebuild has already written something", or the
        next group would seed from whatever stale extract.duckdb already
        exists on disk, and a table removed from the registry would keep
        surviving despite this being a full-registry rebuild."""
        monkeypatch.delenv("KEBOOLA_STACK_URL", raising=False)
        monkeypatch.delenv("KEBOOLA_STORAGE_TOKEN", raising=False)

        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-token")

        # The global (None) group is dispatched FIRST by construction
        # (group_keboola_rows_by_connection sorts None first) and has no
        # resolvable credential here; conn-a's group is healthy and runs
        # second.
        _register(_row("kbc_live", query_mode="remote"))
        _register(_row("conn_a_live", query_mode="remote", connection_id="conn-a"))

        calls = _patch_run(monkeypatch)

        from connectors.keboola.extract_init import rebuild_from_registry

        result = rebuild_from_registry()

        assert len(calls) == 1
        assert calls[0]["url"] == "https://a.keboola.com"
        assert calls[0]["merge"] is False, (
            "the first group that actually runs must be fresh, not merged onto a stale extract"
        )
        assert any("(connection: None)" in e.get("table", "") for e in result["errors"])

    def test_defaults_to_the_standard_extracts_keboola_output_dir(self, registry_env, monkeypatch):
        _register(_row("kbc_live", query_mode="remote"))
        calls = []

        from connectors.keboola import extractor

        def fake_run(output_dir, table_configs, url, token, merge=False):
            calls.append(output_dir)
            return {"tables_extracted": 1, "tables_failed": 0, "errors": []}

        monkeypatch.setattr(extractor, "run", fake_run)

        from connectors.keboola.extract_init import rebuild_from_registry

        rebuild_from_registry()
        assert calls == [str(registry_env / "extracts" / "keboola")]
