"""Nightly app-owned-tables compaction sweep — ``POST /api/data-apps/compact-tables``
(task G, data-apps write-back path).

Lives under ``tests/db_pg/`` (not top-level, despite the plan's working
filename) because the real merge/skip/lock-busy behavior needs a real
Postgres backend — ``data_app_tables`` is PG-only (A3 ratchet, see
``CLAUDE.md`` -> "Dual-backend discipline") — which means this file needs
this directory's own ``state_backend``/``seeded_app_both``/``pg_engine``
fixtures. The RBAC/feature-gate/typed-501 contract at the bottom runs
against the DEFAULT (DuckDB-backed) app fixture from the top-level
``tests/conftest.py`` (reachable from here too, since pytest fixture
resolution walks up the directory tree), mirroring
``tests/test_data_app_tables_endpoint_duckdb.py``'s shape for the sibling
task C routes.
"""

from __future__ import annotations

import fcntl
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _write_data_apps_config(data_dir, **overrides) -> None:
    from app import instance_config

    cfg = {"enabled": True, **overrides}
    state_dir = data_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": cfg}))
    instance_config._instance_config = None


_PART_RE = re.compile(r"^(?P<ts>\d{8}T\d{6,12}Z)-(?P<uuid>[0-9a-f]{8})\.parquet$")


def _backdate_part(path: Path, hours: int) -> Path:
    """Rewrite a part's embedded timestamp to ``hours`` in the past, keeping
    its uuid8 suffix — the on-disk equivalent of "this part was written a
    while ago", for `compact_parts`'s age-based candidate selection.
    """
    m = _PART_RE.match(path.name)
    assert m, f"unexpected part filename shape: {path.name}"
    old_ts = (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y%m%dT%H%M%S%f") + "Z"
    new_path = path.with_name(f"{old_ts}-{m.group('uuid')}.parquet")
    path.rename(new_path)
    return new_path


@pytest.fixture
def env(state_backend, seeded_app_both, data_app_table_rebuilds):
    """``seeded_app_both`` plus data_apps enabled and one seeded app
    (``compactapp``) owned by ``admin1`` — PG-only: the fixture itself skips
    the DuckDB param, so every test that depends on it inherits the skip.
    """
    if state_backend != "pg":
        pytest.skip("data_app_tables is PG-only — see TestFeatureGateAndDuckDbFailsClean below")

    _write_data_apps_config(seeded_app_both["data_dir"])

    from src.repositories import data_apps_repo

    app_id = data_apps_repo().create(slug="compactapp", name="Compact App", owner_user_id="admin1")

    return {**seeded_app_both, "app_id": app_id, "slug": "compactapp", "run_owed_rebuilds": data_app_table_rebuilds}


def _declare(env, table: str) -> dict:
    resp = env["client"].put(
        f"/api/data-apps/{env['slug']}/tables/{table}",
        json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
        headers=_auth(env["admin_token"]),
    )
    assert resp.status_code == 201, resp.text
    _settle_owed_rebuilds(env)
    return resp.json()


def _append(env, table: str, value: str) -> None:
    resp = env["client"].post(
        f"/api/data-apps/{env['slug']}/tables/{table}/rows",
        json={"rows": [{"q1": value}]},
        headers=_auth(env["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    _settle_owed_rebuilds(env)


def _settle_owed_rebuilds(env) -> None:
    from src.data_apps import tables_service

    env["run_owed_rebuilds"]()
    deadline = time.monotonic() + 10
    while tables_service.pending_rebuild_sources() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert tables_service.pending_rebuild_sources() == []


def _source_dir_and_view(env, table: str) -> tuple[Path, str]:
    from src.data_apps import tables as tables_mod
    from src.data_apps import tables_service

    view = tables_mod.view_name_for(env["slug"], table)
    source = tables_mod.source_name_for(env["app_id"])
    return tables_service._source_dir(source), view


class TestCompaction:
    def test_merges_old_parts_leaves_fresh_part_and_row_count_unchanged(self, env):
        from src.data_apps import tables_store

        _declare(env, "answers")
        for i in range(4):
            _append(env, "answers", f"row-{i}")

        source_dir, view = _source_dir_and_view(env, "answers")
        parts = tables_store.list_parts(source_dir, view)
        assert len(parts) == 4
        # Backdate 3 of the 4 parts; leave the 4th fresh.
        for p in parts[:3]:
            _backdate_part(p, 48)

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["rebuilt"] is True
        assert body["errors"] == []
        assert len(body["compacted"]) == 1
        assert body["compacted"][0]["view"] == view
        assert body["compacted"][0]["row_count"] == 4

        remaining = tables_store.list_parts(source_dir, view)
        assert len(remaining) == 2, remaining  # 1 untouched fresh part + 1 compact-* part
        assert any(p.name.startswith("compact-") for p in remaining)
        assert any(not p.name.startswith("compact-") for p in remaining)
        assert (source_dir / "data" / view / "_schema.parquet").exists()

        show = env["client"].get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))
        assert show.status_code == 200, show.text
        assert show.json()["row_count"] == 4, "compaction must never lose rows"
        assert show.json()["part_count"] == 2

    def test_second_call_has_nothing_to_do(self, env):
        from src.data_apps import tables_store

        _declare(env, "answers")
        for i in range(4):
            _append(env, "answers", f"row-{i}")
        source_dir, view = _source_dir_and_view(env, "answers")
        for p in tables_store.list_parts(source_dir, view)[:3]:
            _backdate_part(p, 48)

        first = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert first.status_code == 200, first.text
        assert first.json()["rebuilt"] is True

        second = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert second.status_code == 200, second.text
        body = second.json()
        assert body["compacted"] == []
        assert body["rebuilt"] is False

    def test_oversized_table_is_skipped_not_compacted(self, env):
        _declare(env, "answers")
        _append(env, "answers", "hello")
        _write_data_apps_config(env["data_dir"], tables_compact_max_bytes=1)

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == []
        assert body["rebuilt"] is False
        assert len(body["skipped"]) == 1
        assert body["skipped"][0]["reason"] == "too_large"

    def test_lock_busy_table_is_skipped_not_errored(self, env):
        _declare(env, "answers")
        _append(env, "answers", "hello")
        source_dir, view = _source_dir_and_view(env, "answers")

        lock_path = source_dir / ".locks" / f"{view}.lock"
        assert lock_path.exists()
        with open(lock_path, "w") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == []
        assert body["errors"] == []
        assert len(body["skipped"]) == 1
        assert body["skipped"][0]["reason"] == "lock_busy"

    def test_a_non_admin_is_refused(self, env):
        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["analyst_token"]))
        assert resp.status_code == 403


