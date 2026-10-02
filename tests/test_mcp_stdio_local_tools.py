"""The stdio MCP server's local tools: snapshots, disk info, bundled skills,
and ``query(scope=...)`` (multi-client Codex support, decision B)."""

from __future__ import annotations

import duckdb
import pyarrow as pa
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from cli.mcp import server as S


def _make_workspace(tmp_path, monkeypatch):
    """A workspace whose local DuckDB holds one synced table, ``local_table``."""
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
    db = tmp_path / "user" / "duckdb" / "analytics.duckdb"
    db.parent.mkdir(parents=True)
    conn = duckdb.connect(str(db))
    conn.execute("CREATE TABLE local_table AS SELECT * FROM range(5) t(n)")
    conn.close()
    return tmp_path


@pytest.fixture
def workspace_with_local_table(tmp_path, monkeypatch):
    return _make_workspace(tmp_path, monkeypatch)


@pytest.fixture
def workspace_with_remote_table(tmp_path, monkeypatch):
    """Same workspace; the server side of ``web_sessions`` is faked."""
    ws = _make_workspace(tmp_path, monkeypatch)
    table = pa.table({"d": ["2026-01-02", "2026-01-03"], "c": [1, 2]})
    seen: dict = {}

    def fake_json(path, payload, **_kw):
        seen["estimate"] = (path, payload)
        return {"estimated_scan_bytes": 4096, "estimated_result_rows": 2, "estimated_result_bytes": 64}

    def fake_arrow(path, payload, **_kw):
        seen["scan"] = (path, payload)
        return table, {}

    monkeypatch.setattr("cli.v2_client.api_post_json", fake_json)
    monkeypatch.setattr("cli.v2_client.api_post_arrow_with_headers", fake_arrow)
    return ws


def test_snapshot_estimate_then_create_then_list_then_drop(workspace_with_remote_table):
    kw = {"select": ["d", "c"], "where": "d >= DATE '2026-01-01'"}
    est = S.snapshot_create("web_sessions", estimate=True, **kw)
    assert est["estimated_scan_bytes"] > 0 and est["created"] is False
    assert S.snapshot_list()["snapshots"] == []

    res = S.snapshot_create("web_sessions", as_name="cz_recent", **kw)
    assert res["created"] is True and res["name"] == "cz_recent" and res["rows"] == 2
    assert [s["name"] for s in S.snapshot_list()["snapshots"]] == ["cz_recent"]

    got = S.query_local("SELECT SUM(c) AS s FROM cz_recent")
    assert got["rows"] == [[3]]

    assert S.snapshot_drop("cz_recent") == {"name": "cz_recent", "dropped": True}
    assert S.snapshot_list()["snapshots"] == []
    assert S.snapshot_drop("cz_recent")["dropped"] is False


def test_snapshot_create_refuses_to_overwrite_and_says_what_to_do(workspace_with_remote_table):
    S.snapshot_create("web_sessions", select=["d"], where="1=1", as_name="dup")
    with pytest.raises(ValueError) as exc:
        S.snapshot_create("web_sessions", select=["d"], where="1=1", as_name="dup")
    assert "already exists" in str(exc.value) and "snapshot_drop" in str(exc.value)


def test_snapshot_create_rejects_an_unsafe_name(workspace_with_remote_table):
    with pytest.raises(ValueError, match="not a safe identifier"):
        S.snapshot_create("web_sessions", select=["d"], where="1=1", as_name='x"; DROP VIEW y; --')


def test_snapshot_create_warns_about_an_unbounded_select_star(workspace_with_remote_table):
    res = S.snapshot_create("web_sessions", as_name="wide")
    assert any("SELECT *" in w for w in res["warnings"])


def test_snapshot_tools_fail_clean_without_a_workspace(tmp_path, monkeypatch):
    monkeypatch.delenv("AGNES_LOCAL_DIR", raising=False)
    monkeypatch.setattr("cli.lib.workspace_resolve.resolve_data_workspace", lambda: None)
    for call in (S.snapshot_list, S.disk_info, lambda: S.snapshot_drop("x"), lambda: S.snapshot_create("t")):
        with pytest.raises(FileNotFoundError, match="No Agnes workspace found"):
            call()


