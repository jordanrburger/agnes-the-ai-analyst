"""#2624: a Keboola `remote` row on a NAMED `source_connections` connection
must become queryable end to end — its own `_remote_attach` alias (not the
shared `kbc` one, first-writer-wins) and its own credential resolution at
re-ATTACH time (the connection's vault slot, not the instance-wide env/named
secret the generic resolver reads).

Covers `connectors.keboola.remote_attach` (alias derivation + token
resolution), `connectors.keboola.extractor.run()`'s per-connection alias
wiring, and `src.orchestrator._attach_remote_extensions`'s Keboola-specific
credential branch.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

# ── alias_for_connection ─────────────────────────────────────────────────


class TestAliasForConnection:
    def test_none_keeps_the_legacy_global_alias(self):
        from connectors.keboola.remote_attach import GLOBAL_ALIAS, alias_for_connection

        assert alias_for_connection(None) == GLOBAL_ALIAS == "kbc"

    def test_empty_string_also_reads_as_global(self):
        from connectors.keboola.remote_attach import GLOBAL_ALIAS, alias_for_connection

        assert alias_for_connection("") == GLOBAL_ALIAS

    def test_a_named_connection_gets_a_deterministic_sanitized_alias(self):
        from connectors.keboola.remote_attach import alias_for_connection

        alias = alias_for_connection("3fa85f64-5717-4562-b3fc-2c963f66afa6")
        assert alias == "kbc_3fa85f64_5717_4562_b3fc_2c963f66afa6"
        # Deterministic — the same id always derives the same alias, so a
        # later re-ATTACH (a different process) resolves against the row a
        # previous extractor run wrote.
        assert alias == alias_for_connection("3fa85f64-5717-4562-b3fc-2c963f66afa6")

    def test_two_distinct_connections_never_collide(self):
        from connectors.keboola.remote_attach import alias_for_connection

        assert alias_for_connection("conn-a") != alias_for_connection("conn-b")

    def test_the_alias_is_always_a_safe_duckdb_identifier(self):
        """Interpolated bare (no quoting) into view SQL — must pass the same
        strict identifier shape the rest of the codebase enforces."""
        from connectors.keboola.remote_attach import alias_for_connection
        from src.identifier_validation import is_safe_identifier

        for connection_id in ("conn-a", "3fa85f64-5717-4562-b3fc-2c963f66afa6", "weird!!chars??", "a" * 200, "héllo"):
            assert is_safe_identifier(alias_for_connection(connection_id)), connection_id

    def test_a_degenerate_id_still_gets_a_stable_safe_alias(self):
        from connectors.keboola.remote_attach import alias_for_connection
        from src.identifier_validation import is_safe_identifier

        alias = alias_for_connection("é" * 100)
        assert is_safe_identifier(alias)
        assert alias == alias_for_connection("é" * 100)


# ── resolve_token_for_alias ───────────────────────────────────────────────


@pytest.fixture
def vault_env(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    yield


class TestResolveTokenForAlias:
    def test_no_connection_matches_the_alias_returns_empty(self, vault_env):
        from connectors.keboola.remote_attach import resolve_token_for_alias

        assert resolve_token_for_alias("kbc_nonexistent") == ""

    def test_the_connections_own_vault_slot_wins(self, vault_env):
        from connectors.keboola.remote_attach import alias_for_connection, resolve_token_for_alias
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-vault-token")

        alias = alias_for_connection("conn-a")
        assert resolve_token_for_alias(alias) == "conn-a-vault-token"

    def test_falls_back_to_the_rows_own_allowlisted_token_env(self, vault_env, monkeypatch):
        from connectors.keboola.remote_attach import alias_for_connection, resolve_token_for_alias
        from src.repositories import source_connections_repo

        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "env-token-for-conn-b")
        source_connections_repo().create(
            id="conn-b",
            name="Project B",
            source_type="keboola",
            config={"stack_url": "https://b.keboola.com"},
            token_env="KEBOOLA_STORAGE_TOKEN",
        )

        alias = alias_for_connection("conn-b")
        assert resolve_token_for_alias(alias) == "env-token-for-conn-b"

    def test_an_off_allowlist_token_env_is_refused(self, vault_env, monkeypatch):
        from connectors.keboola.remote_attach import alias_for_connection, resolve_token_for_alias
        from src.repositories import source_connections_repo

        monkeypatch.setenv("JWT_SECRET_KEY", "should-never-be-read-here")
        source_connections_repo().create(
            id="conn-c",
            name="Project C",
            source_type="keboola",
            config={"stack_url": "https://c.keboola.com"},
            token_env="JWT_SECRET_KEY",
        )

        alias = alias_for_connection("conn-c")
        assert resolve_token_for_alias(alias) == ""

    def test_never_falls_back_to_a_different_connections_token(self, vault_env):
        """The whole point of a per-connection alias: connection A's vault
        slot must never answer for connection B's alias."""
        from connectors.keboola.remote_attach import alias_for_connection, resolve_token_for_alias
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-vault-token")
        source_connections_repo().create(
            id="conn-b",
            name="Project B",
            source_type="keboola",
            config={"stack_url": "https://b.keboola.com"},
        )
        # conn-b has no vault secret and no token_env — unresolvable.

        assert resolve_token_for_alias(alias_for_connection("conn-b")) == ""


