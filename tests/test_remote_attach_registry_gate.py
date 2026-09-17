"""Issue #2587 — ``table_registry`` decides which extract source may re-attach.

An admin unregistered every table of a remote source and cleared its
``data_source.<source>`` connection. The extract directory survived, and with
it a ``_remote_attach`` row naming the account, the warehouse and the env var
holding the private key. Every ``rebuild()`` and — on the legacy analytics
backend — every read-only connection open replayed it: a login to the
customer's warehouse plus ``information_schema`` discovery, showing up in
their query history and billing them for warehouse wake-ups, weeks after they
had "disconnected" in the UI.

The fix inverts the source of truth: the registry says which sources need a
remote attach, and the extract directory is derived state that may be stale.
This file pins that, on all three paths that used to trust the file alone
(rebuild, query, startup prewarm), plus the two cleanups that stop the orphan
existing in the first place.

The positive controls matter as much as the refusals here: a gate that denies
everything would also make every assertion below pass.
"""

from __future__ import annotations

import logging
import pathlib
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest

from src.db import _reattach_remote_extensions
from src.orchestrator import SyncOrchestrator
from src.remote_attach_cleanup import (
    disarm_remote_attach,
    extract_has_remote_attach,
    remove_orphan_remote_extract,
)
from src.remote_extension_prewarm import prewarm_remote_attach_extensions


class _FakeRegistry:
    reads = 0

    def __init__(self, rows, raises: bool = False):
        self._rows = rows
        self._raises = raises

    def list_all(self):
        type(self).reads += 1
        if self._raises:
            raise RuntimeError("registry unreachable")
        return list(self._rows)


def _registry(monkeypatch, rows, *, raises: bool = False) -> None:
    """Point the gate's registry read at *rows*.

    Patched at ``src.repositories.table_registry_repo`` rather than at the gate
    itself, so :func:`src.remote_attach_gate.registered_remote_sources` — the
    part that decides what "registered remote row" means — is under test too.
    """
    from src.remote_attach_gate import invalidate_registry_cache

    _FakeRegistry.reads = 0
    invalidate_registry_cache()
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _FakeRegistry(rows, raises))


def _remote_row(source_type: str, name: str = "orders") -> dict:
    return {"name": name, "source_type": source_type, "query_mode": "remote"}


def _write_extract(
    path: Path,
    *,
    alias: str = "sf",
    extension: str = "snowflake",
    url: str = "account=acme&database=DB&warehouse=WH&user=svc",
    token_env: str = "SNOWFLAKE_PRIVATE_KEY",
    meta_rows: list[tuple[str, str]] | None = None,
) -> Path:
    """An extract.duckdb with one ``_remote_attach`` row, as a connector writes it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(path))
    c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)")
    c.execute("INSERT INTO _remote_attach VALUES (?, ?, ?, ?)", [alias, extension, url, token_env])
    c.execute(
        """CREATE TABLE _meta (
            table_name VARCHAR, description VARCHAR, rows BIGINT,
            size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR
        )"""
    )
    for table_name, query_mode in meta_rows or []:
        c.execute(
            "INSERT INTO _meta VALUES (?, '', 0, 0, current_timestamp, ?)",
            [table_name, query_mode],
        )
        c.execute(f'CREATE TABLE "{table_name}_data" (id INTEGER)')
        c.execute(f'CREATE VIEW "{table_name}" AS SELECT * FROM "{table_name}_data"')
    c.close()
    return path


@pytest.fixture
def captured_conn():
    """A duckdb-connection-like mock recording every ``execute()`` string.

    Mirrors ``tests/test_orchestrator_remote_attach_security.py`` so the two
    files make their assertions about the rebuild path the same way.
    """
    sql_calls: list[str] = []
    conn = MagicMock()
    rows_buffer: list[tuple] = [("sf", "snowflake", "account=acme", "SNOWFLAKE_PRIVATE_KEY")]

    def execute_side_effect(sql, *args, **kwargs):
        sql_calls.append(sql)
        result = MagicMock()
        if "information_schema.tables" in sql and "_remote_attach" in sql:
            result.fetchall.return_value = [("_remote_attach",)]
        elif "FROM" in sql and "_remote_attach" in sql:
            result.fetchall.return_value = list(rows_buffer)
        elif "duckdb_databases" in sql:
            result.fetchall.return_value = []
        else:
            result.fetchall.return_value = []
        return result

    conn.execute.side_effect = execute_side_effect
    return conn, sql_calls


def _egress_sql(sql_calls: list[str]) -> list[str]:
    """The statements that would reach the external warehouse."""
    return [s for s in sql_calls if s.startswith(("ATTACH ", "INSTALL ", "LOAD ", "CREATE OR REPLACE SECRET"))]


@pytest.fixture
def sf_egress(monkeypatch):
    """Everything the Snowflake attach path needs, recorded instead of performed.

    Without this the refusals below would pass for the wrong reason: with no
    ``SNOWFLAKE_PRIVATE_KEY`` in the environment the attach path bails out at
    "token_env not resolvable" long before it reaches the gate's subject
    matter. With it, the gate is the only thing standing between the extract
    on disk and a login to the warehouse — which is the claim being made.
    """
    calls: list[str] = []
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY", "private-key-material")
    monkeypatch.setattr(
        "connectors.snowflake.attach.install_snowflake_adbc_driver",
        lambda: calls.append("install_driver"),
    )
    monkeypatch.setattr(
        "connectors.snowflake.attach.attach_snowflake",
        lambda *a, **k: calls.append("attach"),
    )
    return calls


class TestRebuildPath:
    def test_orphan_source_issues_no_attach(self, monkeypatch, captured_conn, sf_egress):
        """The whole bug in one assertion: the extract still names a warehouse
        and the credential resolves, but the registry no longer names the
        source — so nothing goes out."""
        conn, sql_calls = captured_conn
        _registry(monkeypatch, [{"name": "orders", "source_type": "keboola", "query_mode": "local"}])

        SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")

        assert _egress_sql(sql_calls) == []
        assert sf_egress == []

    def test_orphan_source_warns_once_naming_the_directory(self, monkeypatch, captured_conn, caplog):
        conn, _ = captured_conn
        _registry(monkeypatch, [])

        with caplog.at_level(logging.WARNING):
            SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")
            SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")

        orphan_warnings = [r for r in caplog.records if "extracts/snowflake" in r.message]
        assert len(orphan_warnings) == 2, "each call owns its own gate, so each warns once"

    def test_one_gate_per_rebuild_warns_once_for_a_repeated_source(self, monkeypatch, captured_conn, caplog):
        """``_do_rebuild`` threads one gate through every source so an orphan
        produces one log line per rebuild, not one per call."""
        from src.remote_attach_gate import RemoteAttachGate

        conn, _ = captured_conn
        _registry(monkeypatch, [])
        gate = RemoteAttachGate(context="rebuild remote_attach")

        with caplog.at_level(logging.WARNING):
            SyncOrchestrator()._attach_remote_extensions(conn, "snowflake", gate=gate)
            SyncOrchestrator()._attach_remote_extensions(conn, "snowflake", gate=gate)

        assert len([r for r in caplog.records if "extracts/snowflake" in r.message]) == 1

    def test_registered_source_still_attaches(self, monkeypatch, captured_conn, sf_egress):
        """Positive control — the gate must not be denying everything. Same
        extract, same credential, one registry row's difference."""
        conn, sql_calls = captured_conn
        _registry(monkeypatch, [_remote_row("snowflake")])

        SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")

        assert any(s.startswith("INSTALL snowflake") for s in sql_calls)
        assert "attach" in sf_egress

    def test_unreadable_registry_fails_closed(self, monkeypatch, captured_conn, sf_egress, caplog):
        """A gate that cannot prove the source is registered must not send the
        credential. A remote query failing is recoverable; the egress is not."""
        conn, sql_calls = captured_conn
        _registry(monkeypatch, [], raises=True)

        with caplog.at_level(logging.WARNING):
            SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")

        assert _egress_sql(sql_calls) == []
        assert sf_egress == []
        assert any("unreadable" in r.message for r in caplog.records)


