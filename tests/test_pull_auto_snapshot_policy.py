"""#2536 (follow-up to #1979) — `agnes pull` auto-snapshots an access-policied
`server_only` table instead of silently skipping it, the first time there is
no local copy.

Mirrors the stubbed-manifest style of `tests/test_pull_server_only.py` and
`tests/test_access_policy_snapshot_fingerprint.py`: `cli.lib.pull.api_get` /
`api_post_json` / `api_post_arrow_with_headers` are monkeypatched directly on
the `cli.lib.pull` module namespace (imported there at module scope), no real
network or FastAPI app involved. The end-to-end proof against a real server
lives in `tests/test_rls_pilot_e2e.py`.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from cli.lib.pull import run_pull

POLICIED_MANIFEST = {
    "tables": {
        "orders": {
            "hash": "",
            "rows": 0,
            "size_bytes": 0,
            "query_mode": "materialized",
            "server_only": True,
            "registry_server_only": True,
        },
    },
    "data_packages": [
        {
            "id": "pkg_1",
            "slug": "pkg-1",
            "name": "Pkg",
            "tables": [
                {
                    "id": "orders",
                    "name": "orders",
                    "access_policy": True,
                    "access_policy_fingerprint": "fp1",
                    "hash": "",
                    "query_mode": "materialized",
                }
            ],
            "total_size_bytes": 0,
        }
    ],
    "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
}


@pytest.fixture(autouse=True)
def _isolate_config_dir(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "_agnes_cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))


def _canned_manifest_api_get(manifest, memory=None):
    memory = memory if memory is not None else {"mandatory": [], "approved": []}

    def _api_get(path, *args, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = lambda: None
        if path == "/api/sync/manifest":
            resp.json.return_value = manifest
        elif path == "/api/memory/bundle":
            resp.json.return_value = memory
        else:
            resp.json.return_value = {}
        return resp

    return _api_get


def _no_stream_download(path, target_path, progress_callback=None):
    raise AssertionError(f"a server_only table's parquet must never be downloaded via stream_download: {path!r}")


def _write_real_parquet(path, n=1):
    """A genuinely openable Parquet file, not just `PAR1`-flanked bytes.

    Round 7's `_is_valid_parquet` strengthening (Devin review, PR #2618)
    actually opens the footer via pyarrow, so a fixture built from fake
    magic-byte-only content no longer reads as "recoverable" the way it
    did before -- these tests need a real file to exercise the behavior
    they're testing, not the readability check itself.
    """
    import duckdb

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect()
    try:
        conn.execute(f"COPY (SELECT range AS id FROM range({n})) TO '{path}' (FORMAT PARQUET)")
    finally:
        conn.close()


class TestAutoSnapshotFetchesOnFirstPull:
    def test_no_local_copy_triggers_auto_snapshot(self, tmp_path, monkeypatch):
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        table = pa.table({"id": [1, 2, 3], "country": ["CZ", "CZ", "CZ"]})
        estimate_calls = []
        scan_calls = []

        def _estimate(path, payload):
            estimate_calls.append((path, payload))
            return {"estimated_scan_bytes": 1024}

        def _scan(path, payload):
            scan_calls.append((path, payload))
            return table, {"X-Agnes-Policy-Fingerprint": "fp1", "X-Agnes-Policy-Table-Id": "orders"}

        monkeypatch.setattr("cli.lib.pull.api_post_json", _estimate, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert estimate_calls == [("/api/v2/scan/estimate", {"table_id": "orders"})]
        assert scan_calls == [("/api/v2/scan", {"table_id": "orders"})]
        assert result.access_policy_auto_snapshots == ["orders"]
        assert result.access_policy_auto_snapshot_skipped == []
        assert result.errors == []

        parquet = tmp_path / "user" / "snapshots" / "orders.parquet"
        assert parquet.exists()

        from cli.snapshot_meta import read_meta

        meta = read_meta(tmp_path / "user" / "snapshots", "orders")
        assert meta is not None
        assert meta.name == "orders"
        assert meta.table_id == "orders"
        assert meta.rows == 3
        assert meta.policy_fingerprint == "fp1"
        assert meta.policy_table_id == "orders"

        # The bare table name resolves in the rebuilt local DuckDB — the
        # whole point of claiming the table's own name (design decision 4).
        import duckdb

        conn = duckdb.connect(str(tmp_path / "user" / "duckdb" / "analytics.duckdb"))
        try:
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
        finally:
            conn.close()

    def test_existing_local_copy_is_not_re_fetched(self, tmp_path, monkeypatch):
        """Manual-refresh-only cadence (design decision 2): a snapshot that
        already exists under the table's bare name must not be re-scanned on
        a subsequent pull."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        _write_real_parquet(snap_dir / "orders.parquet", 3)
        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="orders",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2026-01-01T00:00:00+00:00",
                effective_as_of="2026-01-01T00:00:00+00:00",
                rows=3,
                bytes_local=108,
                estimated_scan_bytes_at_fetch=1024,
                result_hash_md5="x",
                policy_fingerprint="fp1",
                policy_table_id="orders",
            ),
        )

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail_estimate(*a, **k):
            pytest.fail("must not re-estimate an existing auto-snapshot")

        def _fail_scan(*a, **k):
            pytest.fail("must not re-scan an existing auto-snapshot")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail_estimate, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail_scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.errors == []


