from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from cli.config import get_sync_state, save_sync_state
from cli.lib.pull import run_pull
from cli.snapshot_meta import SnapshotMeta, read_meta, write_meta

PARQUET = b"PAR1" + b"\x00" * 100 + b"PAR1"


@pytest.fixture(autouse=True)
def _isolate_config_dir(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "_agnes_cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))


def _manifest(*, passthrough: bool) -> dict:
    tables = {
        "mat": {"hash": "h_mat", "rows": 0, "size_bytes": 0, "query_mode": "materialized", "server_only": passthrough},
        "ue": {"hash": "", "rows": 0, "size_bytes": 0, "query_mode": "remote", "server_only": False},
        "kb_orders": {"hash": "h_kb", "rows": 0, "size_bytes": 0, "query_mode": "local", "server_only": False},
    }
    manifest: dict = {"tables": tables}
    if passthrough:
        tables["mat"]["source_passthrough"] = True
        tables["ue"]["source_passthrough"] = True
        manifest["source_passthrough"] = {"bigquery": ["bq.fin.mat", "bq.fin.ue", "mat", "ue"]}
    return manifest


def _serve(monkeypatch, state: dict) -> None:
    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = state["manifest"]
        else:
            resp.json.return_value = {"mandatory": [], "approved": []}
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path

        Path(target_path).write_bytes(PARQUET)
        return len(PARQUET)

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_kb" if "kb_orders" in str(p) else "h_mat", raising=False)


def _snapshot(snap_dir, name: str, table_id: str) -> None:
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / f"{name}.parquet").write_bytes(PARQUET)
    write_meta(
        snap_dir,
        SnapshotMeta(
            name=name,
            table_id=table_id,
            select=None,
            where=None,
            limit=None,
            order_by=None,
            fetched_at="2026-09-01T00:00:00+00:00",
            effective_as_of="2026-09-01T00:00:00+00:00",
            rows=1,
            bytes_local=len(PARQUET),
            estimated_scan_bytes_at_fetch=0,
            result_hash_md5="x",
        ),
    )


def _seed_local_copies(workspace) -> None:
    save_sync_state(
        {
            "tables": {
                "mat": {"hash": "h_mat", "rows": 0, "size_bytes": 0},
                "kb_orders": {"hash": "h_kb", "rows": 0, "size_bytes": 0},
            },
            "last_sync": "2026-09-01T00:00:00+00:00",
        },
        workspace=workspace,
    )
    parquet_dir = workspace / "server" / "parquet"
    parquet_dir.mkdir(parents=True)
    (parquet_dir / "mat.parquet").write_bytes(PARQUET)
    (parquet_dir / "kb_orders.parquet").write_bytes(PARQUET)
    snap_dir = workspace / "user" / "snapshots"
    _snapshot(snap_dir, "cz_recent", "bq.fin.ue")
    _snapshot(snap_dir, "ue", "ue")
    _snapshot(snap_dir, "adhoc", "adhoc")
    _snapshot(snap_dir, "kb_slice", "kb_orders")


def test_pull_removes_local_bigquery_copies_once_passthrough_is_on(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    _serve(monkeypatch, {"manifest": _manifest(passthrough=True)})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    parquet_dir = tmp_path / "server" / "parquet"
    snap_dir = tmp_path / "user" / "snapshots"
    assert not (parquet_dir / "mat.parquet").exists()
    assert (parquet_dir / "kb_orders.parquet").exists()
    assert read_meta(snap_dir, "cz_recent") is None
    assert not (snap_dir / "cz_recent.parquet").exists()
    assert read_meta(snap_dir, "ue") is None
    assert read_meta(snap_dir, "adhoc") is None
    assert read_meta(snap_dir, "kb_slice") is not None
    assert result.passthrough_removed == ["adhoc", "cz_recent", "mat", "ue"]
    assert result.passthrough_unattributed == ["adhoc"]
    assert result.server_only_removed == []
    assert "mat" not in get_sync_state(workspace=tmp_path).get("tables", {})
    assert result.errors == []


def test_pull_in_service_mode_keeps_local_copies(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    _serve(monkeypatch, {"manifest": _manifest(passthrough=False)})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    snap_dir = tmp_path / "user" / "snapshots"
    assert (tmp_path / "server" / "parquet" / "mat.parquet").exists()
    assert read_meta(snap_dir, "cz_recent") is not None
    assert read_meta(snap_dir, "adhoc") is not None
    assert result.passthrough_removed == []


def test_unattributed_snapshots_are_removed_only_on_the_first_passthrough_pull(tmp_path, monkeypatch):
    state = {"manifest": _manifest(passthrough=True)}
    _serve(monkeypatch, state)
    run_pull(server_url="http://x", token="t", workspace=tmp_path)
    snap_dir = tmp_path / "user" / "snapshots"
    _snapshot(snap_dir, "dbx_slice", "dbx_slice")
    _snapshot(snap_dir, "late_bq", "bq.fin.ue")

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert read_meta(snap_dir, "dbx_slice") is not None
    assert read_meta(snap_dir, "late_bq") is None
    assert result.passthrough_removed == ["late_bq"]
    assert result.passthrough_unattributed == []


def test_dry_run_removes_nothing(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    _serve(monkeypatch, {"manifest": _manifest(passthrough=True)})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path, dry_run=True)

    assert (tmp_path / "server" / "parquet" / "mat.parquet").exists()
    assert read_meta(tmp_path / "user" / "snapshots", "cz_recent") is not None
    assert result.passthrough_removed == []
