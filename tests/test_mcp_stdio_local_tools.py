from __future__ import annotations

import duckdb
import pyarrow as pa
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from cli.mcp import server as S


def _make_workspace(tmp_path, monkeypatch):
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


def test_a_failed_overwrite_keeps_the_previous_snapshot(workspace_with_remote_table, monkeypatch):
    import pyarrow.parquet as pq

    S.snapshot_create("web_sessions", select=["d", "c"], where="1=1", as_name="keep")
    parquet = workspace_with_remote_table / "user" / "snapshots" / "keep.parquet"
    before = parquet.read_bytes()
    real_write = pq.write_table

    def half_write(table, where, **kw):
        real_write(table, where, **kw)
        with open(where, "r+b") as handle:
            handle.truncate(8)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pq, "write_table", half_write)
    from cli import v2_client
    from cli.lib.snapshot import create_snapshot_core

    with pytest.raises(OSError):
        create_snapshot_core(
            table_id="web_sessions",
            workspace=workspace_with_remote_table,
            emit=lambda text, err: None,
            post_json=v2_client.api_post_json,
            post_arrow=v2_client.api_post_arrow_with_headers,
            select=["d"],
            where="1=1",
            as_name="keep",
            force=True,
        )
    assert parquet.read_bytes() == before
    assert [p.name for p in parquet.parent.iterdir() if p.name.startswith("keep.parquet.")] == []
    assert S.query_local("SELECT SUM(c) AS s FROM keep")["rows"] == [[3]]


@pytest.mark.parametrize("name", ["../outside", "..", "a/b", "/etc/x", "x.parquet", ""])
def test_snapshot_drop_never_leaves_the_snapshot_directory(workspace_with_remote_table, name):
    snap_dir = workspace_with_remote_table / "user" / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    outside = snap_dir.parent
    (outside / "outside.parquet").write_bytes(b"keep me")
    (outside / "outside.meta.json").write_text(
        '{"name": "outside", "table_id": "t", "select": null, "where": null, "limit": null, "order_by": null,'
        ' "fetched_at": "2026-01-01T00:00:00+00:00", "effective_as_of": "2026-01-01T00:00:00+00:00",'
        ' "rows": 1, "bytes_local": 7, "estimated_scan_bytes_at_fetch": 0, "result_hash_md5": "x"}'
    )
    assert S.snapshot_drop(name)["dropped"] is False
    assert (outside / "outside.parquet").read_bytes() == b"keep me"
    assert (outside / "outside.meta.json").exists()


def test_snapshot_create_warns_about_an_unbounded_select_star(workspace_with_remote_table):
    res = S.snapshot_create("web_sessions", as_name="wide")
    assert any("SELECT *" in w for w in res["warnings"])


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
    with pytest.raises(duckdb.ParserException):
        S.query("SELEKT 1", scope="auto")


def test_the_cli_and_the_tool_share_one_scope_rule():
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


def test_artifacts_are_published_from_a_file_in_the_sandbox(tmp_path, monkeypatch):
    sent: list[tuple[str, dict]] = []

    def fake_post(path, payload, **_kw):
        sent.append((path, payload))
        return {"id": "a1", "url": "https://x/a1"}

    monkeypatch.setattr(S, "api_post_json", fake_post)
    page = tmp_path / "report.html"
    page.write_text("<h1>Audit</h1>" + "x" * 2_000_000, encoding="utf-8")

    created = S.artifact_create_from_file("Audit", html_path=str(page), keywords="a, b", visibility="instance")
    assert created["id"] == "a1"
    path, body = sent[0]
    assert path == "/api/artifacts" and body["title"] == "Audit" and len(body["html"]) > 2_000_000
    assert body["keywords"] == ["a", "b"] and body["visibility"] == "instance"

    S.artifact_update_from_file("a1", 3, html_path=str(page), note="daily")
    path, body = sent[1]
    assert path == "/api/artifacts/a1/versions"
    assert body["base_version"] == 3 and body["require_head"] is True and body["note"] == "daily"

    with pytest.raises(ValueError, match="not found"):
        S.artifact_create_from_file("Audit", html_path=str(tmp_path / "missing.html"))
    with pytest.raises(ValueError, match="exactly one"):
        S.artifact_update_from_file("a1", 3)
    assert len(sent) == 2