class TestRebuildMasterViews:
    """The other half of what the extract left behind: 39 master views over
    tables that were no longer registered."""

    def _extract(self, tmp_path, meta_rows):
        # A BUILT-IN extension, so the rebuild's attach path never reaches
        # `INSTALL … FROM community` — these tests must not touch the network.
        return _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            url="https://example.invalid",
            token_env="",
            meta_rows=meta_rows,
        )

    def _rebuild(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)
        orch = SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb"))
        return orch.rebuild()

    def test_an_orphan_sources_remote_meta_rows_get_no_master_view(self, tmp_path, monkeypatch):
        self._extract(tmp_path, [("sales", "remote")])
        _registry(monkeypatch, [])

        result = self._rebuild(tmp_path, monkeypatch)

        assert result.get("snowflake", []) == []

    def test_a_registered_sources_rows_are_unaffected(self, tmp_path, monkeypatch):
        """Positive control. The inner object here is a plain view over a local
        table rather than a real remote one, so this asserts only that the gate
        does not suppress a source the registry still vouches for."""
        self._extract(tmp_path, [("sales", "remote")])
        _registry(monkeypatch, [_remote_row("snowflake", "sales")])

        result = self._rebuild(tmp_path, monkeypatch)

        assert result.get("snowflake") == ["sales"]

    def test_a_purely_local_source_is_never_warned_about(self, tmp_path, monkeypatch, caplog):
        """The gate is asked only about a source that declares remote content.

        A Keboola/local extract has no ``_remote_attach`` and no remote
        ``_meta`` row, so asking anyway would print an orphan warning naming a
        remote attach that source never had — on every rebuild, forever.
        """
        d = tmp_path / "extracts" / "keboola"
        d.mkdir(parents=True)
        c = duckdb.connect(str(d / "extract.duckdb"))
        c.execute(
            """CREATE TABLE _meta (
                table_name VARCHAR, description VARCHAR, rows BIGINT,
                size_bytes BIGINT, extracted_at TIMESTAMP, query_mode VARCHAR
            )"""
        )
        c.execute("INSERT INTO _meta VALUES ('orders', '', 0, 0, current_timestamp, 'local')")
        c.execute("CREATE TABLE orders (id INTEGER)")
        c.close()
        _registry(monkeypatch, [])

        with caplog.at_level(logging.WARNING):
            result = self._rebuild(tmp_path, monkeypatch)

        assert result.get("keboola") == ["orders"]
        assert [r for r in caplog.records if "extracts/keboola" in r.message] == []

    def test_a_local_row_in_the_same_extract_survives(self, tmp_path, monkeypatch):
        """Only the remote half is derived from the connection that is gone."""
        self._extract(tmp_path, [("sales", "remote"), ("cached", "local")])
        _registry(monkeypatch, [])

        result = self._rebuild(tmp_path, monkeypatch)

        assert result.get("snowflake") == ["cached"]