def test_query_auto_scope_runs_locally_then_falls_back_to_server(workspace_with_local_table, monkeypatch):
    calls: list[str] = []

    def fake_post(sql, **kw):
        calls.append(sql)
        return {"rows": [{"n": 1}], "columns": ["n"]}

    monkeypatch.setattr(S, "_post_query", fake_post)

    local = S.query("SELECT COUNT(*) AS n FROM local_table", scope="auto")
    assert local["scope"] == "local" and local["rows"] == [[5]] and "note" not in local
    assert calls == []

    remote = S.query("SELECT COUNT(*) AS n FROM not_local", scope="auto")
    assert remote["scope"] == "server"
    assert remote["note"] == "[scope] 'not_local' not found locally — running server-side"
    assert calls == ["SELECT COUNT(*) AS n FROM not_local"]


def test_query_auto_scope_without_local_data_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
    monkeypatch.setattr(S, "_post_query", lambda sql, **kw: {"rows": [], "columns": []})
    res = S.query("SELECT 1", scope="auto")
    assert res["scope"] == "server" and res["note"].startswith("[scope] no local data yet")


def test_query_explicit_scopes(workspace_with_local_table, monkeypatch):
    monkeypatch.setattr(S, "_post_query", lambda sql, **kw: {"rows": [], "columns": []})
    assert S.query("SELECT 1 AS x", scope="server") == {"rows": [], "columns": [], "scope": "server"}
    assert S.query("SELECT 1 AS x", scope="local")["scope"] == "local"
    with pytest.raises(ValueError, match="`query` tool|snapshot_create"):
        S.query("SELECT * FROM nope", scope="local")
    with pytest.raises(ValueError, match="scope must be"):
        S.query("SELECT 1", scope="everywhere")


def test_a_real_local_error_does_not_fall_back(workspace_with_local_table, monkeypatch):
    monkeypatch.setattr(S, "_post_query", lambda *a, **k: pytest.fail("a syntax error must not reach the server"))
    with pytest.raises(Exception):
        S.query("SELEKT 1", scope="auto")


def test_the_cli_and_the_tool_share_one_scope_rule():
    """Both surfaces resolve the fallback through cli/lib/query_scope.py."""
    from cli.commands import query as cli_query
    from cli.lib import query_scope

    assert cli_query._LocalTableMiss is query_scope.LocalTableMiss
    assert cli_query._LocalDbMissing is query_scope.LocalDbMissing
    assert S.LocalTableMiss is query_scope.LocalTableMiss


def test_disk_info_and_skills_show(workspace_with_local_table):
    info = S.disk_info()
    assert info["used_bytes"] >= 0 and info["snapshot_count"] == 0 and info["free_bytes"] > 0
    assert "Discovery first" in S.skills_show("agnes-data-querying")["text"]


@pytest.mark.parametrize("bad", ["../../etc/passwd", "..", "a/b", "A", "", "x.md", "nope-not-a-skill"])
def test_skills_show_rejects_traversal_and_unknown_names(bad):
    with pytest.raises(ValueError):
        S.skills_show(bad)


def test_the_new_read_only_tools_are_in_the_chat_approval_allowlist():
    from app.chat.runner import _READ_ONLY_AGNES_MCP_TOOLS

    assert {"snapshot_list", "disk_info", "skills_show"} <= _READ_ONLY_AGNES_MCP_TOOLS
    assert not {"snapshot_create", "snapshot_drop"} & _READ_ONLY_AGNES_MCP_TOOLS


def test_mcp_surface_hints_name_the_snapshot_tool():
    from cli.query_hints import policied_table_snapshot_hint, remote_table_hint

    assert "snapshot_create" in policied_table_snapshot_hint("t", surface="mcp")
    assert "snapshot_create" in remote_table_hint("t", surface="mcp")
    assert "agnes snapshot" not in policied_table_snapshot_hint("t", surface="mcp")
