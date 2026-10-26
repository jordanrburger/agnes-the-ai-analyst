"""Tests for `agnes snapshot create`."""

from tests._cli import CliRunner

# CI-safety: Typer/rich emits ANSI escapes in --help output. Strip before asserts.
_ANSI_RE = __import__("re").compile(r"\x1b\[[0-9;]*m")
def _clean(s: str) -> str:
    return _ANSI_RE.sub("", s)

from cli.commands.snapshot import snapshot_app


def test_snapshot_create_help():
    runner = CliRunner()
    result = runner.invoke(snapshot_app, ["create", "--help"])
    assert result.exit_code == 0
    for flag in [
        "--select",
        "--where",
        "--limit",
        "--order-by",
        "--as",
        "--estimate",
        "--no-estimate",
        "--force",
    ]:
        assert flag in _clean(result.output)


def test_snapshot_create_no_duckdb_friendly_exit(tmp_path, monkeypatch):
    """Real-fetch path (no --estimate) refuses without a local DuckDB."""
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
    runner = CliRunner()
    result = runner.invoke(snapshot_app, ["create", "any_table", "--as", "x"])
    assert result.exit_code == 1
    out = result.output + (result.stderr or "")
    assert "Run: agnes pull" in out


def test_snapshot_create_estimate_skips_duckdb_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
    calls = []

    def fake_post_json(path, payload):
        calls.append((path, payload))
        return {"estimated_scan_bytes": 1234, "estimated_result_rows": 7,
                "estimated_result_bytes": 0, "table_id": "any_table"}

    monkeypatch.setattr("cli.commands.snapshot.api_post_json", fake_post_json)

    runner = CliRunner()
    result = runner.invoke(snapshot_app, ["create", "any_table", "--as", "x", "--estimate"])
    out = result.output + (result.stderr or "")
    assert result.exit_code == 0, out
    assert "Run: agnes pull" not in out
    assert [path for path, _ in calls] == ["/api/v2/scan/estimate"]
    assert calls[0][1]["table_id"] == "any_table"