class TestQueryPath:
    """``src.db._reattach_remote_extensions`` runs on every read-only connection
    open under the legacy analytics backend — the orphan cost one warehouse
    login per API request there, not one per rebuild."""

    def _attach_and_call(self, extracts_dir: Path, source: str):
        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts_dir / source / 'extract.duckdb'}' AS {source} (READ_ONLY)")
        _reattach_remote_extensions(conn, extracts_dir)
        return conn

    def test_orphan_source_takes_no_step_toward_the_warehouse(self, tmp_path, monkeypatch, sf_egress, caplog):
        """``install_snowflake_adbc_driver`` is the first thing the Snowflake
        branch does once a row is accepted — before the ``LOAD``, before the
        ATTACH. Not reaching it is the crisp signal that the gate stopped the
        row rather than a later step failing for an unrelated reason."""
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [])

        with caplog.at_level(logging.WARNING):
            conn = self._attach_and_call(extracts, "snowflake")

        assert sf_egress == []
        attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        assert "sf" not in attached
        assert any("extracts/snowflake" in r.message for r in caplog.records)

    def test_registered_source_reaches_the_snowflake_branch(self, tmp_path, monkeypatch, sf_egress):
        """Positive control for the assertion above: one registry row's
        difference and the same extract gets as far as preparing the driver."""
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [_remote_row("snowflake")])

        self._attach_and_call(extracts, "snowflake")

        assert "install_driver" in sf_egress

    def test_registered_source_reaches_the_allowlist(self, tmp_path, monkeypatch, caplog):
        """Positive control: with the source registered, the request gets past
        the gate and is judged by the extension allowlist instead — which is
        what refuses ``httpfs`` here, one layer further in."""
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "src1" / "extract.duckdb", alias="ext_alias", extension="httpfs", token_env="")
        _registry(monkeypatch, [_remote_row("src1")])

        with caplog.at_level(logging.ERROR):
            conn = self._attach_and_call(extracts, "src1")

        attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        assert "ext_alias" not in attached
        assert any("not in allowlist" in r.message for r in caplog.records)

    def test_unreadable_registry_fails_closed(self, tmp_path, monkeypatch, sf_egress, caplog):
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [], raises=True)

        with caplog.at_level(logging.WARNING):
            self._attach_and_call(extracts, "snowflake")

        assert sf_egress == []

    def test_a_revoked_alias_is_detached_even_though_it_was_already_attached(self, tmp_path, monkeypatch, sf_egress):
        """CWE-613, Devin review on PR #2600.

        The DuckLake reader holds its ATTACH for the life of the process, so
        an earlier cut of this — which skipped the check for an
        already-attached alias to keep a registry round trip off the
        per-request path — made revocation unreachable there: a disconnected
        source stayed queryable, with its credential, until a restart.
        Declining to re-attach is not enough; the credentialed catalog has to
        go away.
        """
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [])

        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts / 'snowflake' / 'extract.duckdb'}' AS snowflake (READ_ONLY)")
        conn.execute("ATTACH ':memory:' AS sf")
        _reattach_remote_extensions(conn, extracts)

        attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        assert "sf" not in attached, "a revoked source must lose its attached catalog, not just fail to re-attach"

    def test_a_still_registered_alias_is_left_attached(self, tmp_path, monkeypatch, sf_egress):
        """Positive control — revocation must not detach a live source."""
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [_remote_row("snowflake")])

        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts / 'snowflake' / 'extract.duckdb'}' AS snowflake (READ_ONLY)")
        conn.execute("ATTACH ':memory:' AS sf")
        _reattach_remote_extensions(conn, extracts)

        attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        assert "sf" in attached

    def test_the_registry_read_is_amortised_across_requests(self, tmp_path, monkeypatch):
        """The property the old bypass was protecting, kept by caching instead.

        ``src.ducklake_session._refresh_bq_secrets`` calls this on EVERY read
        request against the long-lived DuckLake reader; its docstring names
        "does not scan table_registry" as what keeps that affordable. One read
        per AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS, not one per request.
        """
        monkeypatch.setenv("AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS", "300")
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [_remote_row("snowflake")])

        for _ in range(5):
            conn = duckdb.connect()
            conn.execute(f"ATTACH '{extracts / 'snowflake' / 'extract.duckdb'}' AS snowflake (READ_ONLY)")
            _reattach_remote_extensions(conn, extracts)
            conn.close()

        assert _FakeRegistry.reads == 1, "five requests must not be five registry round trips"

    def test_unregistering_invalidates_the_cache_in_this_process(self, tmp_path, monkeypatch):
        """Otherwise a just-disconnected source stays reachable for the whole
        TTL even in the process that disconnected it."""
        from src.remote_attach_gate import invalidate_registry_cache

        monkeypatch.setenv("AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS", "300")
        extracts = tmp_path / "extracts"
        _write_extract(extracts / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [_remote_row("snowflake")])

        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts / 'snowflake' / 'extract.duckdb'}' AS snowflake (READ_ONLY)")
        conn.execute("ATTACH ':memory:' AS sf")
        _reattach_remote_extensions(conn, extracts)
        assert "sf" in {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}

        # The row goes, and the handler invalidates — without which the cached
        # view would keep saying "registered" for the next 300 seconds.
        monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _FakeRegistry([], False))
        invalidate_registry_cache()
        _reattach_remote_extensions(conn, extracts)

        assert "sf" not in {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}


class TestPrewarm:
    def test_orphan_source_extension_is_not_installed(self, tmp_path, monkeypatch):
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [])
        installed: list[str] = []
        monkeypatch.setattr("src.remote_extension_prewarm._install_extension", installed.append)

        result = prewarm_remote_attach_extensions(tmp_path)

        assert installed == []
        assert result["installed"] == []

    def test_registered_source_extension_is_installed(self, tmp_path, monkeypatch):
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [_remote_row("snowflake")])
        installed: list[str] = []
        monkeypatch.setattr("src.remote_extension_prewarm._install_extension", installed.append)

        prewarm_remote_attach_extensions(tmp_path)

        assert installed == ["snowflake"]

    def test_unreadable_registry_fails_open(self, tmp_path, monkeypatch):
        """Unlike the two attach paths: ``INSTALL`` sends no credential to
        anyone, and a registry blip at boot must not leave every remote row
        answering ``Catalog "sf" does not exist`` for the life of the process."""
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")
        _registry(monkeypatch, [], raises=True)
        installed: list[str] = []
        monkeypatch.setattr("src.remote_extension_prewarm._install_extension", installed.append)

        prewarm_remote_attach_extensions(tmp_path)

        assert installed == ["snowflake"]