class TestFeatureGateAndDuckDbFailsClean:
    """Not "does not work" — fails in the ONE documented way the parity
    sweeps' ``assert_pg_only_exemptions_fail_clean`` accepts, for a caller
    who has already cleared RBAC (``require_admin``).
    """

    @pytest.fixture(autouse=True)
    def _pin_duckdb_backend(self, duckdb_backend_pinned):
        """Resolve DuckDB regardless of a `tests/db_pg/` test having run
        earlier in this worker process (issue #1658)."""

    def test_disabled_returns_404(self, seeded_app):
        resp = seeded_app["client"].post("/api/data-apps/compact-tables", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"] == "data_apps_disabled"

    def test_duckdb_backend_answers_a_typed_501(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        from app import instance_config

        instance_config._instance_config = None
        try:
            resp = seeded_app["client"].post("/api/data-apps/compact-tables", headers=_auth(seeded_app["admin_token"]))
            assert resp.status_code == 501, resp.text
            assert resp.json()["error"] == "requires_postgres_backend"
        finally:
            instance_config._instance_config = None


class TestCapUsesLockedFilesystemState:
    def test_oversize_on_disk_is_skipped_even_when_the_counter_is_small(self, env, monkeypatch):
        """The stored `size_bytes` counter can lag the files (best-effort
        `_meta`/stats refreshes); the cap must gate on what the merge would
        actually read, measured under the table lock (Devin review on #2397)."""
        from src.data_apps import tables_store

        _declare(env, "answers")
        for i in range(3):
            _append(env, "answers", f"v{i}")
        source_dir, view = _source_dir_and_view(env, "answers")
        for part in tables_store.list_parts(source_dir, view):
            _backdate_part(part, hours=48)
        _write_data_apps_config(env["data_dir"], tables_compact_max_bytes=10_000_000)
        monkeypatch.setattr(tables_store, "dir_size_bytes", lambda sd, v: 10_000_001)

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == []
        assert any(s["reason"] == "too_large" for s in body["skipped"]), body


class TestSweepFinishesAnInterruptedMerge:
    def test_recovery_resyncs_stats_even_when_nothing_is_old_enough_to_merge(self, env):
        """Devin review on #2397 (round 6): a compaction that crashed after
        publishing its merged part is finished by the next sweep, and the
        declaration's counters are recounted right away — even though the
        sweep itself then has nothing to compact (every remaining part is
        fresh)."""
        import json as _json

        from src.data_apps import tables_store as ts

        _declare(env, "answers")
        for v in ("a", "b", "c"):
            _append(env, "answers", v)
        source_dir, view = _source_dir_and_view(env, "answers")
        table_dir = source_dir / "data" / view
        parts = sorted(ts.list_parts(source_dir, view))
        merged = table_dir / "compact-20260101T000000Z-deadbeef.parquet"
        merged.write_bytes(parts[0].read_bytes())
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)
        (staging / f"{merged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": merged.name, "candidates": [parts[0].name, parts[1].name]})
        )

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == [], "nothing old enough to merge"
        (skipped,) = [s for s in body["skipped"] if s["view"] == view]
        assert skipped["recovered"] is True
        assert not parts[0].exists() and not parts[1].exists()

        row_count, size_bytes, part_count = ts.recount(source_dir, view)
        listing = env["client"].get(f"/api/data-apps/{env['slug']}/tables", headers=_auth(env["admin_token"]))
        (row,) = [t for t in listing.json()["tables"] if t["view_name"] == view]
        assert (row["row_count"], row["size_bytes"], row["part_count"]) == (row_count, size_bytes, part_count)
        assert part_count == 2, "merged (stand-in for a+b) + c"


class TestUnrecoverableManifestSurfacesInTheSweep:
    def test_the_table_is_reported_as_an_error_and_left_untouched(self, env):
        from src.data_apps import tables_store as ts

        _declare(env, "answers")
        for v in ("a", "b"):
            _append(env, "answers", v)
        source_dir, view = _source_dir_and_view(env, "answers")
        parts = sorted(ts.list_parts(source_dir, view))
        for p in parts:
            _backdate_part(p, 48)
        parts = sorted(ts.list_parts(source_dir, view))
        table_dir = source_dir / "data" / view
        merged = table_dir / "compact-20260101T000000Z-deadbeef.parquet"
        merged.write_bytes(parts[0].read_bytes())  # no candidate metadata
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)
        (staging / f"{merged.name}{ts._MANIFEST_SUFFIX}").write_text("garbage")

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == []
        assert [e["error"] for e in body["errors"]] == ["CompactionRecoveryError"]
        assert all(p.exists() for p in parts) and merged.exists(), "nothing merged, nothing removed"
