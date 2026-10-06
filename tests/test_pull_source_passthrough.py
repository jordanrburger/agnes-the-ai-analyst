from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cli.config import get_sync_state, save_sync_state
from cli.lib.pull import run_pull
from cli.snapshot_meta import SnapshotMeta, read_meta, write_meta

PARQUET = b"PAR1" + b"\x00" * 100 + b"PAR1"
_FROZEN = datetime(2026, 10, 5, 12, 0, 0, tzinfo=UTC)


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


def _withheld_manifest() -> dict:
    manifest = _manifest(passthrough=False)
    manifest["tables"]["mat"]["hash"] = "h_mat_rebuilt"
    manifest["tables"]["mat"]["stored_withheld"] = True
    manifest["withheld_stored"] = ["bq.fin.mat", "mat"]
    return manifest


def _passthrough_ue_manifest() -> dict:
    manifest = _manifest(passthrough=False)
    manifest["tables"]["ue"]["source_passthrough"] = True
    manifest["source_passthrough"] = {"bigquery": ["bq.fin.ue", "ue"]}
    return manifest


def _without_new_keys(manifest: dict) -> dict:
    manifest.pop("withheld_stored", None)
    manifest.pop("source_passthrough", None)
    for info in manifest["tables"].values():
        info.pop("stored_withheld", None)
        info.pop("source_passthrough", None)
    return manifest


def _serve(monkeypatch, state: dict) -> None:
    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            if state.get("unavailable"):
                resp.status_code = 503
                resp.headers = {"Retry-After": "5"}
                resp.json.return_value = {"detail": {"error": "manifest_unavailable"}}
                return resp
            resp.json.return_value = state["manifest"]
        else:
            resp.json.return_value = {"mandatory": [], "approved": []}
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path

        state.setdefault("downloads", []).append(path)
        if any(f"/{name}/" in path for name in state.get("refused", ())):
            raise RuntimeError("403 passthrough_path_unsupported")
        Path(target_path).write_bytes(PARQUET)
        return len(PARQUET)

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_kb" if "kb_orders" in str(p) else "h_mat", raising=False)


def _snapshot(snap_dir, name: str, table_id: str, fetched_at: str = "2026-09-01T00:00:00+00:00") -> None:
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
            fetched_at=fetched_at,
            effective_as_of=fetched_at,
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
    quarantine = tmp_path / result.passthrough_quarantine
    assert quarantine.parent == snap_dir / ".passthrough-quarantine"
    assert sorted(p.name for p in quarantine.iterdir()) == ["adhoc.meta.json", "adhoc.parquet"]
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