class TestDisarm:
    def test_removes_remote_attach_and_remote_meta_but_keeps_local(self, tmp_path):
        db = _write_extract(
            tmp_path / "snowflake" / "extract.duckdb",
            meta_rows=[("sales", "remote"), ("cached", "local")],
        )

        outcome = disarm_remote_attach(db.parent, source="snowflake")

        assert outcome["disarmed"] is True
        c = duckdb.connect(str(db), read_only=True)
        objects = {r[0] for r in c.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        assert "_remote_attach" not in objects
        assert "sales" not in objects
        assert "cached" in objects
        assert [r[0] for r in c.execute("SELECT table_name FROM _meta").fetchall()] == ["cached"]
        c.close()

    def test_is_a_no_op_without_an_extract(self, tmp_path):
        assert disarm_remote_attach(tmp_path / "nothing", source="snowflake")["disarmed"] is False

    def test_is_a_no_op_on_a_purely_local_extract(self, tmp_path):
        d = tmp_path / "keboola"
        d.mkdir(parents=True)
        c = duckdb.connect(str(d / "extract.duckdb"))
        c.execute("CREATE TABLE _meta (table_name VARCHAR, query_mode VARCHAR)")
        c.execute("INSERT INTO _meta VALUES ('orders', 'local')")
        c.close()

        outcome = disarm_remote_attach(d, source="keboola")

        assert outcome == {"disarmed": False, "reason": "nothing_to_disarm"}


class TestOrphanExtractRemoval:
    def test_removes_a_remote_capable_extract(self, tmp_path):
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")

        outcome = remove_orphan_remote_extract(tmp_path, "snowflake")

        assert outcome["removed"] is True
        assert not (tmp_path / "snowflake").exists()

    def test_leaves_a_batch_extract_alone(self, tmp_path):
        """Narrow on purpose: a Keboola/local extract carries no credential
        reference, so deleting an admin's parquets buys nothing."""
        d = tmp_path / "keboola"
        (d / "data").mkdir(parents=True)
        duckdb.connect(str(d / "extract.duckdb")).close()

        outcome = remove_orphan_remote_extract(tmp_path, "keboola")

        assert outcome == {"removed": False, "reason": "not_remote_capable"}
        assert d.exists()

    def test_refuses_a_source_type_that_is_not_an_identifier(self, tmp_path):
        assert remove_orphan_remote_extract(tmp_path, "../etc")["reason"] == "unsafe_source_type"

    def test_refuses_a_symlink_that_leaves_the_extracts_root(self, tmp_path):
        outside = tmp_path / "outside"
        _write_extract(outside / "extract.duckdb")
        extracts = tmp_path / "extracts"
        extracts.mkdir()
        (extracts / "snowflake").symlink_to(outside, target_is_directory=True)

        outcome = remove_orphan_remote_extract(extracts, "snowflake")

        assert outcome["reason"] == "outside_extracts_root"
        assert (outside / "extract.duckdb").exists()

    def test_probe_reports_false_for_a_missing_extract(self, tmp_path):
        assert extract_has_remote_attach(tmp_path / "nope") is False


class TestUnregisterLastTableCleansUpTheExtract:
    """``DELETE /api/admin/registry/{id}`` — the manual remediation the issue
    reporter had to perform by hand, done by the endpoint."""

    @staticmethod
    def _auth(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def test_last_remote_row_takes_the_extract_directory_with_it(self, seeded_app):
        from src.repositories import table_registry_repo

        data_dir = seeded_app["env"]["data_dir"]
        _write_extract(data_dir / "extracts" / "snowflake" / "extract.duckdb")
        table_registry_repo().register(
            id="sales",
            name="sales",
            source_type="snowflake",
            bucket="DB.PUBLIC",
            source_table="SALES",
            query_mode="remote",
        )

        c = seeded_app["client"]
        r = c.delete("/api/admin/registry/sales", headers=self._auth(seeded_app["admin_token"]))

        assert r.status_code == 204, r.text
        assert not (data_dir / "extracts" / "snowflake").exists()

    def test_a_source_that_still_has_rows_keeps_its_extract(self, seeded_app):
        from src.repositories import table_registry_repo

        data_dir = seeded_app["env"]["data_dir"]
        _write_extract(data_dir / "extracts" / "snowflake" / "extract.duckdb")
        for table_id in ("sales", "orders"):
            table_registry_repo().register(
                id=table_id,
                name=table_id,
                source_type="snowflake",
                bucket="DB.PUBLIC",
                source_table=table_id.upper(),
                query_mode="remote",
            )

        c = seeded_app["client"]
        r = c.delete("/api/admin/registry/sales", headers=self._auth(seeded_app["admin_token"]))

        assert r.status_code == 204, r.text
        assert (data_dir / "extracts" / "snowflake" / "extract.duckdb").exists()

    def test_the_materialized_parquet_goes_for_any_connector(self, seeded_app):
        """Pre-#2587 the parquet drop was gated on
        ``source_type in ("bigquery", "keboola")``, so a materialized Snowflake
        or Databricks row left its parquet behind on every unregistration."""
        from src.repositories import table_registry_repo

        data_dir = seeded_app["env"]["data_dir"]
        parquet = data_dir / "extracts" / "snowflake" / "data" / "rollup.parquet"
        parquet.parent.mkdir(parents=True, exist_ok=True)
        parquet.write_bytes(b"PAR1")
        table_registry_repo().register(
            id="rollup",
            name="rollup",
            source_type="snowflake",
            query_mode="materialized",
        )

        c = seeded_app["client"]
        r = c.delete("/api/admin/registry/rollup", headers=self._auth(seeded_app["admin_token"]))

        assert r.status_code == 204, r.text
        assert not parquet.exists()


class TestRebuildFromRegistryDisarms:
    """Every connector that WRITES a ``_remote_attach`` also removes it.

    Each of these paths used to ``return {"skipped": True}`` without touching
    disk, which is precisely how the orphan outlived the disconnection: the one
    routine that knows the source has nothing to attach any more was also the
    one that left the instruction to attach it in place.
    """

    class _EmptyRegistry:
        def list_by_source(self, source):
            return []

        def list_all(self):
            return []

    def test_snowflake_with_no_remote_rows(self, tmp_path, monkeypatch):
        from connectors.snowflake import extract_init

        _write_extract(tmp_path / "extract.duckdb", meta_rows=[("sales", "remote")])
        monkeypatch.setattr(
            "connectors.snowflake.settings.resolve_snowflake_settings",
            lambda: {
                "account": "acme",
                "database": "DB",
                "warehouse": "WH",
                "user": "svc",
                "role": "R",
            },
        )
        monkeypatch.setattr("src.repositories.table_registry_repo", self._EmptyRegistry)

        result = extract_init.rebuild_from_registry(str(tmp_path))

        assert result["reason"] == "no_remote_rows"
        assert extract_has_remote_attach(tmp_path) is False

    def test_snowflake_with_the_connection_cleared(self, tmp_path, monkeypatch):
        """The reported sequence: unregister the tables, then clear
        ``data_source.snowflake`` — after which the settings no longer resolve
        at all and the old code returned before looking at the extract."""
        from connectors.snowflake import extract_init

        _write_extract(tmp_path / "extract.duckdb")
        monkeypatch.setattr("connectors.snowflake.settings.resolve_snowflake_settings", lambda: None)

        result = extract_init.rebuild_from_registry(str(tmp_path))

        assert result["reason"] == "not_configured"
        assert extract_has_remote_attach(tmp_path) is False

    def test_databricks_with_attach_disabled(self, tmp_path, monkeypatch):
        from connectors.databricks import extract_init

        _write_extract(tmp_path / "extract.duckdb", alias="uc", extension="uc_catalog")
        monkeypatch.setattr("connectors.databricks.attach.attach_enabled", lambda: False)

        result = extract_init.rebuild_from_registry(str(tmp_path))

        assert result["reason"] == "attach_disabled"
        assert extract_has_remote_attach(tmp_path) is False

    def test_bigquery_with_no_registered_rows(self, tmp_path, monkeypatch):
        from connectors.bigquery import extractor

        _write_extract(tmp_path / "extract.duckdb", alias="bq", extension="bigquery", token_env="")
        monkeypatch.setattr("connectors.bigquery.extractor._resolve_bq_project_id", lambda: "some-project")
        monkeypatch.setattr("src.repositories.table_registry_repo", self._EmptyRegistry)

        result = extractor.rebuild_from_registry(output_dir=str(tmp_path))

        assert result["skipped"] is True
        assert extract_has_remote_attach(tmp_path) is False

    def test_a_configured_source_with_rows_is_left_armed(self, tmp_path, monkeypatch):
        """Positive control — disarming must be reachable only from the
        nothing-to-build branches."""
        from connectors.bigquery import extractor

        _write_extract(tmp_path / "extract.duckdb", alias="bq", extension="bigquery", token_env="")
        monkeypatch.setattr("connectors.bigquery.extractor._resolve_bq_project_id", lambda: "some-project")

        class _OneRow(self._EmptyRegistry):
            def list_by_source(self, source):
                return [{"name": "orders", "source_type": "bigquery", "query_mode": "remote"}]

        monkeypatch.setattr("src.repositories.table_registry_repo", _OneRow)
        monkeypatch.setattr(
            "connectors.bigquery.extractor.init_extract", lambda *a, **k: {"tables_registered": 1, "errors": []}
        )

        result = extractor.rebuild_from_registry(output_dir=str(tmp_path))

        assert result["skipped"] is False
        assert extract_has_remote_attach(tmp_path) is True


class TestDevinReviewFollowUps:
    """Four leaks the first cut of this change left open (Devin review, PR #2600).

    Each one is the same shape: the gate stopped the *attach*, but some other
    surface kept treating the orphan's `_meta` rows — or its extract file — as
    live state.
    """

    def test_view_ownership_is_released_for_an_orphans_remote_rows(self, tmp_path, monkeypatch):
        """Otherwise the name is parked forever: the pre-scan keeps reporting
        the pair, reconcile never releases it, and a live source that starts
        publishing the same name can never claim it."""
        _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            token_env="",
            meta_rows=[("sales", "remote"), ("cached", "local")],
        )
        _registry(monkeypatch, [])
        from src.remote_attach_gate import RemoteAttachGate

        pairs, clean = SyncOrchestrator()._scan_meta_pairs(tmp_path / "extracts", RemoteAttachGate(context="test"))

        assert clean is True
        assert ("snowflake", "cached") in pairs
        assert ("snowflake", "sales") not in pairs

    def test_an_unreadable_registry_releases_nothing(self, tmp_path, monkeypatch):
        """ "Unknown" is not "gone". Dropping an ownership on a transient
        registry outage would let another source take the name, so the refusal
        goes through the existing ``clean=False`` valve — which skips reconcile
        for the whole rebuild — instead."""
        _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            token_env="",
            meta_rows=[("sales", "remote")],
        )
        _registry(monkeypatch, [], raises=True)
        from src.remote_attach_gate import RemoteAttachGate

        _, clean = SyncOrchestrator()._scan_meta_pairs(tmp_path / "extracts", RemoteAttachGate(context="test"))

        assert clean is False, "reconcile must be skipped, not run against a truncated pair list"

    def test_an_orphans_remote_row_gets_no_sync_state(self, tmp_path, monkeypatch):
        """`_update_sync_state` skips `materialized` and nothing else, and
        `_build_manifest_for_user` defaults a registry-less sync_state row to
        `query_mode='local'` — so an unfiltered orphan became a manifest entry
        advertising a parquet that does not exist."""
        _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            token_env="",
            meta_rows=[("sales", "remote"), ("cached", "local")],
        )
        _registry(monkeypatch, [])
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)

        seen: list[list] = []
        monkeypatch.setattr(
            SyncOrchestrator,
            "_update_sync_state",
            lambda self, meta_rows, source_name: seen.append(list(meta_rows)),
        )
        SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb")).rebuild()

        published = {row[0] for rows in seen for row in rows}
        assert "cached" in published
        assert "sales" not in published

    def test_a_registration_that_lands_mid_cleanup_keeps_its_extract(self, tmp_path):
        """The emptiness check and the delete are not atomic — the registry
        write lock is per table id. The predicate is re-asked immediately
        before ``rmtree``."""
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")

        outcome = remove_orphan_remote_extract(tmp_path, "snowflake", still_orphaned=lambda: False)

        assert outcome == {"removed": False, "reason": "no_longer_orphaned"}
        assert (tmp_path / "snowflake" / "extract.duckdb").exists()

    def test_an_unanswerable_recheck_does_not_authorise_the_delete(self, tmp_path):
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")

        def boom():
            raise RuntimeError("registry unreachable")

        outcome = remove_orphan_remote_extract(tmp_path, "snowflake", still_orphaned=boom)

        assert outcome["reason"] == "recheck_failed"
        assert (tmp_path / "snowflake" / "extract.duckdb").exists()

    def test_a_confirmed_orphan_is_still_removed(self, tmp_path):
        """Positive control for the two above."""
        _write_extract(tmp_path / "snowflake" / "extract.duckdb")

        outcome = remove_orphan_remote_extract(tmp_path, "snowflake", still_orphaned=lambda: True)

        assert outcome["removed"] is True
        assert not (tmp_path / "snowflake").exists()

    def test_bigquery_disarms_when_the_project_is_cleared(self, tmp_path, monkeypatch):
        from connectors.bigquery import extractor

        _write_extract(tmp_path / "extract.duckdb", alias="bq", extension="bigquery", token_env="")
        monkeypatch.setattr("connectors.bigquery.extractor._resolve_bq_project_id", lambda: "")

        result = extractor.rebuild_from_registry(output_dir=str(tmp_path))

        assert result["project_id"] == ""
        assert extract_has_remote_attach(tmp_path) is False

    def test_bigquery_disarms_for_a_materialized_only_registry(self, tmp_path, monkeypatch):
        """`init_extract` writes `_remote_attach` unconditionally but skips
        every materialized row, so unregistering the last remote row while a
        materialized one remains re-armed an attach with nothing to attach for.
        The extract file itself must survive — `rebuild()` skips a source
        directory with no `extract.duckdb`, and the materialized parquets are
        discovered through it."""
        from connectors.bigquery import extractor

        monkeypatch.setattr("connectors.bigquery.extractor._resolve_bq_project_id", lambda: "some-project")

        class _MaterializedOnly:
            def list_by_source(self, source):
                return [{"name": "rollup", "source_type": "bigquery", "query_mode": "materialized"}]

            def list_all(self):
                return []

        monkeypatch.setattr("src.repositories.table_registry_repo", _MaterializedOnly)

        def _fake_init_extract(output_dir, project_id, tables):
            _write_extract(
                pathlib.Path(output_dir) / "extract.duckdb",
                alias="bq",
                extension="bigquery",
                token_env="",
            )
            return {"tables_registered": 0, "errors": []}

        monkeypatch.setattr("connectors.bigquery.extractor.init_extract", _fake_init_extract)

        result = extractor.rebuild_from_registry(output_dir=str(tmp_path))

        assert result["skipped"] is False
        assert (tmp_path / "extract.duckdb").exists(), "the extract must survive for the parquet fallback"
        assert extract_has_remote_attach(tmp_path) is False

    def test_bigquery_with_a_remote_row_stays_armed(self, tmp_path, monkeypatch):
        """Positive control for the two BigQuery cases above."""
        from connectors.bigquery import extractor

        monkeypatch.setattr("connectors.bigquery.extractor._resolve_bq_project_id", lambda: "some-project")

        class _Mixed:
            def list_by_source(self, source):
                return [
                    {"name": "rollup", "source_type": "bigquery", "query_mode": "materialized"},
                    {"name": "orders", "source_type": "bigquery", "query_mode": "remote"},
                ]

            def list_all(self):
                return []

        monkeypatch.setattr("src.repositories.table_registry_repo", _Mixed)

        def _fake_init_extract(output_dir, project_id, tables):
            _write_extract(
                pathlib.Path(output_dir) / "extract.duckdb",
                alias="bq",
                extension="bigquery",
                token_env="",
            )
            return {"tables_registered": 1, "errors": []}

        monkeypatch.setattr("connectors.bigquery.extractor.init_extract", _fake_init_extract)

        extractor.rebuild_from_registry(output_dir=str(tmp_path))

        assert extract_has_remote_attach(tmp_path) is True


