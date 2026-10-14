"""Tests for `agnes query --scope auto|local|server` and the shared
`cli.query_hints` helper (local→server fallback for `--scope auto`).
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from cli.query_hints import (
    column_not_found_hint,
    missing_table,
    policied_table_snapshot_hint,
    remote_table_hint,
    unregistered_table_hint,
)
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path / "local"))
    (tmp_path / "config").mkdir()
    (tmp_path / "local").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


class TestMissingTableHelper:
    def test_missing_table_matches_duckdb_catalog_error(self):
        assert missing_table("Table with name unit_economics does not exist") == "unit_economics"

    def test_missing_table_no_match_on_syntax_error(self):
        assert missing_table("Parser Error: syntax error at or near ...") is None

    def test_remote_table_hint_cli_surface(self):
        hint = remote_table_hint("unit_economics", surface="cli")
        assert "agnes query --remote" in hint
        assert "agnes catalog" in hint
        assert "agnes schema" in hint

    def test_remote_table_hint_mcp_surface(self):
        hint = remote_table_hint("unit_economics", surface="mcp")
        assert "query" in hint
        assert "agnes query --remote" not in hint

    def test_policied_table_snapshot_hint_cli_surface(self):
        hint = policied_table_snapshot_hint("orders", surface="cli")
        assert "orders" in hint
        assert "server_only" in hint
        assert "agnes snapshot create orders" in hint

    def test_policied_table_snapshot_hint_mcp_surface(self):
        hint = policied_table_snapshot_hint("orders", surface="mcp")
        assert "orders" in hint
        assert "server_only" in hint
        assert "agnes snapshot create" not in hint

    def test_policied_table_snapshot_hint_drops_policy_claim_when_unpolicied(self):
        """Devin review (PR #2519): `server_only` alone does not mean a
        policy is attached — the hint must not tell an analyst their
        `snapshot create` fetch is "policy-applied" for a table with no
        policy to apply."""
        hint = policied_table_snapshot_hint("orders", surface="cli", policied=False)
        assert "policy-applied" not in hint
        assert "agnes snapshot create orders" in hint

        mcp_hint = policied_table_snapshot_hint("orders", surface="mcp", policied=False)
        assert "policy-applied" not in mcp_hint

    def test_policied_table_snapshot_hint_default_keeps_policy_claim(self):
        """Backward-compatible default: an existing caller that doesn't pass
        `policied` keeps the original "policy-applied" wording."""
        hint = policied_table_snapshot_hint("orders", surface="cli")
        assert "policy-applied" in hint


class TestColumnAndUnregisteredTableHintsReExported:
    """`column_not_found_hint`/`unregistered_table_hint` are defined once in
    `src.query_error_hints` (importable from both `app/api/query.py` and this
    CLI-only wheel), and re-exported here so `cli.query_hints` stays the one
    place CLI/stdio-MCP code reaches for a query "not found" hint."""

    def test_column_not_found_hint_is_reachable_from_cli_query_hints(self):
        hint = column_not_found_hint(
            'Binder Error: Table "s" does not have a column named "X"',
            "SELECT s.X FROM orders s",
        )
        assert hint is not None
        assert "orders" in hint
        assert "schema orders" in hint

    def test_unregistered_table_hint_is_reachable_from_cli_query_hints(self):
        hint = unregistered_table_hint("Catalog Error: Table with name typo_table does not exist!")
        assert hint is not None
        assert "catalog" in hint


class TestScopeAutoFallback:
    def test_auto_falls_back_to_remote_when_no_local_db(self, tmp_config):
        """`--scope auto` (the default) with no local DuckDB yet prints a
        one-line note and runs the query server-side."""
        payload = {"columns": ["id"], "rows": [[1]], "truncated": False}
        with patch("cli.client.api_post", return_value=_resp(200, payload)) as mock_post:
            result = runner.invoke(app, ["query", "SELECT 1 AS id"])
        assert result.exit_code == 0
        assert "[scope] no local data yet" in result.output
        assert "running server-side" in result.output
        assert mock_post.call_args.kwargs["json"]["sql"] == "SELECT 1 AS id"

    def test_auto_falls_back_to_remote_on_local_table_miss(self, tmp_config):
        """A local DB exists but doesn't have the queried table — `--scope
        auto` falls back to server-side instead of failing."""
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        duckdb.connect(str(db_dir / "analytics.duckdb")).close()

        payload = {"columns": ["x"], "rows": [[1]], "truncated": False}
        with patch("cli.client.api_post", return_value=_resp(200, payload)) as mock_post:
            result = runner.invoke(app, ["query", "SELECT * FROM unit_economics"])
        assert result.exit_code == 0
        assert "'unit_economics' not found locally" in result.output
        assert "running server-side" in result.output
        assert mock_post.call_args.kwargs["json"]["sql"] == "SELECT * FROM unit_economics"

    def test_auto_does_not_fall_back_on_local_success(self, tmp_config):
        """When the local query succeeds, `--scope auto` behaves exactly
        like a plain local query — no server call, no [scope] note."""
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        conn = duckdb.connect(str(db_dir / "analytics.duckdb"))
        conn.execute("CREATE TABLE nums (n INTEGER)")
        conn.execute("INSERT INTO nums VALUES (1), (2), (3)")
        conn.close()

        with patch("cli.client.api_post") as mock_post:
            result = runner.invoke(app, ["query", "SELECT SUM(n) AS total FROM nums", "--format", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data[0]["total"] == 6
        mock_post.assert_not_called()
        assert "[scope]" not in result.output

    def test_auto_does_not_fall_back_on_non_table_miss_error(self, tmp_config):
        """A non-missing-table local failure (syntax error) fails exactly
        like `--scope local` — no fallback to the server."""
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        duckdb.connect(str(db_dir / "analytics.duckdb")).close()

        with patch("cli.client.api_post") as mock_post:
            result = runner.invoke(app, ["query", "SELECT * FROM"])
        assert result.exit_code == 1
        assert "Query error" in result.output
        mock_post.assert_not_called()


class TestScopeLocalNoFallback:
    def test_scope_local_keeps_existing_hint_no_fallback(self, tmp_config):
        """`--scope local` preserves today's behavior exactly: error + hint,
        no server-side fallback."""
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        duckdb.connect(str(db_dir / "analytics.duckdb")).close()

        with patch("cli.client.api_post") as mock_post:
            result = runner.invoke(app, ["query", "DESCRIBE unit_economics", "--scope", "local"])
        assert result.exit_code == 1
        assert "Query error" in result.output
        assert "Table with name unit_economics does not exist" in result.output
        assert "query_mode='remote'" in result.output
        assert "agnes query --remote" in result.output
        mock_post.assert_not_called()

    def test_local_flag_shorthand_behaves_like_scope_local(self, tmp_config):
        """`--local` is shorthand for `--scope local`: no fallback."""
        result = runner.invoke(app, ["query", "SELECT 1", "--local"])
        assert result.exit_code == 1
        out = result.output.lower()
        assert "--remote" in out
        assert "agnes pull" in out


class TestScopeConflicts:
    def test_remote_and_local_conflict(self):
        result = runner.invoke(app, ["query", "SELECT 1", "--remote", "--local"])
        assert result.exit_code == 1
        assert "mutually exclusive" in result.output

    def test_remote_and_explicit_scope_local_conflict(self):
        result = runner.invoke(app, ["query", "SELECT 1", "--remote", "--scope", "local"])
        assert result.exit_code == 1
        assert "mutually exclusive" in result.output

    def test_local_and_explicit_scope_server_conflict(self):
        result = runner.invoke(app, ["query", "SELECT 1", "--local", "--scope", "server"])
        assert result.exit_code == 1
        assert "mutually exclusive" in result.output

    def test_invalid_scope_value_rejected(self):
        result = runner.invoke(app, ["query", "SELECT 1", "--scope", "bogus"])
        assert result.exit_code == 1
        assert "--scope" in result.output

    def test_remote_flag_still_forces_server_scope(self):
        """`--remote` alone (no explicit --scope) still routes to the
        server, unaffected by the new default scope=auto."""
        payload = {"columns": ["id"], "rows": [[1]], "truncated": False}
        with patch("cli.client.api_post", return_value=_resp(200, payload)) as mock_post:
            result = runner.invoke(app, ["query", "SELECT 1 AS id", "--remote"])
        assert result.exit_code == 0
        mock_post.assert_called_once()


class TestProfileMismatchNeverFallsBack:
    @pytest.fixture
    def foreign_ws(self, tmp_config, monkeypatch):
        from cli import profile

        cfg = tmp_config / "config"
        (cfg / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
        (cfg / "profiles" / "acme").mkdir(parents=True)
        (cfg / "profiles" / "acme" / "config.yaml").write_text(
            "server: https://agnes.acme.example.com\n", encoding="utf-8"
        )
        ws = tmp_config / "local"
        (ws / ".claude").mkdir(parents=True, exist_ok=True)
        (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
        profile.bind_workspace(ws, "acme", "https://agnes.acme.example.com")
        plain = tmp_config / "plain"
        plain.mkdir()
        monkeypatch.chdir(plain)
        for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER"):
            monkeypatch.delenv(name, raising=False)
        profile.set_explicit_profile(None)
        yield ws
        profile.set_explicit_profile(None)

    @pytest.mark.parametrize("args", [["query", "select 1"], ["query", "--scope", "local", "select 1"]])
    def test_query_refuses(self, foreign_ws, args):
        with patch("cli.client.api_post", side_effect=AssertionError("must not run server-side")):
            result = runner.invoke(app, args)
        assert result.exit_code == 2, result.output
        assert "bound to CLI profile 'acme'" in result.output
        assert 'agnes --profile default query --remote "<SQL>"' in result.output
        assert "agnes --profile acme <command>" in result.output
        assert "select 1" not in result.output

    def test_remote_is_unaffected(self, foreign_ws):
        payload = {"columns": ["id"], "rows": [[1]], "truncated": False}
        with patch("cli.client.api_post", return_value=_resp(200, payload)):
            result = runner.invoke(app, ["query", "--remote", "select 1"])
        assert result.exit_code == 0, result.output

    def test_explore_refuses(self, foreign_ws):
        with patch("cli.client.api_get", side_effect=AssertionError("must not run server-side")):
            result = runner.invoke(app, ["explore", "orders"])
        assert result.exit_code == 2, result.output
        assert "bound to CLI profile 'acme'" in result.output
        assert "agnes --profile default explore --remote" in result.output


class TestDryRun:
    _REPORT = {
        "dry_run": True,
        "engine": "bigquery",
        "estimated_bytes": 1024 * 1024,
        "scan_cap_bytes": 5 * 1024**3,
        "would_exceed_scan_cap": False,
        "rewritten_sql": "SELECT order_id FROM `prj.finance.ue`",
        "rewritten_sql_withheld": None,
    }

    @pytest.fixture
    def server_accepts_dry_run(self):
        with patch("cli.lib.query_dry_run.server_supports_query_dry_run", return_value=True):
            yield

    def test_server_dry_run_prints_engine_estimate_cap_and_rewritten_sql(self, server_accepts_dry_run):
        with patch("cli.client.api_post", return_value=_resp(200, self._REPORT)) as mock_post:
            result = runner.invoke(app, ["query", "--scope", "server", "--dry-run", "SELECT order_id FROM ue"])
        assert result.exit_code == 0, result.output
        assert mock_post.call_args.kwargs["json"] == {"sql": "SELECT order_id FROM ue", "dry_run": True}
        assert "BigQuery" in result.output
        assert "1.0 MB" in result.output
        assert "within it" in result.output
        assert "`prj.finance.ue`" in result.output

    def test_a_local_dry_run_never_binds_the_statement_and_never_calls_the_server(self, tmp_config):
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        conn = duckdb.connect(str(db_dir / "analytics.duckdb"))
        conn.execute("CREATE TABLE nums (n INTEGER)")
        conn.close()
        unreadable = tmp_config / "no-such-dir" / "unreadable.csv"

        with patch("cli.client.api_post") as mock_post:
            result = runner.invoke(app, ["query", "--dry-run", "--json", f"SELECT * FROM read_csv('{unreadable}')"])
        assert result.exit_code == 0, result.output
        report = json.loads(result.output)
        assert report["scope"] == "local"
        assert report["engine"] == "duckdb"
        assert report["check_note"]
        mock_post.assert_not_called()

    def test_an_auto_dry_run_of_a_table_that_is_not_local_asks_the_server(self, tmp_config, server_accepts_dry_run):
        import duckdb

        db_dir = tmp_config / "local" / "user" / "duckdb"
        db_dir.mkdir(parents=True)
        conn = duckdb.connect(str(db_dir / "analytics.duckdb"))
        conn.execute("CREATE TABLE nums (n INTEGER)")
        conn.close()

        local_sql = [
            "WITH c AS (SELECT n FROM nums) SELECT * FROM c",
            "SELECT n FROM main.nums",
            "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 3) SELECT * FROM r",
        ]
        remote_sql = ["SELECT order_id FROM ue JOIN nums ON true", "WITH ue AS (SELECT * FROM ue) SELECT * FROM ue"]
        with patch("cli.client.api_post", return_value=_resp(200, self._REPORT)) as mock_post:
            local = [runner.invoke(app, ["query", "--dry-run", "--json", sql]) for sql in local_sql]
            remote = [runner.invoke(app, ["query", "--dry-run", "--json", sql]) for sql in remote_sql]

        assert [json.loads(r.output)["scope"] for r in local] == ["local", "local", "local"]
        assert [json.loads(r.stdout)["engine"] for r in remote] == ["bigquery", "bigquery"]
        assert all("'ue' not found locally" in r.stderr for r in remote)
        assert mock_post.call_count == 2

    def test_a_cached_capability_never_lets_a_dry_run_reach_a_server_that_lacks_it(self):
        older_server = MagicMock()
        older_server.headers = {"X-Agnes-Accepts": "session-gzip"}
        for health in ({"return_value": older_server}, {"side_effect": OSError("unreachable")}):
            with (
                patch("cli.lib.server_features.cached_server_features", return_value={"query-dry-run"}),
                patch("cli.lib.server_features.api_get", **health),
                patch("cli.client.api_post") as mock_post,
            ):
                result = runner.invoke(app, ["query", "--scope", "server", "--dry-run", "SELECT 1"])
            assert result.exit_code == 1
            mock_post.assert_not_called()