# ── run() writes a per-connection `_remote_attach` row + view SQL ────────


def _fake_attach_multi_alias(monkeypatch, tables_by_bucket):
    """Stub `_try_attach_extension` to ATTACH an in-memory catalog under
    WHATEVER alias it is called with — unlike the single-`kbc` fakes used
    elsewhere, this exercises the second, connection-scoped ATTACH
    `run()` now performs for a named connection's remote rows."""
    from connectors.keboola import extractor

    def fake(conn, url, token, alias=extractor._KBC_GLOBAL_ALIAS):
        attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        if alias in attached:
            return True
        conn.execute(f"ATTACH ':memory:' AS {alias}")
        for bucket, tables in tables_by_bucket.items():
            conn.execute(f'CREATE SCHEMA {alias}."{bucket}"')
            for table in tables:
                conn.execute(f'CREATE TABLE {alias}."{bucket}"."{table}" (id INTEGER)')
        return True

    monkeypatch.setattr(extractor, "_try_attach_extension", fake)


@pytest.fixture
def output_dir(tmp_path):
    d = tmp_path / "extracts" / "keboola"
    d.mkdir(parents=True)
    return str(d)


class TestRunWithNamedConnectionRemoteRow:
    def test_remote_attach_row_uses_the_connections_own_alias(self, output_dir, monkeypatch):
        from connectors.keboola.extractor import run
        from connectors.keboola.remote_attach import alias_for_connection

        _fake_attach_multi_alias(monkeypatch, {"in.c-a": ["orders"]})
        configs = [
            {
                "id": "conn_a_orders",
                "name": "conn_a_orders",
                "bucket": "in.c-a",
                "source_table": "orders",
                "query_mode": "remote",
                "connection_id": "conn-a",
            }
        ]

        result = run(output_dir, configs, "https://a.keboola.com", "token-a")

        assert result["tables_extracted"] == 1
        conn = duckdb.connect(str(Path(output_dir) / "extract.duckdb"), read_only=True)
        try:
            ra = conn.execute("SELECT alias, extension, url FROM _remote_attach").fetchone()
        finally:
            conn.close()
        expected_alias = alias_for_connection("conn-a")
        assert expected_alias != "kbc"
        assert ra[0] == expected_alias
        assert ra[1] == "keboola"
        assert ra[2] == "https://a.keboola.com"

    def test_two_connections_each_get_their_own_remote_attach_row(self, output_dir, monkeypatch):
        """Global project group runs fresh, named connection's group merges —
        both rows must survive in `_remote_attach`, never one clobbering the
        other the way a single shared `kbc` row used to."""
        from connectors.keboola.extractor import run
        from connectors.keboola.remote_attach import alias_for_connection

        _fake_attach_multi_alias(monkeypatch, {"in.c-global": ["events"], "in.c-a": ["orders"]})

        global_row = {
            "id": "global_events",
            "name": "global_events",
            "bucket": "in.c-global",
            "source_table": "events",
            "query_mode": "remote",
            "connection_id": None,
        }
        conn_a_row = {
            "id": "conn_a_orders",
            "name": "conn_a_orders",
            "bucket": "in.c-a",
            "source_table": "orders",
            "query_mode": "remote",
            "connection_id": "conn-a",
        }

        run(output_dir, [global_row], "https://global.example.com", "global-token", merge=False)
        run(output_dir, [conn_a_row], "https://a.keboola.com", "token-a", merge=True)

        conn = duckdb.connect(str(Path(output_dir) / "extract.duckdb"), read_only=True)
        try:
            rows = {r[0]: r for r in conn.execute("SELECT alias, url FROM _remote_attach").fetchall()}
        finally:
            conn.close()

        assert "kbc" in rows
        assert rows["kbc"][1] == "https://global.example.com"
        conn_a_alias = alias_for_connection("conn-a")
        assert conn_a_alias in rows
        assert rows[conn_a_alias][1] == "https://a.keboola.com"

    def test_a_merge_pass_after_a_stack_url_change_replaces_the_old_url(self, output_dir, monkeypatch):
        """Devin review on #2624/#2711 (BUG_..._0001): `_ensure_remote_attach_
        row` (the merge-mode path — every synchronous rebuild and every
        cadence-filtered pass) used to insert an alias's row only when none
        existed yet, so once a connection's row existed, repointing that
        connection's `stack_url` (a confirmed connection repoint, not a typo)
        was never reflected — every later merge kept replaying the OLD url."""
        from connectors.keboola.extractor import run
        from connectors.keboola.remote_attach import alias_for_connection

        _fake_attach_multi_alias(monkeypatch, {"in.c-a": ["orders"]})
        configs = [
            {
                "id": "conn_a_orders",
                "name": "conn_a_orders",
                "bucket": "in.c-a",
                "source_table": "orders",
                "query_mode": "remote",
                "connection_id": "conn-a",
            }
        ]

        # First pass: fresh, establishes the row at the OLD url.
        run(output_dir, configs, "https://old.keboola.com", "token-a", merge=False)
        # Second pass: merge mode, same connection, NEW url (a repoint).
        run(output_dir, configs, "https://new.keboola.com", "token-a-2", merge=True)

        conn = duckdb.connect(str(Path(output_dir) / "extract.duckdb"), read_only=True)
        try:
            rows = conn.execute(
                "SELECT alias, url FROM _remote_attach WHERE alias = ?", [alias_for_connection("conn-a")]
            ).fetchall()
        finally:
            conn.close()

        assert len(rows) == 1, "a repoint must replace the row, never duplicate it"
        assert rows[0][1] == "https://new.keboola.com", "a merge pass kept replaying the stale pre-repoint url"