class TestPartialUnregistration:
    """A source can lose ONE remote table and stay registered (Devin review, PR #2600).

    `allows()` answers "should this source be ATTACHed" and is per-source
    because the ATTACH is. The `_meta` rows are per table, and nothing rebuilds
    a Snowflake or Databricks extract when a row is unregistered the way it
    does a BigQuery one — so the dropped table's row sits in the extract and,
    at source granularity, sails through.
    """

    def _rebuild(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)
        orch = SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb"))
        return orch.rebuild()

    def _two_remote_tables(self, tmp_path):
        return _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            url="https://example.invalid",
            token_env="",
            meta_rows=[("sales", "remote"), ("orders", "remote")],
        )

    def test_the_survivor_keeps_its_view_and_the_dropped_one_loses_it(self, tmp_path, monkeypatch):
        self._two_remote_tables(tmp_path)
        _registry(monkeypatch, [_remote_row("snowflake", "orders")])

        result = self._rebuild(tmp_path, monkeypatch)

        assert result.get("snowflake") == ["orders"]

    def test_the_dropped_one_gets_no_sync_state(self, tmp_path, monkeypatch):
        self._two_remote_tables(tmp_path)
        _registry(monkeypatch, [_remote_row("snowflake", "orders")])
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)

        seen: list[list] = []
        monkeypatch.setattr(
            SyncOrchestrator,
            "_update_sync_state",
            lambda self, meta_rows, source_name: seen.append(list(meta_rows)),
        )
        SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb")).rebuild()

        published = {row[0] for rows in seen for row in rows}
        assert published == {"orders"}

    def test_the_dropped_one_releases_its_view_name(self, tmp_path, monkeypatch):
        """Otherwise the name stays parked and no live source can take it."""
        from src.remote_attach_gate import RemoteAttachGate

        self._two_remote_tables(tmp_path)
        _registry(monkeypatch, [_remote_row("snowflake", "orders")])

        pairs, clean = SyncOrchestrator()._scan_meta_pairs(tmp_path / "extracts", RemoteAttachGate(context="test"))

        assert clean is True
        assert ("snowflake", "orders") in pairs
        assert ("snowflake", "sales") not in pairs

    def test_the_source_is_still_attached_for_the_survivor(self, tmp_path, monkeypatch, captured_conn, sf_egress):
        """The ATTACH itself stays per-source: one live remote table is reason
        enough to log in, and refusing it would take the survivor down too."""
        conn, sql_calls = captured_conn
        _registry(monkeypatch, [_remote_row("snowflake", "orders")])

        SyncOrchestrator()._attach_remote_extensions(conn, "snowflake")

        assert "attach" in sf_egress


