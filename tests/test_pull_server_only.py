"""#607 — `agnes pull` must NOT download a `server_only` table's parquet,
but MUST still count it as listed (parquets_total) — mirroring the
"listed-but-skipped" behavior. A normal `local` table alongside it still
downloads.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from cli.lib.pull import run_pull


@pytest.fixture(autouse=True)
def _isolate_config_dir(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "_agnes_cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))


def test_pull_skips_server_only_but_counts_it(tmp_path, monkeypatch):
    # Manifest: one normal local table (downloads) + one server_only table
    # (listed, not downloaded).
    canned_manifest = {
        "tables": {
            "normal_tbl": {
                "hash": "h_normal",
                "rows": 0,
                "size_bytes": 0,
                "query_mode": "local",
                "server_only": False,
            },
            "so_tbl": {
                "hash": "h_so",
                "rows": 0,
                "size_bytes": 0,
                "query_mode": "local",
                "server_only": True,
            },
        }
    }
    canned_memory = {"mandatory": [], "approved": []}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = canned_manifest
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    downloaded_tids: list[str] = []

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path as _P

        # path is the server URL path; capture which tid was requested.
        downloaded_tids.append(str(path))
        _P(target_path).write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")
        return 108

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    # Make md5 verification pass for whichever table is downloaded.
    monkeypatch.setattr(
        "cli.lib.pull._file_md5",
        lambda p: "h_normal" if "normal_tbl" in str(p) else "h_so",
        raising=False,
    )

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    # The server_only table is counted as listed alongside the normal one.
    assert result.parquets_total == 2, (
        f"both local tables must be listed in parquets_total, got {result.parquets_total}"
    )

    # Only the normal table's parquet lands on disk.
    parquet_dir = tmp_path / "server" / "parquet"
    assert (parquet_dir / "normal_tbl.parquet").exists(), "normal local table must download"
    assert not (parquet_dir / "so_tbl.parquet").exists(), "server_only table must NOT be downloaded by agnes pull"

    # No GET was issued for the server_only tid.
    assert not any("so_tbl" in p for p in downloaded_tids), (
        f"agnes pull must not GET the server_only parquet; downloads={downloaded_tids}"
    )
    assert any("normal_tbl" in p for p in downloaded_tids), (
        f"normal local table GET must fire; downloads={downloaded_tids}"
    )
    assert result.tables_updated == 1


def test_pull_prunes_stale_parquet_when_table_flips_to_server_only(
    tmp_path,
    monkeypatch,
):
    """#630 review: a table downloaded while server_only=false must lose its
    local parquet (and sync-state row) on the first pull after the admin
    flips server_only=true — otherwise the stale copy keeps a local view
    alive and the table stays locally queryable."""
    canned_manifest = {
        "tables": {
            "so_tbl": {
                "hash": "h_so",
                "rows": 0,
                "size_bytes": 0,
                "query_mode": "local",
                "server_only": True,
            },
        }
    }
    canned_memory = {"mandatory": [], "approved": []}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = canned_manifest
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr(
        "cli.lib.pull.stream_download",
        lambda *a, **k: pytest.fail("server_only table must not download"),
        raising=False,
    )
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)

    # Pre-flip residue: the parquet landed on a previous pull while the
    # table was still distributed, with a matching sync-state row.
    from cli.config import save_sync_state

    save_sync_state(
        {
            "tables": {"so_tbl": {"hash": "h_so", "rows": 0, "size_bytes": 0}},
            "last_sync": "2026-01-01T00:00:00+00:00",
        },
        workspace=tmp_path,
    )
    parquet_dir = tmp_path / "server" / "parquet"
    parquet_dir.mkdir(parents=True)
    (parquet_dir / "so_tbl.parquet").write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert not (parquet_dir / "so_tbl.parquet").exists(), (
        "stale parquet must be pruned once the manifest marks the table server_only"
    )
    assert result.tables_removed == 1

    from cli.config import get_sync_state

    assert "so_tbl" not in get_sync_state(workspace=tmp_path).get("tables", {}), (
        "the pruned table's sync-state row must be dropped with the parquet"
    )


def test_pull_reports_server_only_removed_when_a_table_flips(tmp_path, monkeypatch):
    """`PullResult.server_only_removed` names a table pruned specifically
    because it flipped to `server_only` while the caller remained authorized
    -- the case where `agnes snapshot create` is the right next move."""

    def _manifest(server_only: bool):
        return {
            # Typed section so `authorized_names` is computed and the table
            # counts as "authorized" across both calls.
            "direct_tables": [{"name": "so_tbl", "query_mode": "local"}],
            "tables": {
                "so_tbl": {
                    "hash": "h_so",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "local",
                    "server_only": server_only,
                },
            },
        }

    canned_memory = {"mandatory": [], "approved": []}
    state = {"manifest": _manifest(server_only=False)}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = state["manifest"]
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path as _P

        _P(target_path).write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")
        return 108

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_so", raising=False)

    # Call 1: table is a normal local table -- downloads, nothing flagged.
    result1 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result1.server_only_removed == []
    parquet_dir = tmp_path / "server" / "parquet"
    assert (parquet_dir / "so_tbl.parquet").exists()

    # Call 2: the admin flips server_only=true -- caller is still authorized
    # (still in direct_tables), so this is the "snapshot instead" case.
    state["manifest"] = _manifest(server_only=True)
    result2 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result2.server_only_removed == ["so_tbl"]
    assert not (parquet_dir / "so_tbl.parquet").exists()
    # Devin review (PR #2519): this manifest carries no `access_policy`
    # marker at all -- `server_only_policied` must stay empty so the pull
    # hint doesn't call the resulting snapshot "policy-applied".
    assert result2.server_only_policied == []


def test_pull_reports_server_only_policied_when_manifest_marks_a_policy(tmp_path, monkeypatch):
    """`PullResult.server_only_policied` names the subset of
    `server_only_removed` whose manifest row also carries `access_policy:
    true` -- `server_only` alone does not imply a policy (Devin review, PR
    #2519)."""

    def _manifest(server_only: bool):
        return {
            "direct_tables": [{"name": "so_tbl", "query_mode": "local"}],
            "tables": {
                "so_tbl": {
                    "hash": "h_so",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "local",
                    "server_only": server_only,
                    "access_policy": True,
                },
            },
        }

    canned_memory = {"mandatory": [], "approved": []}
    state = {"manifest": _manifest(server_only=False)}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = state["manifest"]
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path as _P

        _P(target_path).write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")
        return 108

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_so", raising=False)

    result1 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result1.server_only_policied == []

    state["manifest"] = _manifest(server_only=True)
    result2 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result2.server_only_removed == ["so_tbl"]
    assert result2.server_only_policied == ["so_tbl"]


def test_pull_reports_server_only_removed_once_for_flat_and_partitioned_collision(tmp_path, monkeypatch):
    """Devin review (PR #2519): a table can carry BOTH a flat `<id>.parquet`
    file and a sibling `<id>/` partition directory at once (a sync-strategy
    flip leaves the old layout behind). When it flips to `server_only`, both
    the flat-file prune loop and the partitioned-dir prune loop see the same
    table id -- `server_only_removed` must still name it exactly once, not
    twice."""

    def _manifest(server_only: bool):
        return {
            "direct_tables": [{"name": "so_tbl", "query_mode": "local"}],
            "tables": {
                "so_tbl": {
                    "hash": "h_so",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "local",
                    "server_only": server_only,
                },
            },
        }

    canned_memory = {"mandatory": [], "approved": []}
    state = {"manifest": _manifest(server_only=False)}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = state["manifest"]
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path as _P

        _P(target_path).write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")
        return 108

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_so", raising=False)

    result1 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result1.server_only_removed == []
    parquet_dir = tmp_path / "server" / "parquet"
    assert (parquet_dir / "so_tbl.parquet").exists()

    # Leave a stale partitioned-layout sibling directory behind, mimicking a
    # sync-strategy flip that never cleaned up the old flat file.
    part_dir = parquet_dir / "so_tbl"
    part_dir.mkdir(parents=True, exist_ok=True)
    (part_dir / "part-0.parquet").write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")

    state["manifest"] = _manifest(server_only=True)
    result2 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result2.server_only_removed == ["so_tbl"], (
        "both the flat-file and partitioned-dir prune loops hit this id -- must be reported once, not twice"
    )
    assert not (parquet_dir / "so_tbl.parquet").exists()
    assert not part_dir.exists()


def test_pull_full_deauth_is_not_reported_as_server_only_removed(tmp_path, monkeypatch):
    """A table that leaves the manifest entirely (revoked grant / deleted
    table) still gets its stale parquet pruned, but must NOT be named in
    `server_only_removed` -- a snapshot fetch would 403 there too, so the
    hint would be misleading."""

    canned_memory = {"mandatory": [], "approved": []}
    state = {
        "manifest": {
            "direct_tables": [{"name": "gone_tbl", "query_mode": "local"}],
            "tables": {
                "gone_tbl": {
                    "hash": "h_gone",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "local",
                    "server_only": False,
                },
            },
        }
    }

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if path == "/api/sync/manifest":
            resp.json.return_value = state["manifest"]
        elif path == "/api/memory/bundle":
            resp.json.return_value = canned_memory
        resp.raise_for_status = lambda: None
        return resp

    def _stream_download(path, target_path, progress_callback=None):
        from pathlib import Path as _P

        _P(target_path).write_bytes(b"PAR1" + b"\x00" * 100 + b"PAR1")
        return 108

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr("cli.lib.pull.stream_download", _stream_download, raising=False)
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)
    monkeypatch.setattr("cli.lib.pull._file_md5", lambda p: "h_gone", raising=False)

    result1 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert result1.server_only_removed == []
    parquet_dir = tmp_path / "server" / "parquet"
    assert (parquet_dir / "gone_tbl.parquet").exists()

    # Table is fully removed from the manifest -- de-authorized, not merely
    # server_only.
    state["manifest"] = {"direct_tables": [], "tables": {}}
    result2 = run_pull(server_url="http://x", token="t", workspace=tmp_path)
    assert not (parquet_dir / "gone_tbl.parquet").exists(), "de-authorized table's stale parquet must still be pruned"
    assert result2.server_only_removed == []