# ── orchestrator._attach_remote_extensions Keboola credential branch ─────


@pytest.fixture
def orch_env(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    yield tmp_path


class TestOrchestratorKeboolaRemoteAttachCredential:
    def test_named_connection_alias_resolves_via_its_own_vault_slot(self, orch_env, monkeypatch):
        from connectors.keboola.remote_attach import alias_for_connection
        from src.orchestrator import SyncOrchestrator
        from src.repositories import connection_secrets_repo, source_connections_repo

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-vault-token")

        alias = alias_for_connection("conn-a")

        # A global env token that must NEVER be used for this named-connection
        # alias — the whole point of the fix.
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "global-should-not-be-used")

        # Drive the real method against a minimal in-memory extract carrying
        # one `_remote_attach` row and a registry gate that allows it, then
        # assert on the resolver it actually called via a spy.
        import connectors.keboola.remote_attach as remote_attach_mod

        calls = []
        original = remote_attach_mod.resolve_token_for_alias

        def spy(a):
            calls.append(a)
            return original(a)

        monkeypatch.setattr(remote_attach_mod, "resolve_token_for_alias", spy)

        conn = duckdb.connect(":memory:")
        try:
            conn.execute("ATTACH ':memory:' AS srcdb")
            conn.execute(
                "CREATE TABLE srcdb._remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)"
            )
            conn.execute(
                "INSERT INTO srcdb._remote_attach VALUES (?, 'keboola', ?, 'KEBOOLA_STORAGE_TOKEN')",
                [alias, "https://a.keboola.com"],
            )

            class _AllowAllGate:
                def allows(self, source_name):
                    return True

            orch = SyncOrchestrator()
            orch._attach_remote_extensions(conn, "srcdb", gate=_AllowAllGate())
        finally:
            conn.close()

        assert calls == [alias], "orchestrator must resolve this alias via the Keboola-specific resolver"

    def test_the_legacy_global_alias_never_calls_the_connection_scoped_resolver(self, orch_env, monkeypatch):
        """`kbc` keeps resolving through the generic env/vault resolver,
        unchanged — it never reaches `resolve_token_for_alias`."""
        import connectors.keboola.remote_attach as remote_attach_mod
        from src.orchestrator import SyncOrchestrator

        calls = []
        monkeypatch.setattr(
            remote_attach_mod,
            "resolve_token_for_alias",
            lambda a: calls.append(a) or "should-not-be-used",
        )
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "global-env-token")

        conn = duckdb.connect(":memory:")
        try:
            conn.execute("ATTACH ':memory:' AS srcdb")
            conn.execute(
                "CREATE TABLE srcdb._remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)"
            )
            conn.execute(
                "INSERT INTO srcdb._remote_attach VALUES ('kbc', 'keboola', 'https://global.example.com', "
                "'KEBOOLA_STORAGE_TOKEN')"
            )

            class _AllowAllGate:
                def allows(self, source_name):
                    return True

            orch = SyncOrchestrator()
            orch._attach_remote_extensions(conn, "srcdb", gate=_AllowAllGate())
        finally:
            conn.close()

        assert calls == [], "the global `kbc` alias must never reach the connection-scoped resolver"

    def test_an_unresolved_named_alias_never_falls_back_to_the_global_token(self, orch_env, monkeypatch):
        """Devin review on #2624/#2711 (SEC_..._0001 + BUG_..._0001, CWE-668):
        before this fix, a named alias whose connection-scoped resolution
        failed fell through to the SAME generic resolver the global `kbc`
        alias uses — and since every Keboola `_remote_attach` row carries
        the identical literal `token_env`, that fallback always found the
        GLOBAL project's token and ATTACHed the NAMED project's URL with it.
        No connection is registered here at all, so `resolve_token_for_alias`
        is guaranteed to return "" — this must skip the ATTACH, not succeed
        with the wrong credential."""
        import connectors.keboola.remote_attach as remote_attach_mod
        import src.orchestrator as orchestrator_mod
        from src.orchestrator import SyncOrchestrator

        generic_calls = []
        monkeypatch.setattr(
            orchestrator_mod,
            "resolve_remote_attach_token",
            lambda token_env: generic_calls.append(token_env) or "GLOBAL-TOKEN-MUST-NOT-BE-USED",
        )
        # A global token IS available in the environment — proving the skip
        # is not merely "nothing to fall back to".
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "GLOBAL-TOKEN-MUST-NOT-BE-USED")

        alias = "kbc_conn_unregistered"
        assert remote_attach_mod.resolve_token_for_alias(alias) == ""

        conn = duckdb.connect(":memory:")
        try:
            conn.execute("ATTACH ':memory:' AS srcdb")
            conn.execute(
                "CREATE TABLE srcdb._remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)"
            )
            conn.execute(
                "INSERT INTO srcdb._remote_attach VALUES (?, 'keboola', ?, 'KEBOOLA_STORAGE_TOKEN')",
                [alias, "https://unregistered.keboola.com"],
            )

            class _AllowAllGate:
                def allows(self, source_name):
                    return True

            orch = SyncOrchestrator()
            orch._attach_remote_extensions(conn, "srcdb", gate=_AllowAllGate())

            attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        finally:
            conn.close()

        assert generic_calls == [], "an unresolved named alias must never reach the generic (global) resolver"
        assert alias not in attached, "the ATTACH must be skipped, never sent with the wrong (global) credential"