class TestStaleSyncStateIsCleared:
    """Filtering the input to `_update_sync_state` stops a REWRITE, not a row
    an earlier rebuild already wrote (Devin review, PR #2600).

    `_update_sync_state` only upserts. The reported instance was already in
    exactly this state — a `sync_state` row for a table whose registry row is
    long gone — and `_build_manifest_for_user` defaults a registry-less row to
    `query_mode='local'`, so `agnes pull` kept being offered a parquet that
    does not exist.
    """

    def _rebuild(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)
        return SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb")).rebuild()

    def _orphan_with_stale_state(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            url="https://example.invalid",
            token_env="",
            meta_rows=[("sales", "remote"), ("cached", "local")],
        )
        from src.repositories import sync_state_repo

        sync_state_repo().update_sync("sales", rows=100, file_size_bytes=10, hash="abc")
        sync_state_repo().update_sync("cached", rows=5, file_size_bytes=1, hash="def")

    def test_the_orphans_stale_row_is_deleted(self, tmp_path, monkeypatch):
        from src.repositories import sync_state_repo

        self._orphan_with_stale_state(tmp_path, monkeypatch)
        _registry(monkeypatch, [])
        assert sync_state_repo().get_table_state("sales") is not None

        self._rebuild(tmp_path, monkeypatch)

        assert sync_state_repo().get_table_state("sales") is None

    def test_a_local_row_in_the_same_extract_keeps_its_state(self, tmp_path, monkeypatch):
        from src.repositories import sync_state_repo

        self._orphan_with_stale_state(tmp_path, monkeypatch)
        _registry(monkeypatch, [])

        self._rebuild(tmp_path, monkeypatch)

        assert sync_state_repo().get_table_state("cached") is not None

    def test_an_unreadable_registry_deletes_nothing(self, tmp_path, monkeypatch):
        """ "Unknown" is not "gone", and unlike a withheld view — which the next
        rebuild puts back — a deleted sync_state row is unrecoverable."""
        from src.repositories import sync_state_repo

        self._orphan_with_stale_state(tmp_path, monkeypatch)
        _registry(monkeypatch, [], raises=True)

        self._rebuild(tmp_path, monkeypatch)

        assert sync_state_repo().get_table_state("sales") is not None

    def test_a_registered_remote_row_keeps_its_state(self, tmp_path, monkeypatch):
        """Positive control."""
        from src.repositories import sync_state_repo

        self._orphan_with_stale_state(tmp_path, monkeypatch)
        _registry(monkeypatch, [_remote_row("snowflake", "sales")])

        self._rebuild(tmp_path, monkeypatch)

        assert sync_state_repo().get_table_state("sales") is not None


