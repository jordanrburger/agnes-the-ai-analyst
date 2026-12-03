"""TTL expiry for local snapshots (#407).

Covers:
- `expires_at` is the LAST field on SnapshotMeta and defaults to None so a
  legacy `meta.json` (written before TTL existed) still deserializes.
- `sweep_expired_snapshots` removes only snapshots whose `expires_at` is in
  the past; `None` (no TTL) and future-dated snapshots survive.
- `agnes snapshot create --ttl 7d` stamps `expires_at ≈ now + 7d`.

All offline — no network, no live server.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from cli.snapshot_meta import (
    SnapshotMeta,
    write_meta,
    read_meta,
    list_snapshots,
    sweep_expired_snapshots,
)


@pytest.fixture
def snap_dir(tmp_path):
    d = tmp_path / "snapshots"
    d.mkdir()
    return d


def _make(snap_dir, name, *, expires_at):
    """Write a parquet + meta pair for `name` with the given expires_at."""
    (snap_dir / f"{name}.parquet").write_bytes(b"PAR1\x00\x00PAR1")
    write_meta(
        snap_dir,
        SnapshotMeta(
            name=name,
            table_id="t",
            select=None,
            where=None,
            limit=None,
            order_by=None,
            fetched_at="2026-01-01T00:00:00+00:00",
            effective_as_of="2026-01-01T00:00:00+00:00",
            rows=0,
            bytes_local=10,
            estimated_scan_bytes_at_fetch=0,
            result_hash_md5="",
            expires_at=expires_at,
        ),
    )


class TestExpiresAtField:
    def test_legacy_meta_without_expires_at_still_loads(self, snap_dir):
        """A meta.json written before TTL existed has no `expires_at` key."""
        legacy = {
            "name": "legacy",
            "table_id": "t",
            "select": None,
            "where": None,
            "limit": None,
            "order_by": None,
            "fetched_at": "2026-01-01T00:00:00+00:00",
            "effective_as_of": "2026-01-01T00:00:00+00:00",
            "rows": 5,
            "bytes_local": 100,
            "estimated_scan_bytes_at_fetch": 0,
            "result_hash_md5": "deadbeef",
        }
        (snap_dir / "legacy.meta.json").write_text(json.dumps(legacy), encoding="utf-8")
        got = read_meta(snap_dir, "legacy")
        assert got is not None
        assert got.name == "legacy"
        assert got.expires_at is None
        # list_snapshots tolerates it too
        assert [s.name for s in list_snapshots(snap_dir)] == ["legacy"]


class TestSweepExpired:
    def test_sweep_removes_only_expired(self, snap_dir):
        now = datetime.now(timezone.utc)
        past = (now - timedelta(days=1)).isoformat()
        future = (now + timedelta(days=7)).isoformat()

        _make(snap_dir, "expired", expires_at=past)
        _make(snap_dir, "no_ttl", expires_at=None)
        _make(snap_dir, "future", expires_at=future)

        swept = sweep_expired_snapshots(snap_dir)

        assert swept == ["expired"]
        # expired parquet + meta gone
        assert not (snap_dir / "expired.parquet").exists()
        assert not (snap_dir / "expired.meta.json").exists()
        # the other two survive untouched
        for keep in ("no_ttl", "future"):
            assert (snap_dir / f"{keep}.parquet").exists()
            assert (snap_dir / f"{keep}.meta.json").exists()
        survivors = sorted(s.name for s in list_snapshots(snap_dir))
        assert survivors == ["future", "no_ttl"]

    def test_sweep_empty_dir_is_noop(self, tmp_path):
        # non-existent dir → empty list, no crash
        assert sweep_expired_snapshots(tmp_path / "does-not-exist") == []

    def test_sweep_tolerates_unparsable_expires_at(self, snap_dir):
        """A garbage expires_at must not crash the sweep — leave it in place."""
        _make(snap_dir, "garbage", expires_at="not-a-date")
        assert sweep_expired_snapshots(snap_dir) == []
        assert (snap_dir / "garbage.parquet").exists()


class TestCreateTtl:
    def test_create_no_ttl_on_policied_table_defaults_expiry(self, tmp_path, monkeypatch):
        """No --ttl + a policied fetch (X-Agnes-Policy-Fingerprint header
        present) defaults to `_DEFAULT_POLICIED_TTL` instead of no expiry."""
        import pyarrow as pa
        from cli.commands import snapshot as snap_mod

        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        db = tmp_path / "user" / "duckdb" / "analytics.duckdb"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"")

        table = pa.table({"a": [1]})
        monkeypatch.setattr(
            snap_mod,
            "api_post_arrow_with_headers",
            lambda *a, **k: (table, {"X-Agnes-Policy-Fingerprint": "fp1"}),
        )
        monkeypatch.setattr(snap_mod, "api_post_json", lambda *a, **k: {"estimated_scan_bytes": 0})

        class _FakeConn:
            def execute(self, *a, **k):
                return self

            def close(self):
                pass

        monkeypatch.setattr(snap_mod, "_open_duckdb", lambda *a, **k: _FakeConn())

        default_delta = snap_mod._parse_duration(snap_mod._DEFAULT_POLICIED_TTL)
        before = datetime.now(timezone.utc)
        snap_mod.create_cmd(
            table_id="t",
            select=None,
            where=None,
            limit=None,
            order_by=None,
            as_name="policied_default",
            estimate=False,
            no_estimate=True,
            force=False,
            ttl=None,
        )
        after = datetime.now(timezone.utc)

        meta = read_meta(tmp_path / "user" / "snapshots", "policied_default")
        assert meta is not None
        assert meta.expires_at is not None
        exp = datetime.fromisoformat(meta.expires_at)
        assert before + default_delta - timedelta(seconds=5) <= exp
        assert exp <= after + default_delta + timedelta(seconds=5)

    def test_create_ttl_none_on_policied_table_opts_out(self, tmp_path, monkeypatch):
        """`--ttl none` explicitly opts out of the policied-fetch default."""
        import pyarrow as pa
        from cli.commands import snapshot as snap_mod

        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        db = tmp_path / "user" / "duckdb" / "analytics.duckdb"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"")

        table = pa.table({"a": [1]})
        monkeypatch.setattr(
            snap_mod,
            "api_post_arrow_with_headers",
            lambda *a, **k: (table, {"X-Agnes-Policy-Fingerprint": "fp1"}),
        )
        monkeypatch.setattr(snap_mod, "api_post_json", lambda *a, **k: {"estimated_scan_bytes": 0})

        class _FakeConn:
            def execute(self, *a, **k):
                return self

            def close(self):
                pass

        monkeypatch.setattr(snap_mod, "_open_duckdb", lambda *a, **k: _FakeConn())

        for ttl_value in ("none", "None", " NONE "):
            snap_mod.create_cmd(
                table_id="t",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                as_name="policied_opt_out",
                estimate=False,
                no_estimate=True,
                force=True,
                ttl=ttl_value,
            )
            meta = read_meta(tmp_path / "user" / "snapshots", "policied_opt_out")
            assert meta is not None
            assert meta.expires_at is None

    @pytest.mark.parametrize(
        ("ttl", "expected"),
        [(None, "24h"), ("none", None), ("2h", "2h")],
    )
    def test_create_on_server_only_table(self, tmp_path, monkeypatch, ttl, expected):
        """A server_only fetch (X-Agnes-Server-Only header) without --ttl expires after 24h;
        `--ttl none` keeps it, an explicit --ttl wins."""
        import pyarrow as pa
        from cli.commands import snapshot as snap_mod

        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        db = tmp_path / "user" / "duckdb" / "analytics.duckdb"
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"")
        monkeypatch.setattr(
            snap_mod,
            "api_post_arrow_with_headers",
            lambda *a, **k: (pa.table({"a": [1]}), {"X-Agnes-Server-Only": "1"}),
        )
        monkeypatch.setattr(snap_mod, "api_post_json", lambda *a, **k: {"estimated_scan_bytes": 0})

        class _FakeConn:
            def execute(self, *a, **k):
                return self

            def close(self):
                pass

        monkeypatch.setattr(snap_mod, "_open_duckdb", lambda *a, **k: _FakeConn())

        before = datetime.now(timezone.utc)
        snap_mod.create_cmd(
            table_id="usage_daily",
            select=None,
            where=None,
            limit=None,
            order_by=None,
            as_name=None,
            estimate=False,
            no_estimate=True,
            force=False,
            ttl=ttl,
        )
        meta = read_meta(tmp_path / "user" / "snapshots", "usage_daily")
        assert meta is not None
        if expected is None:
            assert meta.expires_at is None
        else:
            delta = snap_mod._parse_duration(expected)
            exp = datetime.fromisoformat(meta.expires_at)
            assert before + delta - timedelta(seconds=5) <= exp <= datetime.now(timezone.utc) + delta


class TestPullLazySweep:
    """`agnes pull` sweeps expired snapshots before refreshing (#407)."""

    def _drive_pull(self, tmp_path, monkeypatch, args):
        from tests._cli import CliRunner
        import cli.commands.pull as pull_mod
        from cli.lib.pull import PullResult

        # Stub run_pull so the wrapper executes without network/disk churn.
        monkeypatch.setattr(
            pull_mod,
            "run_pull",
            lambda *a, **k: PullResult(duration_s=0.0),
        )
        monkeypatch.setenv("AGNES_SERVER", "http://localhost:0")
        monkeypatch.setenv("AGNES_TOKEN", "dummy")
        monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))
        return CliRunner().invoke(pull_mod.pull_app, args)

    def test_pull_sweeps_expired_snapshot(self, tmp_path, monkeypatch):
        snaps = tmp_path / "user" / "snapshots"
        snaps.mkdir(parents=True)
        _make(snaps, "expired", expires_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())
        _make(snaps, "keep", expires_at=None)

        result = self._drive_pull(tmp_path, monkeypatch, [])
        assert result.exit_code == 0
        assert not (snaps / "expired.parquet").exists()
        assert (snaps / "keep.parquet").exists()
        # quiet notice goes to stderr (CliRunner merges into output)
        assert "swept expired snapshot: expired" in (result.output + (result.stderr or ""))

    def test_pull_dry_run_does_not_sweep(self, tmp_path, monkeypatch):
        snaps = tmp_path / "user" / "snapshots"
        snaps.mkdir(parents=True)
        _make(snaps, "expired", expires_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())

        result = self._drive_pull(tmp_path, monkeypatch, ["--dry-run"])
        assert result.exit_code == 0
        # --dry-run writes nothing — the expired snapshot survives.
        assert (snaps / "expired.parquet").exists()