def test_pull_prunes_local_copies_of_tables_switched_to_remote(tmp_path, monkeypatch):
    canned_manifest = {
        "direct_tables": [
            {"name": "flat_tbl", "query_mode": "remote"},
            {"name": "part_tbl", "query_mode": "remote"},
            {"name": "kept_tbl", "query_mode": "local"},
            {"name": "foreign_tbl", "query_mode": "remote"},
            {"name": "untracked_tbl", "query_mode": "remote"},
        ],
        "tables": {
            "flat_tbl": {"hash": "", "rows": 0, "size_bytes": 0, "query_mode": "remote", "server_only": False},
            "part_tbl": {"hash": "", "rows": 0, "size_bytes": 0, "query_mode": "remote", "server_only": False},
            "kept_tbl": {"hash": "h_kept", "rows": 0, "size_bytes": 0, "query_mode": "local", "server_only": False},
            "foreign_tbl": {"hash": "", "rows": 0, "size_bytes": 0, "query_mode": "remote", "server_only": False},
            "untracked_tbl": {"hash": "", "rows": 0, "size_bytes": 0, "query_mode": "remote", "server_only": False},
        },
    }

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = canned_manifest if path == "/api/sync/manifest" else {"mandatory": [], "approved": []}
        resp.raise_for_status = lambda: None
        return resp

    monkeypatch.setattr("cli.lib.pull.api_get", _api_get, raising=False)
    monkeypatch.setattr(
        "cli.lib.pull.stream_download",
        lambda *a, **k: pytest.fail("neither a remote nor an up-to-date table may download"),
        raising=False,
    )
    monkeypatch.setattr("cli.lib.pull._is_valid_parquet", lambda p: True, raising=False)

    from cli.config import get_sync_state, save_sync_state

    parquet_bytes = b"PAR1" + b"\x00" * 100 + b"PAR1"
    save_sync_state(
        {
            "tables": {
                "flat_tbl": {"hash": "h_flat", "rows": 0, "size_bytes": 0},
                "part_tbl": {"hash": "h_part", "rows": 0, "size_bytes": 0},
                "kept_tbl": {"hash": "h_kept", "rows": 0, "size_bytes": 0},
            },
            "last_sync": "2026-01-01T00:00:00+00:00",
        },
        workspace=tmp_path,
    )
    parquet_dir = tmp_path / "server" / "parquet"
    (parquet_dir / "part_tbl").mkdir(parents=True)
    (parquet_dir / "flat_tbl.parquet").write_bytes(parquet_bytes)
    (parquet_dir / "part_tbl" / "part-0.parquet").write_bytes(parquet_bytes)
    (parquet_dir / "kept_tbl.parquet").write_bytes(parquet_bytes)
    (parquet_dir / "foreign_tbl").mkdir()
    (parquet_dir / "foreign_tbl" / "part-0.parquet").write_bytes(parquet_bytes)
    (parquet_dir / "foreign_tbl" / "notes.txt").write_text("not written by pull")
    (parquet_dir / "untracked_tbl.parquet").write_bytes(parquet_bytes)
    snapshot = tmp_path / "user" / "snapshots" / "flat_tbl_slice.parquet"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_bytes(parquet_bytes)

    result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

    assert not (parquet_dir / "flat_tbl.parquet").exists()
    assert not (parquet_dir / "part_tbl").exists()
    assert (parquet_dir / "kept_tbl.parquet").exists()
    assert (parquet_dir / "foreign_tbl" / "notes.txt").exists()
    assert not (parquet_dir / "untracked_tbl.parquet").exists()
    assert snapshot.exists()
    assert result.tables_removed == 3
    assert result.remote_removed == ["flat_tbl", "part_tbl", "untracked_tbl"]
    assert result.server_only_removed == []
    assert sorted(get_sync_state(workspace=tmp_path)["tables"]) == ["kept_tbl"]