# ── src.db._reattach_remote_extensions (query path) — same fix, other site ─
#
# Devin review on #2624/#2711 (BUG_..._0001): the rebuild path above and this
# read-only query path independently replay `_remote_attach`, and only the
# rebuild path originally knew to resolve a named Keboola alias through its
# connection vault — this path (which EVERY read-only connection open runs,
# including the long-lived DuckLake reader) still called the generic
# resolver, which cannot see a connection-scoped vault slot at all.


def _make_keboola_extract(path: Path, alias: str, url: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    c = duckdb.connect(str(path))
    c.execute("CREATE TABLE _remote_attach (alias VARCHAR, extension VARCHAR, url VARCHAR, token_env VARCHAR)")
    c.execute(
        "INSERT INTO _remote_attach VALUES (?, 'keboola', ?, 'KEBOOLA_STORAGE_TOKEN')",
        [alias, url],
    )
    c.close()


@pytest.fixture(scope="module")
def installed_keboola_extension():
    conn = duckdb.connect()
    try:
        conn.execute("INSTALL keboola FROM community")
    except duckdb.Error as e:
        pytest.skip(f"the keboola DuckDB extension cannot be installed here: {e}")
    finally:
        conn.close()


@pytest.mark.usefixtures("installed_keboola_extension")
class TestQueryPathKeboolaRemoteAttachCredential:
    def test_named_connection_alias_resolves_via_its_own_vault_slot(self, orch_env, monkeypatch, tmp_path):
        from src.db import _reattach_remote_extensions
        from src.repositories import connection_secrets_repo, source_connections_repo
        from tests._remote_attach_gate_util import allow_every_remote_source

        allow_every_remote_source(monkeypatch)

        source_connections_repo().create(
            id="conn-a",
            name="Project A",
            source_type="keboola",
            config={"stack_url": "https://a.keboola.com"},
        )
        connection_secrets_repo().upsert("conn-a", "conn-a-vault-token")

        from connectors.keboola.remote_attach import alias_for_connection

        alias = alias_for_connection("conn-a")

        extracts_dir = tmp_path / "extracts"
        _make_keboola_extract(extracts_dir / "keboola" / "extract.duckdb", alias, "https://a.keboola.com")

        # A global env token that must NEVER be used for this named-connection
        # alias — the whole point of the fix.
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "global-should-not-be-used")

        import connectors.keboola.remote_attach as remote_attach_mod

        calls = []
        original = remote_attach_mod.resolve_token_for_alias

        def spy(a):
            calls.append(a)
            return original(a)

        monkeypatch.setattr(remote_attach_mod, "resolve_token_for_alias", spy)

        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts_dir / 'keboola' / 'extract.duckdb'}' AS keboola (READ_ONLY)")
        try:
            _reattach_remote_extensions(conn, extracts_dir)
        finally:
            conn.close()

        assert calls == [alias], "the query path must resolve this alias via the Keboola-specific resolver too"

    def test_an_unresolved_named_alias_never_falls_back_to_the_global_token(self, orch_env, monkeypatch, tmp_path):
        """Mirrors the rebuild-path test of the same name — this is the
        read-only query path Devin's BUG finding named explicitly as still
        vulnerable to the CWE-668 fallback before this fix."""
        from src.db import _reattach_remote_extensions
        from tests._remote_attach_gate_util import allow_every_remote_source

        allow_every_remote_source(monkeypatch)

        alias = "kbc_conn_unregistered"
        extracts_dir = tmp_path / "extracts"
        _make_keboola_extract(extracts_dir / "keboola" / "extract.duckdb", alias, "https://unregistered.keboola.com")

        # `src.db._reattach_remote_extensions` imports `resolve_remote_
        # attach_token` LOCALLY (inside the function, unlike orchestrator.py's
        # module-level import), so the patch target is the source module.
        import src.orchestrator_security as security_mod

        generic_calls = []
        monkeypatch.setattr(
            security_mod,
            "resolve_remote_attach_token",
            lambda token_env: generic_calls.append(token_env) or "GLOBAL-TOKEN-MUST-NOT-BE-USED",
        )
        monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "GLOBAL-TOKEN-MUST-NOT-BE-USED")

        conn = duckdb.connect()
        conn.execute(f"ATTACH '{extracts_dir / 'keboola' / 'extract.duckdb'}' AS keboola (READ_ONLY)")
        try:
            _reattach_remote_extensions(conn, extracts_dir)
            attached = {r[0] for r in conn.execute("SELECT database_name FROM duckdb_databases()").fetchall()}
        finally:
            conn.close()

        assert generic_calls == [], "an unresolved named alias must never reach the generic (global) resolver"
        assert alias not in attached, "the ATTACH must be skipped, never sent with the wrong (global) credential"