class TestClaimedNamesSurviveTheSyncStateClear:
    """`sync_state` is keyed globally; the refusal is keyed `(source, name)`.

    They disagree the moment a name moves between sources (Devin review, PR
    #2600): an orphaned Snowflake `sales` on disk while a live BigQuery `sales`
    is registered. Sources are walked in directory order, so BigQuery publishes
    its state and Snowflake's cleanup would then delete it — the table stays
    registered and queryable while vanishing from the manifest.
    """

    def _setup(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        _write_extract(
            tmp_path / "extracts" / "snowflake" / "extract.duckdb",
            alias="ext",
            extension="httpfs",
            url="https://example.invalid",
            token_env="",
            meta_rows=[("sales", "remote")],
        )
        from src.repositories import sync_state_repo

        sync_state_repo().update_sync("sales", rows=100, file_size_bytes=10, hash="abc")

    def _rebuild(self, tmp_path):
        (tmp_path / "analytics").mkdir(parents=True, exist_ok=True)
        return SyncOrchestrator(analytics_db_path=str(tmp_path / "analytics" / "server.duckdb")).rebuild()

    def test_another_sources_remote_row_keeps_the_name_alive(self, tmp_path, monkeypatch):
        from src.repositories import sync_state_repo

        self._setup(tmp_path, monkeypatch)
        _registry(monkeypatch, [_remote_row("bigquery", "sales")])

        self._rebuild(tmp_path)

        assert sync_state_repo().get_table_state("sales") is not None

    def test_a_local_row_anywhere_keeps_the_name_alive(self, tmp_path, monkeypatch):
        """Not just remote rows — a local or materialized row owns that
        globally-keyed sync_state entry just as much."""
        from src.repositories import sync_state_repo

        self._setup(tmp_path, monkeypatch)
        _registry(monkeypatch, [{"name": "sales", "source_type": "keboola", "query_mode": "local"}])

        self._rebuild(tmp_path)

        assert sync_state_repo().get_table_state("sales") is not None

    def test_a_registry_row_whose_id_is_the_name_keeps_it_alive(self, tmp_path, monkeypatch, caplog):
        """sync_state may be keyed by a registry id rather than a name — and an
        id-only match is genuinely ambiguous, so it is kept AND flagged.

        `sync_state.table_id` holds either a registry id or a bare name, with
        nothing recording which, so a row keyed `sales` may belong to this
        orphan or to a live row whose id is `sales` and whose name is
        `Sales Report`. `app/api/sync.py::_reg_for` resolves ids before names,
        so keeping the wrong one serves the orphan's hash under the live row's
        identity (Devin review, PR #2600). That predates this cleanup —
        before it nothing deleted the orphan's row at all — and resolving it
        needs provenance on sync_state. Keeping is the recoverable direction:
        deleting a live table's bookkeeping is not put back until its next
        sync. The warning is the operator's handle on it.
        """
        from src.repositories import sync_state_repo

        self._setup(tmp_path, monkeypatch)
        _registry(
            monkeypatch, [{"id": "sales", "name": "Sales Report", "source_type": "keboola", "query_mode": "local"}]
        )

        with caplog.at_level(logging.WARNING):
            self._rebuild(tmp_path)

        assert sync_state_repo().get_table_state("sales") is not None
        assert any("records no provenance" in r.message for r in caplog.records)

    def test_a_name_nothing_claims_is_still_deleted(self, tmp_path, monkeypatch):
        """Positive control — the guard must not block every delete."""
        from src.repositories import sync_state_repo

        self._setup(tmp_path, monkeypatch)
        _registry(monkeypatch, [{"name": "unrelated", "source_type": "keboola", "query_mode": "local"}])

        self._rebuild(tmp_path)

        assert sync_state_repo().get_table_state("sales") is None


class TestEveryRegistryWriteDropsTheCache:
    """The TTL cache is invalidated at the repository, not at each caller.

    Devin review on PR #2600 noted the first cut invalidated on deletion only,
    so a *registration* (or a `query_mode` flip, since `register` is an upsert)
    could be denied by a query process for the rest of the TTL. Placing it on
    `TableRegistryRepository` instead of on the handlers covers the writers in
    `app/api/admin.py`, `app/api/collections.py`, `src/ingest/tabular.py` and
    `src/data_apps/tables_service.py` at once — a writer that forgets is
    exactly the coupling failure #2587 was about.
    """

    @staticmethod
    def _cached_view():
        from src.remote_attach_gate import registered_remote_tables

        return registered_remote_tables(300.0)

    def test_registering_a_remote_row_is_visible_immediately(self, e2e_env):
        from src.remote_attach_gate import invalidate_registry_cache
        from src.repositories import table_registry_repo

        invalidate_registry_cache()
        assert ("snowflake", "sales") not in self._cached_view()

        table_registry_repo().register(id="sales", name="sales", source_type="snowflake", query_mode="remote")

        assert ("snowflake", "sales") in self._cached_view(), (
            "a 300s cache must not hide a table that was just registered"
        )

    def test_unregistering_is_visible_immediately(self, e2e_env):
        from src.remote_attach_gate import invalidate_registry_cache
        from src.repositories import table_registry_repo

        table_registry_repo().register(id="sales", name="sales", source_type="snowflake", query_mode="remote")
        invalidate_registry_cache()
        assert ("snowflake", "sales") in self._cached_view()

        table_registry_repo().unregister("sales")

        assert ("snowflake", "sales") not in self._cached_view()

    def test_flipping_query_mode_away_from_remote_is_visible_immediately(self, e2e_env):
        """`register` is an upsert, so this is how a row stops being remote."""
        from src.remote_attach_gate import invalidate_registry_cache
        from src.repositories import table_registry_repo

        table_registry_repo().register(id="sales", name="sales", source_type="snowflake", query_mode="remote")
        invalidate_registry_cache()
        assert ("snowflake", "sales") in self._cached_view()

        table_registry_repo().register(id="sales", name="sales", source_type="snowflake", query_mode="materialized")

        assert ("snowflake", "sales") not in self._cached_view()


class TestACacheReadThatLosesARaceIsNotPublished:
    """A read that started before a registry write must not install its
    pre-write rows afterwards (Devin review, PR #2600).

    The invalidation and the publication each take the lock, but the registry
    read happens between them without it. So a reader could fetch the old rows,
    lose the race to a write + invalidation, and then publish the old set with
    a fresh timestamp — freezing the stale answer for a whole TTL. A generation
    counter, captured before the read and compared at publish time, closes it.

    Both directions are covered: denying a table that was just registered, and
    — the one that matters more — still allowing one that was just revoked.
    """

    @staticmethod
    def _racing_repo(first_rows, later_rows, entered, release):
        calls = {"n": 0}

        class _Repo:
            def list_all(self):
                calls["n"] += 1
                if calls["n"] == 1:
                    entered.set()
                    assert release.wait(10), "the test's second phase never ran"
                    return list(first_rows)
                return list(later_rows)

        return _Repo, calls

    def _run_race(self, monkeypatch, first_rows, later_rows):
        """Drive the interleaving, return (what a later reader sees, read count)."""
        import threading

        from src.remote_attach_gate import invalidate_registry_cache, registered_remote_tables

        entered, release = threading.Event(), threading.Event()
        repo_cls, calls = self._racing_repo(first_rows, later_rows, entered, release)
        invalidate_registry_cache()
        monkeypatch.setattr("src.repositories.table_registry_repo", repo_cls)

        raced: list = []
        reader = threading.Thread(target=lambda: raced.append(registered_remote_tables(300.0)))
        reader.start()
        assert entered.wait(10), "the reader never reached the registry"

        # The write lands and invalidates while the reader is still inside its
        # registry read, holding the pre-write rows.
        invalidate_registry_cache()
        release.set()
        reader.join(10)
        assert not reader.is_alive()

        return registered_remote_tables(300.0), calls["n"]

    def test_a_just_registered_table_is_not_denied_for_the_ttl(self, monkeypatch):
        after, reads = self._run_race(
            monkeypatch,
            first_rows=[],
            later_rows=[{"name": "sales", "source_type": "snowflake", "query_mode": "remote"}],
        )

        assert ("snowflake", "sales") in after
        assert reads == 2, "the losing read must not have been cached"

    def test_a_just_revoked_table_is_not_allowed_for_the_ttl(self, monkeypatch):
        """The direction Devin's example did not cover, and the one with teeth:
        publishing the pre-write rows would keep a disconnected source
        attachable for the whole TTL."""
        after, reads = self._run_race(
            monkeypatch,
            first_rows=[{"name": "sales", "source_type": "snowflake", "query_mode": "remote"}],
            later_rows=[],
        )

        assert ("snowflake", "sales") not in after
        assert reads == 2, "the losing read must not have been cached"

    def test_an_uncontended_read_is_still_cached(self, monkeypatch):
        """Positive control — the generation check must not disable caching."""
        from src.remote_attach_gate import invalidate_registry_cache, registered_remote_tables

        _registry(monkeypatch, [_remote_row("snowflake")])
        invalidate_registry_cache()

        first = registered_remote_tables(300.0)
        second = registered_remote_tables(300.0)

        assert first == second == {("snowflake", "orders")}
        assert _FakeRegistry.reads == 1