def test_a_withheld_stored_result_is_neither_downloaded_nor_deleted(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    state = {"manifest": _withheld_manifest()}
    _serve(monkeypatch, state)

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert not any("/mat/" in path for path in state.get("downloads", []))

    snap_dir = tmp_path / "user" / "snapshots"
    assert (tmp_path / "server" / "parquet" / "mat.parquet").exists()
    assert all(read_meta(snap_dir, name) is not None for name in ("cz_recent", "ue", "adhoc", "kb_slice"))
    assert result.passthrough_removed == []
    assert result.server_only_removed == []
    assert get_sync_state(workspace=tmp_path).get("bigquery_passthrough_seen") is False
    assert result.errors == []


def test_the_review_sequence_purges_unattributed_snapshots_once(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    snap_dir = tmp_path / "user" / "snapshots"
    _snapshot(snap_dir, "kb_q", "kb_q")
    state = {"manifest": _withheld_manifest()}
    _serve(monkeypatch, state)

    first = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert first.passthrough_removed == []
    assert read_meta(snap_dir, "kb_q") is not None

    state["manifest"] = _passthrough_ue_manifest()
    second = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert second.passthrough_unattributed == ["adhoc", "kb_q"]
    assert get_sync_state(workspace=tmp_path)["bigquery_passthrough_seen"] is True

    state["manifest"] = _manifest(passthrough=False)
    run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert get_sync_state(workspace=tmp_path)["bigquery_passthrough_seen"] is False

    _snapshot(snap_dir, "sf_slice", "sf_slice")
    _snapshot(snap_dir, "dbx_slice", "dbx_slice")
    state["manifest"] = _passthrough_ue_manifest()
    fourth = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert read_meta(snap_dir, "sf_slice") is not None
    assert read_meta(snap_dir, "dbx_slice") is not None
    assert fourth.passthrough_unattributed == []
    assert (tmp_path / "server" / "parquet" / "mat.parquet").exists()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def test_an_unattributed_snapshot_made_while_passthrough_was_off_is_quarantined_when_it_returns(tmp_path, monkeypatch):
    snap_dir = tmp_path / "user" / "snapshots"
    state = {"manifest": _passthrough_ue_manifest()}
    _serve(monkeypatch, state)
    run_pull(server_url="http://x", token="t", workspace=tmp_path)
    _snapshot(snap_dir, "made_under_passthrough", "made_under_passthrough", fetched_at=_now())
    assert run_pull(server_url="http://x", token="t", workspace=tmp_path).passthrough_unattributed == []

    state["manifest"] = _manifest(passthrough=False)
    run_pull(server_url="http://x", token="t", workspace=tmp_path)
    _snapshot(snap_dir, "made_in_service_mode", "made_in_service_mode", fetched_at=_now())
    state["manifest"] = _passthrough_ue_manifest()
    back = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    again = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert back.passthrough_unattributed == ["made_in_service_mode", "made_under_passthrough"]
    assert read_meta(snap_dir, "made_in_service_mode") is None
    assert again.passthrough_unattributed == []


def test_an_unattributed_snapshot_is_quarantined_when_the_protected_set_grows(tmp_path, monkeypatch):
    snap_dir = tmp_path / "user" / "snapshots"
    _snapshot(snap_dir, "restored", "restored")
    state = {"manifest": _passthrough_ue_manifest()}
    _serve(monkeypatch, state)
    first = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert first.passthrough_unattributed == ["restored"]
    quarantine = tmp_path / first.passthrough_quarantine
    for path in quarantine.iterdir():
        path.rename(snap_dir / path.name)
    _snapshot(snap_dir, "from_query", "from_query", fetched_at=_now())

    state["manifest"] = _manifest(passthrough=True)
    grown = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    steady = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert grown.passthrough_unattributed == ["from_query"]
    assert read_meta(snap_dir, "restored") is not None
    assert read_meta(snap_dir, "from_query") is None
    assert steady.passthrough_unattributed == []


def test_an_unavailable_manifest_changes_nothing_and_fails(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    before = get_sync_state(workspace=tmp_path)
    _serve(monkeypatch, {"unavailable": True})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    snap_dir = tmp_path / "user" / "snapshots"
    assert [e["stage"] for e in result.errors] == ["manifest"]
    assert "Retry `agnes pull` in 5 seconds" in result.errors[0]["error"]
    assert "manifest_unavailable" in result.errors[0]["error"]
    assert (tmp_path / "server" / "parquet" / "mat.parquet").exists()
    assert all(read_meta(snap_dir, name) is not None for name in ("cz_recent", "ue", "adhoc", "kb_slice"))
    assert get_sync_state(workspace=tmp_path) == before


def test_a_client_that_predates_stored_withheld_keeps_the_local_copy(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    state = {"manifest": _without_new_keys(_withheld_manifest()), "refused": ["mat"]}
    _serve(monkeypatch, state)

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert (tmp_path / "server" / "parquet" / "mat.parquet").read_bytes() == PARQUET
    assert result.server_only_removed == []
    assert result.tables_removed == 0
    assert [e for e in result.errors if "mat" in str(e)]


def test_a_second_quarantine_never_overwrites_the_first(tmp_path, monkeypatch):
    from cli.lib import pull

    snap_dir = tmp_path / "user" / "snapshots"
    tokens = iter(["same", "same", "next"])
    monkeypatch.setattr(pull.secrets, "token_hex", lambda n: next(tokens))
    monkeypatch.setattr(pull, "datetime", type("_Frozen", (), {"now": staticmethod(lambda tz: _FROZEN)}))

    _snapshot(snap_dir, "adhoc", "adhoc")
    (snap_dir / "adhoc.parquet").write_bytes(b"first")
    _, first = pull._quarantine_snapshots(snap_dir, ["adhoc"])
    _snapshot(snap_dir, "adhoc", "adhoc")
    (snap_dir / "adhoc.parquet").write_bytes(b"second")
    _, second = pull._quarantine_snapshots(snap_dir, ["adhoc"])

    assert first != second
    assert (tmp_path / first / "adhoc.parquet").read_bytes() == b"first"
    assert (tmp_path / second / "adhoc.parquet").read_bytes() == b"second"


def _package_manifest(entry: dict) -> dict:
    manifest = _without_new_keys(_manifest(passthrough=False))
    manifest["tables"]["mat"].update({"hash": "h_mat_rebuilt", "stored_withheld": True})
    manifest["withheld_stored"] = ["bq.fin.mat", "mat"]
    manifest["data_packages"] = [{"slug": "fin", "tables": [entry]}]
    return manifest


def _seed_package_copy(workspace) -> dict:
    data_dir = workspace / ".claude" / "data"
    shared = data_dir / "_shared" / "bq.fin.mat.parquet"
    ref = data_dir / "fin" / "mat.parquet"
    shared.parent.mkdir(parents=True)
    ref.parent.mkdir(parents=True)
    shared.write_bytes(PARQUET)
    ref.write_bytes(PARQUET)
    row = {
        "table_id": "bq.fin.mat",
        "md5": "h_mat",
        "shared_path": str(shared),
        "ref_path": str(ref),
        "strategy": "copy",
    }
    (workspace / ".claude" / "sync_state.json").write_text(json.dumps({"data_packages": {"fin": {"mat": row}}}))
    return row


@pytest.mark.parametrize("server_only", [False, True])
def test_a_withheld_package_table_is_not_fetched_and_its_typed_copy_stays_tracked(tmp_path, monkeypatch, server_only):
    row = _seed_package_copy(tmp_path)
    entry = {
        "id": "bq.fin.mat",
        "name": "mat",
        "hash": "h_mat_rebuilt",
        "md5": "h_mat_rebuilt",
        "query_mode": "materialized",
        "server_only": server_only,
        "stored_withheld": True,
    }
    state = {"manifest": _package_manifest(entry), "refused": ["bq.fin.mat"]}
    _serve(monkeypatch, state)

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert not any("bq.fin.mat" in path for path in state.get("downloads", []))
    assert result.errors == []
    assert result.stack_sync.data_packages.errors == []
    assert Path(row["shared_path"]).read_bytes() == PARQUET
    assert Path(row["ref_path"]).read_bytes() == PARQUET
    stack_state = json.loads((tmp_path / ".claude" / "sync_state.json").read_text())
    assert stack_state["data_packages"]["fin"]["mat"] == row


def test_a_passthrough_id_equal_to_another_tables_name_keeps_that_tables_copy(tmp_path, monkeypatch):
    _seed_local_copies(tmp_path)
    manifest = _manifest(passthrough=False)
    manifest["tables"]["bq_orders"] = {
        "hash": "",
        "rows": 0,
        "size_bytes": 0,
        "query_mode": "remote",
        "server_only": False,
        "source_passthrough": True,
    }
    manifest["source_passthrough"] = {"bigquery": ["kb_orders", "bq_orders"]}
    snap_dir = tmp_path / "user" / "snapshots"
    _snapshot(snap_dir, "bq_slice", "bq_orders")
    _serve(monkeypatch, {"manifest": manifest})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert (tmp_path / "server" / "parquet" / "kb_orders.parquet").exists()
    assert "kb_orders" in get_sync_state(workspace=tmp_path).get("tables", {})
    assert read_meta(snap_dir, "kb_slice") is not None
    assert read_meta(snap_dir, "bq_slice") is None
    assert "kb_orders" not in result.passthrough_removed
    assert "kb_slice" not in result.passthrough_removed


def test_a_snapshot_replaced_while_another_process_holds_the_lock_is_kept(tmp_path, monkeypatch):
    import contextlib

    from cli.lib import pull

    snap_dir = tmp_path / "user" / "snapshots"
    _snapshot(snap_dir, "report", "ue")
    real_lock = pull.snapshot_lock

    @contextlib.contextmanager
    def _lock_after_a_concurrent_replace(path):
        if read_meta(snap_dir, "report").table_id == "ue":
            _snapshot(snap_dir, "report", "kb_orders")
        with real_lock(path):
            yield

    monkeypatch.setattr(pull, "snapshot_lock", _lock_after_a_concurrent_replace)
    _serve(monkeypatch, {"manifest": _passthrough_ue_manifest()})

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert read_meta(snap_dir, "report").table_id == "kb_orders"
    assert (snap_dir / "report.parquet").exists()
    assert "report" not in result.passthrough_removed