class TestUnpolicedServerOnlyStillJustSkips:
    def test_no_access_policy_marker_never_triggers_auto_snapshot(self, tmp_path, monkeypatch):
        manifest = {
            "tables": {
                "internal_metrics": {
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "local",
                    "server_only": True,
                },
            },
            "data_packages": [],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail(*a, **k):
            pytest.fail("an unpolicied server_only table must never trigger a scan/estimate call")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert not (tmp_path / "user" / "snapshots" / "internal_metrics.parquet").exists()


class TestCostGuardSkipPath:
    def test_estimate_over_cap_skips_with_a_message_not_silently(self, tmp_path, monkeypatch):
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        monkeypatch.setattr(
            "cli.lib.pull.api_post_json",
            lambda path, payload: {"estimated_scan_bytes": 999 * 2**30},  # far over the 10 GiB default cap
            raising=False,
        )

        def _fail_scan(*a, **k):
            pytest.fail("must not run the actual scan once the estimate exceeds the cap")

        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail_scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.errors == []
        assert len(result.access_policy_auto_snapshot_skipped) == 1
        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["table"] == "orders"
        assert skipped["reason"] == "cost_cap_exceeded"
        assert "agnes snapshot create" in skipped["hint"]
        assert not (tmp_path / "user" / "snapshots" / "orders.parquet").exists()

    def test_estimate_unavailable_skips_with_a_message_not_silently(self, tmp_path, monkeypatch):
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        monkeypatch.setattr(
            "cli.lib.pull.api_post_json",
            lambda path, payload: {"estimated_scan_bytes": None},
            raising=False,
        )

        def _fail_scan(*a, **k):
            pytest.fail("must not run the actual scan when the estimate is unavailable")

        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail_scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["reason"] == "estimate_unavailable"
        assert "agnes snapshot create" in skipped["hint"]

    def test_zero_cap_disables_auto_snapshot_entirely_no_network_call(self, tmp_path, monkeypatch):
        """`0` disables the feature outright — today's plain-skip behavior,
        no estimate call, no message."""
        manifest = dict(POLICIED_MANIFEST, access_policy_auto_snapshot_max_bytes=0)
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail(*a, **k):
            pytest.fail("disabled cost guard (0) must skip without any network call")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert result.errors == []

    def test_scan_failure_is_recorded_as_a_pull_error_not_a_cost_skip(self, tmp_path, monkeypatch):
        """A genuine transport/HTTP failure fetching the slice is a pull
        error like any other failed table (exit-1-worthy) — distinct from
        the deliberate, expected cost-cap skip."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        monkeypatch.setattr(
            "cli.lib.pull.api_post_json",
            lambda path, payload: {"estimated_scan_bytes": 1024},
            raising=False,
        )

        def _boom(path, payload):
            raise RuntimeError("503 upstream unavailable")

        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _boom, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert len(result.errors) == 1
        assert result.errors[0]["table"] == "orders"


class TestManifestCarriesTheResolvedCap:
    """The CLI has no access to `instance.yaml`, so the server resolves
    `access_policies.max_bytes_per_auto_snapshot` and rides it on the
    manifest (`app.api.sync._resolve_access_policy_auto_snapshot_max_bytes`).
    """

    def test_default_is_ten_gib(self, monkeypatch):
        from app.api.sync import _resolve_access_policy_auto_snapshot_max_bytes

        monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *args, **kwargs: kwargs.get("default"),
        )
        assert _resolve_access_policy_auto_snapshot_max_bytes() == 10 * 2**30

    def test_zero_disables(self, monkeypatch):
        from app.api.sync import _resolve_access_policy_auto_snapshot_max_bytes

        monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *args, **kwargs: 0 if args[-1] == "max_bytes_per_auto_snapshot" else kwargs.get("default"),
        )
        assert _resolve_access_policy_auto_snapshot_max_bytes() == 0

    def test_non_numeric_falls_back_to_the_switchs_own_default_rather_than_raising(self, monkeypatch):
        """A malformed operator value must never break every subsequent
        `agnes pull`. Resolution now goes through `app.switches.switch_value`
        (the single env var > server-config overlay > instance.yaml > default
        path every switch shares), whose own `kind="int"` coercion already
        falls back to the switch's declared default (10 GiB, i.e. auto-snapshot
        stays enabled at the normal cap) on a non-numeric value -- not to `0`
        (disabled). This mirrors every other int switch's behavior rather than
        inventing a bespoke "invalid -> disabled" rule for this one.
        """
        from app.api.sync import _resolve_access_policy_auto_snapshot_max_bytes

        monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *args, **kwargs: (
                "not-a-number" if args[-1] == "max_bytes_per_auto_snapshot" else kwargs.get("default")
            ),
        )
        assert _resolve_access_policy_auto_snapshot_max_bytes() == 10 * 2**30

    def test_custom_value_is_honored(self, monkeypatch):
        from app.api.sync import _resolve_access_policy_auto_snapshot_max_bytes

        monkeypatch.setattr(
            "app.instance_config.get_value",
            lambda *args, **kwargs: 5 * 2**30 if args[-1] == "max_bytes_per_auto_snapshot" else kwargs.get("default"),
        )
        assert _resolve_access_policy_auto_snapshot_max_bytes() == 5 * 2**30


class TestDevinReviewFixes:
    """Regression coverage for the six findings from Devin's automated review
    of PR #2618 (this feature's PR): https://github.com/keboola/
    agnes-the-ai-analyst/pull/2618#pullrequestreview — see the fixes in
    `cli/lib/pull.py::_auto_snapshot_policied_table` and its call sites for
    the reasoning behind each.
    """

    def test_a_large_local_table_is_capped_by_its_known_size_not_just_the_unpriceable_scan_estimate(
        self, tmp_path, monkeypatch
    ):
        """Finding 1: `/api/v2/scan/estimate` always reports 0 for a
        local/materialized row (no billable upstream scan to price), which
        must not be read as "free" — the manifest's own `size_bytes` bounds
        what the fetch will actually pull and write."""
        manifest = {
            "tables": {
                "orders": {
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 80 * 2**30,  # 80 GiB, over the 10 GiB default cap
                    "query_mode": "materialized",
                    "server_only": True,
                    "registry_server_only": True,
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders",
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 0,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json",
            lambda path, payload: {"estimated_scan_bytes": 0},  # what the real endpoint reports for local/materialized
            raising=False,
        )

        def _fail_scan(*a, **k):
            pytest.fail("must not run the actual scan once the known table size exceeds the cap")

        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail_scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["reason"] == "cost_cap_exceeded"
        assert skipped["estimated_scan_bytes"] == 80 * 2**30

    def test_an_orphaned_metadata_sidecar_with_no_parquet_is_recoverable(self, tmp_path, monkeypatch):
        """Finding 2: metadata and parquet are separate files. A sidecar
        outliving a deleted/never-written parquet must not be read as
        "already have a copy" forever — it must re-fetch."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="orders",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2026-01-01T00:00:00+00:00",
                effective_as_of="2026-01-01T00:00:00+00:00",
                rows=3,
                bytes_local=108,
                estimated_scan_bytes_at_fetch=1024,
                result_hash_md5="x",
                policy_fingerprint="fp1",
                policy_table_id="orders",
            ),
        )
        # No matching .parquet written -- the orphaned-sidecar case.

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert (snap_dir / "orders.parquet").exists()

    def test_corrupt_metadata_json_does_not_abort_the_whole_pull(self, tmp_path, monkeypatch):
        """Finding 4: `read_meta` (unlike `list_snapshots`) doesn't catch
        malformed JSON. One damaged sidecar must not abort every other
        table's pull -- it must read as "no usable copy" and re-fetch."""
        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        (snap_dir / "orders.meta.json").write_text("{not valid json", encoding="utf-8")

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert result.errors == []

    def test_a_table_that_just_turned_policied_gets_its_fresh_auto_snapshot_visible_not_blocked(
        self, tmp_path, monkeypatch
    ):
        """Finding 3: a table that was ordinarily distributed yesterday and
        turns policied + server_only today gets its old parquet pruned AND
        a fresh caller-scoped auto-snapshot fetched in the same pull -- the
        distribution-revocation block (`_blocked_snapshot_names`) must not
        then withhold the name it was just re-populated under."""
        manifest = {
            "tables": {
                "orders": {
                    "hash": "newhash",
                    "rows": 3,
                    "size_bytes": 1024,
                    "query_mode": "materialized",
                    "server_only": True,
                    "registry_server_only": True,
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders",
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "newhash",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 1024,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        # `orders` was an ordinary distributed table as of the last pull.
        parquet_dir = tmp_path / "server" / "parquet"
        parquet_dir.mkdir(parents=True)
        (parquet_dir / "orders.parquet").write_bytes(b"PAR1" + b"\x00" * 20 + b"PAR1")
        state_dir = tmp_path / "user" / "state"
        state_dir.mkdir(parents=True)
        (state_dir / "sync_state.json").write_text(
            '{"tables": {"orders": {"hash": "oldhash", "file_size_bytes": 24}}}', encoding="utf-8"
        )

        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers",
            # Fingerprint matches the manifest's "fp1" so the UNRELATED
            # policy-fingerprint staleness check (`_stale_policy_snapshot_names`)
            # doesn't also block this name -- this test isolates finding 3
            # (the distribution-revocation block), not staleness.
            lambda path, payload: (table, {"X-Agnes-Policy-Fingerprint": "fp1", "X-Agnes-Policy-Table-Id": "orders"}),
            raising=False,
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert "orders" not in (result.snapshot_views_blocked or [])

    def test_a_concurrent_winner_reads_as_success_not_an_error(self, tmp_path, monkeypatch):
        """Finding 6: two pulls can both pass the estimate check before
        either acquires `snapshot_lock`. The loser finding the winner's
        already-completed snapshot IS the desired outcome (a local copy
        exists) and must not be reported as a pull error."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )

        def _scan_but_another_process_wins_first(path, payload):
            # Simulate a concurrent writer landing its snapshot between this
            # call's estimate check and its own scan-lock acquisition.
            _write_real_parquet(snap_dir / "orders.parquet", 1)
            write_meta(
                snap_dir,
                SnapshotMeta(
                    name="orders",
                    table_id="orders",
                    select=None,
                    where=None,
                    limit=None,
                    order_by=None,
                    fetched_at="2026-01-01T00:00:00+00:00",
                    effective_as_of="2026-01-01T00:00:00+00:00",
                    rows=1,
                    bytes_local=28,
                    estimated_scan_bytes_at_fetch=1024,
                    result_hash_md5="x",
                    policy_fingerprint="fp1",
                    policy_table_id="orders",
                ),
            )
            return pa.table({"id": [1], "country": ["CZ"]}), {}

        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", _scan_but_another_process_wins_first, raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        # A local copy exists (the desired outcome) -- but THIS run did not
        # fetch it, so it must not be counted in `access_policy_auto_snapshots`
        # (round 2 finding 2: the earlier fix only addressed "not an error",
        # not "not falsely counted as fetched by this run").
        assert result.access_policy_auto_snapshots == []
        assert result.errors == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert (snap_dir / "orders.parquet").exists()

    def test_the_final_parquet_is_never_a_partial_file_on_disk(self, tmp_path, monkeypatch):
        """Finding 5: a crash mid-write must never leave a partial parquet
        visible at the final path a concurrent reader's DuckDB view globs --
        the atomic-publish protocol (temp file + os.replace) applies here
        exactly as it does to every other new parquet-writing path."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )

        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        import pyarrow.parquet as pq

        original_write_table = pq.write_table
        written_paths = []

        def _write_then_blow_up(tbl, path, *a, **k):
            written_paths.append(str(path))
            original_write_table(tbl, path, *a, **k)
            raise RuntimeError("simulated crash mid-write")

        monkeypatch.setattr("pyarrow.parquet.write_table", _write_then_blow_up)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        final_path = tmp_path / "user" / "snapshots" / "orders.parquet"
        assert not final_path.exists(), "a crash mid-write must not leave a partial file at the final path"
        # The write happened somewhere OTHER than the final path (the temp
        # staging file the atomic-publish protocol writes through).
        assert written_paths and written_paths[0] != str(final_path)
        assert result.access_policy_auto_snapshots == []
        assert any(e.get("table") == "orders" for e in result.errors)


class TestDevinReviewRound2Fixes:
    """Regression coverage for the round-2 Devin review findings on this
    same PR (#2618), surfaced by the round-1 fixes above."""

    def test_a_display_name_that_differs_from_the_registry_id_still_resolves(self, tmp_path, monkeypatch):
        """Finding 1: the flat manifest key (used for the local parquet
        stem) is the registry NAME, but the scan endpoints resolve
        `table_id` via an id-only registry lookup. The registry ID, not
        the name, must be what's sent over the wire."""
        manifest = {
            "tables": {
                "orders": {  # the display NAME -- this is what `tid` will be
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "materialized",
                    "server_only": True,
                    "registry_server_only": True,
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders_2026",  # the registry ID -- differs from the name
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 0,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        sent_ids = []

        def _estimate(path, payload):
            sent_ids.append(payload["table_id"])
            return {"estimated_scan_bytes": 1024}

        def _scan(path, payload):
            sent_ids.append(payload["table_id"])
            return pa.table({"id": [1], "country": ["CZ"]}), {}

        monkeypatch.setattr("cli.lib.pull.api_post_json", _estimate, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        # The registry ID went over the wire, both times...
        assert sent_ids == ["orders_2026", "orders_2026"]
        # ...but the local artifact still claims the DISPLAY NAME, exactly
        # like an ordinarily-distributed table's parquet stem does.
        assert result.access_policy_auto_snapshots == ["orders"]
        assert (tmp_path / "user" / "snapshots" / "orders.parquet").exists()

    def test_a_failed_metadata_write_does_not_strand_a_mismatched_parquet(self, tmp_path, monkeypatch):
        """Finding 3: if `write_meta` fails after the parquet is already
        committed, the new parquet must not be left paired with stale (or
        no) metadata -- `_has_recoverable_local_snapshot` checks each file
        independently and would otherwise accept the mismatched pair."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        # A stale-but-individually-valid OLD metadata sidecar (no matching
        # parquet yet -- this run will write a fresh one).
        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="orders",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2020-01-01T00:00:00+00:00",
                effective_as_of="2020-01-01T00:00:00+00:00",
                rows=1,
                bytes_local=1,
                estimated_scan_bytes_at_fetch=1,
                result_hash_md5="stale",
                policy_fingerprint="old-fp",
                policy_table_id="orders",
            ),
        )

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        def _fail_write_meta(*a, **k):
            raise OSError("simulated permission error writing metadata")

        monkeypatch.setattr("cli.lib.pull.write_meta", _fail_write_meta, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert any(e.get("table") == "orders" for e in result.errors)
        # The freshly-committed parquet must NOT survive the failed
        # metadata write -- otherwise it would sit there paired with the
        # STALE 2020 metadata (or, after a manual cleanup, no metadata at
        # all), and `_has_recoverable_local_snapshot` would wrongly accept
        # the mismatched pair on the next pull.
        assert not (snap_dir / "orders.parquet").exists()

    def test_a_local_tables_skip_hint_reports_the_known_size_not_the_unpriceable_zero_estimate(
        self, tmp_path, monkeypatch
    ):
        """Finding 4/analysis 1: the skip-info dict and the human-facing
        hint must report the SAME number. A large local/materialized table
        (scan_bytes == 0, known_size_bytes over the cap) must not have its
        hint claim "0 bytes exceeded the cap"."""
        manifest = {
            "tables": {
                "orders": {
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 80 * 2**30,
                    "query_mode": "materialized",
                    "server_only": True,
                    "registry_server_only": True,
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders",
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 0,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 0}, raising=False
        )

        def _fail_scan(*a, **k):
            pytest.fail("must not run the actual scan once the known table size exceeds the cap")

        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail_scan, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["estimated_scan_bytes"] == 80 * 2**30
        assert "(0 bytes)" not in skipped["hint"]
        assert f"({80 * 2**30:,} bytes)" in skipped["hint"]


class TestDevinReviewRound3Fixes:
    """Regression coverage for the round-3 Devin review findings on this
    same PR (#2618)."""

    def test_dry_run_reports_the_policied_candidates_it_discovered(self, tmp_path, monkeypatch):
        """Finding: `--dry-run` already walks the manifest and discovers
        policied auto-snapshot candidates (no network call, no disk write)
        but returned before ever reporting them."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail(*a, **k):
            pytest.fail("dry-run must never call the network")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path, dry_run=True)

        assert result.access_policy_auto_snapshot_candidates == ["orders"]
        assert result.access_policy_auto_snapshots == []
        assert not (tmp_path / "user" / "snapshots" / "orders.parquet").exists()

    def test_a_write_failure_inside_atomic_publish_never_touches_a_preserved_prior_parquet(self, tmp_path, monkeypatch):
        """Finding: a snapshot can have a structurally valid parquet paired
        with missing/malformed metadata -- `_has_recoverable_local_snapshot`
        then schedules a replacement. If the WRITE itself fails (before
        `atomic_publish` commits anything), the prior parquet `atomic_publish`
        deliberately preserved must survive -- the unconditional unlink from
        an earlier fix would have deleted it by mistake."""
        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        prior_content = b"PAR1" + b"OLD-VALID-CONTENT" + b"PAR1"
        (snap_dir / "orders.parquet").write_bytes(prior_content)
        (snap_dir / "orders.meta.json").write_text("{not valid json", encoding="utf-8")  # malformed -> replaceable

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        import pyarrow.parquet as pq

        def _fail_write(*a, **k):
            raise RuntimeError("simulated write failure before atomic_publish commits")

        monkeypatch.setattr(pq, "write_table", _fail_write)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert any(e.get("table") == "orders" for e in result.errors)
        # The PRIOR parquet must survive -- atomic_publish never committed
        # anything, so there is nothing new to have replaced it, and the
        # failure-handling must not delete a file it didn't just write.
        assert (snap_dir / "orders.parquet").read_bytes() == prior_content

    def test_snapshot_meta_table_id_stores_the_registry_id_so_refresh_still_works(self, tmp_path, monkeypatch):
        """Finding: `agnes snapshot refresh <name>` sends the STORED
        `SnapshotMeta.table_id` to the same id-only scan endpoint. If that
        field held the display NAME instead of the registry ID, refresh
        would 404 even though the initial auto-fetch (which correctly sent
        the ID) succeeded."""
        manifest = {
            "tables": {
                "orders": {
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "materialized",
                    "server_only": True,
                    "registry_server_only": True,
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders_2026",
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 0,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        run_pull(server_url="http://x", token="t", workspace=tmp_path)

        from cli.snapshot_meta import read_meta

        meta = read_meta(tmp_path / "user" / "snapshots", "orders")
        assert meta is not None
        assert meta.name == "orders"  # the local view/filename stays the display name
        assert meta.table_id == "orders_2026"  # but the server lookup key is the registry id

    def test_an_unrelated_aliased_snapshot_is_neither_trusted_nor_overwritten(self, tmp_path, monkeypatch):
        """Finding (round 3): `agnes snapshot create customers --as orders`
        legitimately leaves `orders.parquet`/`orders.meta.json` describing
        `customers`. If `orders` later becomes an access-policied
        server_only table, that unrelated-but-structurally-valid pair must
        NOT be mistaken for the table's own auto-snapshot -- serving
        `customers` rows under the `orders` name forever.

        Finding (round 4): the fix for the above must not itself become a
        silent-data-loss bug -- `agnes pull` must not overwrite the
        analyst's deliberately-named alias either. The manual command
        itself refuses to replace an existing name without `--force`
        (`cli/commands/snapshot.py::create_cmd`); auto-snapshot honors the
        same rule: refuse, leave the alias untouched, and report an
        advisory skip naming the collision and the manual resolution path.
        """
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        _write_real_parquet(snap_dir / "orders.parquet", 1)
        alias_content = (snap_dir / "orders.parquet").read_bytes()
        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="customers",  # an unrelated source table, via --as
                select=["id"],
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2026-01-01T00:00:00+00:00",
                effective_as_of="2026-01-01T00:00:00+00:00",
                rows=1,
                bytes_local=28,
                estimated_scan_bytes_at_fetch=1,
                result_hash_md5="x",
            ),
        )

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail(*a, **k):
            pytest.fail("must not call the network for a name occupied by an unrelated snapshot")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        # Neither silently trusted (round 3) nor silently overwritten
        # (round 4) -- an explicit, advisory skip instead.
        assert result.access_policy_auto_snapshots == []
        assert result.errors == []
        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["table"] == "orders"
        assert skipped["reason"] == "name_occupied"
        assert "agnes snapshot create" in skipped["hint"]

        # The analyst's alias survives untouched.
        from cli.snapshot_meta import read_meta

        assert (snap_dir / "orders.parquet").read_bytes() == alias_content
        meta = read_meta(snap_dir, "orders")
        assert meta.table_id == "customers"
        assert meta.rows == 1

    def test_tables_updated_counts_a_successful_auto_snapshot(self, tmp_path, monkeypatch):
        """Finding: `tables_updated` is supposed to say how many tables
        actually changed on disk this pull. A pull that only installs
        policied tables must not report "0 tables updated" despite writing
        a fresh parquet."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert result.tables_updated == 1


class TestDevinReviewRound4Fixes:
    """Regression coverage for the round-4 Devin review findings on this
    same PR (#2618)."""

    def test_an_unwritable_snapshot_directory_is_a_per_table_error_not_a_crash(self, tmp_path, monkeypatch):
        """Finding: `snap_dir.mkdir()`/`snapshot_lock()` sat outside every
        per-table exception boundary, so a filesystem failure there raised
        straight out of `run_pull`, aborting every other table's pull and
        the view rebuild -- instead of reading as a genuine per-table
        error like an estimate/scan network failure."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        from pathlib import Path

        real_mkdir = Path.mkdir

        def _fail_mkdir_for_snapshots_only(self, *a, **k):
            if self.name == "snapshots":
                raise PermissionError("simulated read-only snapshots directory")
            return real_mkdir(self, *a, **k)

        # Every OTHER `mkdir` call `run_pull` makes along the way (parquet
        # dir, state dir, etc.) must keep working normally -- only the
        # specific `user/snapshots` directory this test cares about fails.
        monkeypatch.setattr(Path, "mkdir", _fail_mkdir_for_snapshots_only)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert any(e.get("table") == "orders" for e in result.errors)
        # The rest of the pull (sync state, rules, etc.) still ran to
        # completion -- `run_pull` itself did not raise.
        assert result.duration_s >= 0

    def test_tables_via_app_counts_a_successful_auto_snapshot(self, tmp_path, monkeypatch):
        """Finding: an auto-snapshot is fetched through the app-served scan
        route, same as a partitioned table's parts -- `tables_via_app`
        must stay a true breakdown of `tables_updated`, not just of
        ordinary signed-URL downloads."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert result.tables_via_app == 1


class TestDevinReviewRound5Fixes:
    """Regression coverage for the round-5 Devin review findings on this
    same PR (#2618)."""

    def test_an_unsubscribed_available_packages_policied_table_never_auto_snapshots(self, tmp_path, monkeypatch):
        """Finding: `server_only=True` on the flat manifest entry is an OR
        of two different things -- the registry row genuinely being
        server_only (an access policy interlock), vs. this caller simply
        not having subscribed to an auto-membership package yet
        (`entry.materialized=False`). Only the FIRST is a real "never
        distributable, auto-snapshot instead" situation; an unsubscribed
        table must get NO local copy in any form, including a filtered
        auto-snapshot."""
        manifest = {
            "tables": {
                "orders": {
                    "hash": "",
                    "rows": 0,
                    "size_bytes": 0,
                    "query_mode": "materialized",
                    "server_only": True,  # OR'd true because unsubscribed...
                    "registry_server_only": False,  # ...but NOT intrinsically server_only
                },
            },
            "data_packages": [
                {
                    "id": "pkg_1",
                    "slug": "pkg-1",
                    "name": "Pkg",
                    "tables": [
                        {
                            "id": "orders",
                            "name": "orders",
                            "access_policy": True,
                            "access_policy_fingerprint": "fp1",
                            "hash": "",
                            "query_mode": "materialized",
                        }
                    ],
                    "total_size_bytes": 0,
                }
            ],
            "access_policy_auto_snapshot_max_bytes": 10 * 2**30,
        }
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(manifest), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)

        def _fail(*a, **k):
            pytest.fail("an unsubscribed available package's policied table must never trigger a scan/estimate call")

        monkeypatch.setattr("cli.lib.pull.api_post_json", _fail, raising=False)
        monkeypatch.setattr("cli.lib.pull.api_post_arrow_with_headers", _fail, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert not (tmp_path / "user" / "snapshots" / "orders.parquet").exists()

    def test_a_raced_name_collision_is_an_advisory_skip_not_a_pull_error(self, tmp_path, monkeypatch):
        """Finding: the discovery-time collision check classifies
        `name_occupied` as an advisory skip, but the SAME reason from the
        in-lock recheck (a manual snapshot claims the name between
        discovery and lock acquisition) used to fall through to the
        generic error branch instead -- despite the existing snapshot
        having been safely preserved either way."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )

        def _scan_but_a_manual_alias_wins_first(path, payload):
            # Simulate a concurrent `agnes snapshot create customers --as
            # orders` landing between this call's discovery-time check
            # (which saw nothing at "orders") and its own lock acquisition.
            write_meta(
                snap_dir,
                SnapshotMeta(
                    name="orders",
                    table_id="customers",
                    select=["id"],
                    where=None,
                    limit=None,
                    order_by=None,
                    fetched_at="2026-01-01T00:00:00+00:00",
                    effective_as_of="2026-01-01T00:00:00+00:00",
                    rows=1,
                    bytes_local=28,
                    estimated_scan_bytes_at_fetch=1,
                    result_hash_md5="x",
                ),
            )
            _write_real_parquet(snap_dir / "orders.parquet", 1)
            return pa.table({"id": [1], "country": ["CZ"]}), {}

        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", _scan_but_a_manual_alias_wins_first, raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.errors == []
        skipped = result.access_policy_auto_snapshot_skipped[0]
        assert skipped["table"] == "orders"
        assert skipped["reason"] == "name_occupied"

    def test_write_meta_is_atomic(self, tmp_path):
        """Finding (analysis): the sidecar JSON write goes through the same
        atomic-publish protocol as the parquet next to it -- a crash
        mid-write must never leave a partial/malformed `*.meta.json` at
        the final path."""
        from cli.snapshot_meta import SnapshotMeta, write_meta

        snap_dir = tmp_path / "snapshots"
        meta = SnapshotMeta(
            name="orders",
            table_id="orders",
            select=None,
            where=None,
            limit=None,
            order_by=None,
            fetched_at="2026-01-01T00:00:00+00:00",
            effective_as_of="2026-01-01T00:00:00+00:00",
            rows=1,
            bytes_local=1,
            estimated_scan_bytes_at_fetch=1,
            result_hash_md5="x",
        )

        write_meta(snap_dir, meta)
        final_path = snap_dir / "orders.meta.json"
        assert final_path.exists()
        # No leftover temp file after a clean publish.
        assert list(snap_dir.glob("*.tmp")) == []

        import json as json_module

        with final_path.open() as f:
            assert json_module.load(f)["name"] == "orders"


class TestDevinReviewRound6Fixes:
    """Regression coverage for the round-6 Devin review findings on this
    same PR (#2618)."""

    def test_a_truncated_scan_response_is_refused_not_silently_stored(self, tmp_path, monkeypatch):
        """Finding: `/api/v2/scan` silently truncates near
        `api.scan.max_result_bytes` (2 GiB default), independent of and
        often smaller than this feature's own cost cap (up to 10 GiB).
        Passing the cost check is not the same as getting the whole table
        back -- a truncated response must never be published as if it
        were complete."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers",
            lambda path, payload: (table, {"X-Agnes-Scan-Truncated": "1"}),
            raising=False,
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert result.access_policy_auto_snapshot_skipped == []
        assert any(e.get("table") == "orders" for e in result.errors)
        assert not (tmp_path / "user" / "snapshots" / "orders.parquet").exists()

    def test_an_untruncated_scan_response_is_unaffected(self, tmp_path, monkeypatch):
        """A response with no truncation header (the ordinary case) is
        published exactly as before -- this is a regression guard against
        the truncation check misfiring on a normal fetch."""
        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]
        assert result.errors == []


class TestDevinReviewRound7Fixes:
    """Regression coverage for the round-7 Devin review findings on this
    same PR (#2618)."""

    def test_a_corrupt_footer_with_intact_magic_bytes_is_not_treated_as_recoverable(self, tmp_path, monkeypatch):
        """Finding: the old magic-byte-only check proved a file starts and
        ends like Parquet, but corruption between those two markers can
        leave both intact while DuckDB refuses to open the file --
        `_is_valid_parquet` must actually confirm the footer is readable,
        or a corrupted snapshot blocks recovery forever."""
        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        # Real PAR1 markers, garbage in between -- not a real parquet file.
        (snap_dir / "orders.parquet").write_bytes(b"PAR1" + b"\xde\xad\xbe\xef" * 10 + b"PAR1")
        from cli.snapshot_meta import SnapshotMeta, write_meta

        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="orders",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2026-01-01T00:00:00+00:00",
                effective_as_of="2026-01-01T00:00:00+00:00",
                rows=1,
                bytes_local=1,
                estimated_scan_bytes_at_fetch=1,
                result_hash_md5="x",
                policy_fingerprint="fp1",
                policy_table_id="orders",
            ),
        )

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == ["orders"]

    def test_a_failed_metadata_write_restores_the_valid_prior_parquet(self, tmp_path, monkeypatch):
        """Finding: replacing a structurally-valid parquet that merely had
        invalid metadata, then failing to write the new metadata, must
        restore the PRIOR valid parquet -- not delete the (now orphaned)
        replacement and leave nothing on disk."""
        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        _write_real_parquet(snap_dir / "orders.parquet", 5)  # a valid PRIOR snapshot
        prior_content = (snap_dir / "orders.parquet").read_bytes()
        (snap_dir / "orders.meta.json").write_text("{not valid json", encoding="utf-8")  # invalid -> replaceable

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1], "country": ["CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        def _fail_write_meta(*a, **k):
            raise OSError("simulated disk-full writing metadata")

        monkeypatch.setattr("cli.lib.pull.write_meta", _fail_write_meta, raising=False)

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        assert result.access_policy_auto_snapshots == []
        assert any(e.get("table") == "orders" for e in result.errors)
        # The PRIOR valid parquet is back -- neither lost nor left paired
        # with the still-broken metadata.
        assert (snap_dir / "orders.parquet").read_bytes() == prior_content
        # No leftover backup file.
        assert list(snap_dir.glob("*.round7-backup.*.tmp")) == []


class TestDevinReviewRound8Fixes:
    """Regression coverage for the round-8 Devin review finding on this
    same PR (#2618)."""

    def test_an_orphaned_backup_from_a_crashed_replacement_is_self_healed(self, tmp_path, monkeypatch):
        """Finding: a process killed between moving the prior parquet aside
        and completing its replacement leaves an orphaned
        `*.round7-backup.<pid>.tmp` file with nothing at the final path --
        simulating exactly that crash state and then running a plain pull
        must restore the backup instead of leaving it stranded forever.

        Round 9 moved recovery to run only under `snapshot_lock` (fixing a
        race where recovering it earlier, from a bare identity check made
        during candidate discovery, could steal a DIFFERENT process's
        still-in-flight backup). Candidate discovery therefore no longer
        knows about the orphan up front and still queues the table for a
        fetch attempt -- the estimate/scan calls DO run, but recovery
        happens before the fetched result is ever published, so it's
        discarded once the restored backup is recognized as the table's
        own already-usable copy: the analyst pays one wasted round trip on
        the pull that recovers, never a lost snapshot."""
        snap_dir = tmp_path / "user" / "snapshots"
        snap_dir.mkdir(parents=True)
        _write_real_parquet(snap_dir / "orders.parquet", 5)
        prior_content = (snap_dir / "orders.parquet").read_bytes()
        from cli.snapshot_meta import SnapshotMeta, write_meta

        write_meta(
            snap_dir,
            SnapshotMeta(
                name="orders",
                table_id="orders",
                select=None,
                where=None,
                limit=None,
                order_by=None,
                fetched_at="2026-01-01T00:00:00+00:00",
                effective_as_of="2026-01-01T00:00:00+00:00",
                rows=5,
                bytes_local=1,
                estimated_scan_bytes_at_fetch=1,
                result_hash_md5="x",
                policy_fingerprint="fp1",
                policy_table_id="orders",
            ),
        )
        # Simulate the crash: the final path is gone, an orphaned backup
        # (matching the exact naming scheme `_auto_snapshot_policied_table`
        # uses) holds the prior content instead.
        (snap_dir / "orders.parquet").rename(snap_dir / "orders.parquet.round7-backup.99999.tmp")

        monkeypatch.setattr("cli.lib.pull.api_get", _canned_manifest_api_get(POLICIED_MANIFEST), raising=False)
        monkeypatch.setattr("cli.lib.pull.stream_download", _no_stream_download, raising=False)
        monkeypatch.setattr(
            "cli.lib.pull.api_post_json", lambda path, payload: {"estimated_scan_bytes": 1024}, raising=False
        )
        table = pa.table({"id": [1, 2], "country": ["CZ", "CZ"]})
        monkeypatch.setattr(
            "cli.lib.pull.api_post_arrow_with_headers", lambda path, payload: (table, {}), raising=False
        )

        result = run_pull(server_url="http://x", token="t", workspace=tmp_path)

        # Recovered and recognized as this table's own copy -- not counted
        # as newly fetched (the freshly-scanned table is discarded).
        assert result.access_policy_auto_snapshots == []
        assert result.errors == []
        assert (snap_dir / "orders.parquet").read_bytes() == prior_content
        assert list(snap_dir.glob("*.round7-backup.*.tmp")) == []


class TestDevinReviewRound9Fixes:
    """Regression coverage for the round-9 Devin review finding on this
    same PR (#2618)."""

    def test_identity_checks_never_touch_an_orphaned_backup_without_the_lock(self, tmp_path):
        """Finding: recovering an orphaned backup from a bare identity
        check (as round 8 did, reachable from candidate discovery BEFORE
        any lock is held) can steal a DIFFERENT process's still-in-flight
        backup while that process is mid-swap. `_has_recoverable_local_
        snapshot` / `_local_snapshot_occupied_by_another_table` (both
        built on `_local_snapshot_identity`) must never move a backup
        file themselves -- only `_auto_snapshot_policied_table`'s own
        locked section may, via a separate, explicit call."""
        from cli.lib.pull import _has_recoverable_local_snapshot, _local_snapshot_occupied_by_another_table

        snap_dir = tmp_path / "snapshots"
        snap_dir.mkdir(parents=True)
        _write_real_parquet(snap_dir / "orders.parquet.round7-backup.12345.tmp", 3)
        backup_content = (snap_dir / "orders.parquet.round7-backup.12345.tmp").read_bytes()

        # Neither check -- called exactly as candidate discovery calls
        # them, with no lock held -- may touch the backup.
        assert _has_recoverable_local_snapshot(snap_dir, "orders", expected_registry_id="orders") is False
        assert _local_snapshot_occupied_by_another_table(snap_dir, "orders", "orders") is False

        assert not (snap_dir / "orders.parquet").exists()
        assert (snap_dir / "orders.parquet.round7-backup.12345.tmp").read_bytes() == backup_content
