"""Artifacts garbage collection (Task 8, spec §6 "Reconcile", §18).

PG-side by necessity (every ``artifacts*``/``design_system*`` table is
Postgres-only, A3 PG-first ratchet) with a
:class:`~tests.artifacts.fakes.FakeObjectStore` double for the object
store — same pattern as ``tests/artifacts/test_service.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.artifacts.gc import drain_blob_deletions, expire_reserved, prune_counters, reconcile
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper


def _ds(repos):
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    return DesignSystemsPgRepository(repos.engine)


def _upgrade(pg_engine) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now()) ON CONFLICT DO NOTHING"
            )
        )

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


class _FailingDeleteStore(FakeObjectStore):
    """A store whose ``delete_object`` always raises — the only way to
    exercise the outbox's failure/retry path (a real bucket cannot be made
    to fail on demand)."""

    def delete_object(self, key: str) -> None:
        raise RuntimeError("boom")


def _mk(repo, **over):
    kwargs = {
        "owner_user_id": "u1",
        "title": "Q3",
        "visibility": "instance",
        "instance_audience": "shared",
        "reader_menu": True,
    }
    kwargs.update(over)
    return repo.create(**kwargs)


def _reserve(repo, pub_id, *, state=None):
    """Reserve a version, returning ``(number, html_key)``. Finalizes to
    ``state`` when given (``None`` leaves it ``'reserved'``)."""
    with repo.engine.begin() as conn:
        n = repo.allocate_version_number(conn, pub_id)
        html_key = f"artifacts/{pub_id}/v{n}/index.html"
        repo.reserve_version(
            conn,
            pub_id,
            n,
            author_user_id="u1",
            author_agent_id=None,
            title="T",
            note=None,
            base_version=None,
            source_type="html",
            html_key=html_key,
            source_key=None,
            design_system_ref=None,
        )
        if state is not None:
            repo.finalize_version(conn, pub_id, n, state=state, html_bytes=10, source_bytes=0, html_sha256="x")
            repo.recompute_head(conn, pub_id)
    return n, html_key


# -- drain_blob_deletions --------------------------------------------------


def test_drain_deletes_and_marks_done(repos, store):
    store.objects["k1"] = b"x"
    with repos.engine.begin() as conn:
        repos.enqueue_blob_deletions(conn, "p1", ["k1"])
    out = drain_blob_deletions(repo=repos, store=store)
    assert out == {"deleted": 1, "failed": 0} and "k1" not in store.objects and repos.pending_blob_deletions() == []


def test_drain_failed_delete_increments_attempts_and_keeps_row(repos):
    store = _FailingDeleteStore()
    store.objects["k1"] = b"x"
    with repos.engine.begin() as conn:
        repos.enqueue_blob_deletions(conn, "p1", ["k1"])

    out = drain_blob_deletions(repo=repos, store=store)

    assert out == {"deleted": 0, "failed": 1}
    pending = repos.pending_blob_deletions()
    assert len(pending) == 1
    assert pending[0]["attempts"] == 1
    assert pending[0]["last_error"] == "boom"
    assert pending[0]["done_at"] is None


def test_drain_is_idempotent_on_already_done_rows(repos, store):
    store.objects["k1"] = b"x"
    with repos.engine.begin() as conn:
        repos.enqueue_blob_deletions(conn, "p1", ["k1"])
    drain_blob_deletions(repo=repos, store=store)

    # Nothing left pending -- a second drain is a clean no-op.
    out = drain_blob_deletions(repo=repos, store=store)
    assert out == {"deleted": 0, "failed": 0}


# -- expire_reserved --------------------------------------------------------


def test_expire_reserved_deletes_row_and_objects_past_grace(repos, store):
    pub = _mk(repos)
    pid = pub["id"]
    n, html_key = _reserve(repos, pid)
    store.objects[html_key] = b"partial"

    with repos.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET reserved_at = now() - interval '1 hour' "
                "WHERE artifact_id = :pid AND number = :n"
            ),
            {"pid": pid, "n": n},
        )

    out = expire_reserved(repo=repos, store=store, grace_seconds=900)

    assert out == {"expired": 1}
    assert html_key not in store.objects
    assert repos.get_version(pid, n) is None


def test_expire_reserved_also_deletes_the_query_manifest(repos, store):
    pub = _mk(repos)
    pid = pub["id"]
    n, html_key = _reserve(repos, pid)
    queries_key = f"artifacts/{pid}/v{n}/queries.json"
    store.objects[html_key] = b"partial"
    store.objects[queries_key] = b"[]"
    with repos.engine.begin() as conn:
        repos.set_version_queries(conn, pid, n, queries_key=queries_key, queries_hash="h")
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET reserved_at = now() - interval '1 hour' "
                "WHERE artifact_id = :pid AND number = :n"
            ),
            {"pid": pid, "n": n},
        )

    out = expire_reserved(repo=repos, store=store, grace_seconds=900)

    assert out == {"expired": 1}
    assert queries_key not in store.objects
    assert html_key not in store.objects


def test_expire_reserved_leaves_recent_rows_alone(repos, store):
    pub = _mk(repos)
    pid = pub["id"]
    n, html_key = _reserve(repos, pid)
    store.objects[html_key] = b"partial"

    out = expire_reserved(repo=repos, store=store, grace_seconds=900)

    assert out == {"expired": 0}
    assert html_key in store.objects
    assert repos.get_version(pid, n) is not None


def _age_reservation(repos, pid, n):
    with repos.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET reserved_at = now() - interval '1 hour' "
                "WHERE artifact_id = :pid AND number = :n"
            ),
            {"pid": pid, "n": n},
        )


def test_expire_reserved_queues_claimed_objects_on_the_outbox(repos, store):
    """The claim and the outbox rows commit together, so a crash right after
    the claim still gets the abandoned blob deleted by the drain."""
    pub = _mk(repos)
    pid = pub["id"]
    n, html_key = _reserve(repos, pid)
    _age_reservation(repos, pid, n)

    claimed = repos.claim_expired_reserved(_cutoff(900))

    assert [(r["artifact_id"], r["number"]) for r in claimed] == [(pid, n)]
    assert repos.get_version(pid, n) is None
    assert html_key in {row["object_key"] for row in repos.pending_blob_deletions()}


def _cutoff(grace_seconds):
    from datetime import UTC, datetime, timedelta

    return datetime.now(UTC) - timedelta(seconds=grace_seconds)


def test_expiry_never_deletes_a_version_that_finalized_after_selection(repos, store):
    """The race from the review: a slow upload finalizes after the expiry
    pass looked for expired reservations. The claim re-checks
    ``state = 'reserved'`` in the very statement that deletes, so the
    now-live version, its head and its blob all survive."""
    pub = _mk(repos)
    pid = pub["id"]
    n, html_key = _reserve(repos, pid)
    store.objects[html_key] = b"<html>"
    _age_reservation(repos, pid, n)

    class _FinalizesMidPass:
        """The real repository, except the upload finalizes the moment the
        expiry pass starts its claim."""

        def __getattr__(self, name):
            return getattr(repos, name)

        def claim_expired_reserved(self, cutoff):
            with repos.engine.begin() as conn:
                repos.finalize_version(conn, pid, n, state="live", html_bytes=6, source_bytes=0, html_sha256="x")
                repos.recompute_head(conn, pid)
            return repos.claim_expired_reserved(cutoff)

    out = expire_reserved(repo=_FinalizesMidPass(), store=store, grace_seconds=900)

    assert out == {"expired": 0}
    assert repos.get_version(pid, n)["state"] == "live"
    assert repos.get(pid)["head_version"] == n
    assert repos.pending_blob_deletions() == []
    assert html_key in store.objects


def test_finalize_refuses_a_reservation_expiry_already_claimed(repos, store):
    """The other order: expiry claimed first, the upload finalizes after. The
    finalize must fail loudly rather than flip nothing and report success."""
    from src.repositories.artifacts_pg import ReservationLost

    pub = _mk(repos)
    pid = pub["id"]
    n, _html_key = _reserve(repos, pid)
    _age_reservation(repos, pid, n)
    assert expire_reserved(repo=repos, store=store, grace_seconds=900) == {"expired": 1}

    with pytest.raises(ReservationLost), repos.engine.begin() as conn:
        repos.finalize_version(conn, pid, n, state="live", html_bytes=6, source_bytes=0, html_sha256="x")
    assert repos.get_version(pid, n) is None


def test_reconcile_keeps_every_design_system_bundle_past_a_listing_page(repos, store, monkeypatch):
    """The keep set must be EVERY referenced bundle, not what one capped
    listing (1,000 systems) returns: a system past that page was treated as
    unreferenced and its live bundle deleted."""
    count = 1_001
    with repos.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO design_systems (id, slug, name, owner_user_id, next_version, head_version, updated_at) "
                "SELECT 'ds_bulk_' || g, 'bulk-' || g, 'Bulk ' || g, 'u1', 2, 1, "
                "       now() - make_interval(secs => g) "
                "FROM generate_series(1, :n) AS g"
            ),
            {"n": count},
        )
        conn.execute(
            sa.text(
                "INSERT INTO design_system_versions "
                "  (design_system_id, number, bundle_key, bundle_sha256, bundle_bytes, author_user_id) "
                "SELECT 'ds_bulk_' || g, 1, 'design-systems/ds_bulk_' || g || '/v1/bundle.json', 'x', 2, 'u1' "
                "FROM generate_series(1, :n) AS g"
            ),
            {"n": count},
        )
    keys = [f"design-systems/ds_bulk_{g}/v1/bundle.json" for g in range(1, count + 1)]
    for key in keys:
        store.objects[key] = b"{}"
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out == {"unknown_deleted": 0, "skipped_unknown_age": 0, "missing": []}
    assert all(key in store.objects for key in keys)


def test_all_bundle_keys_returns_every_referenced_bundle(repos):
    ds_repo = _ds(repos)
    made = set()
    for slug in ("a-ds", "b-ds"):
        ds = ds_repo.create(slug=slug, name=slug, description=None, owner_user_id="u1")
        for _ in range(2):
            with ds_repo.engine.begin() as conn:
                n = ds_repo.allocate_version_number(conn, ds["id"])
                key = f"design-systems/{ds['id']}/v{n}/bundle.json"
                ds_repo.add_version(
                    conn, ds["id"], n, bundle_key=key, bundle_sha256="x", bundle_bytes=1, author_user_id="u1"
                )
            made.add(key)

    assert ds_repo.all_bundle_keys() == made


# -- reconcile ----------------------------------------------------------------


def test_reconcile_deletes_unknown_but_keeps_recent(repos, store, monkeypatch):
    store.objects["artifacts/zzz/v9/index.html"] = b"orphan"
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))
    assert out["unknown_deleted"] == 1


def test_reconcile_sweeps_a_write_probe_object_its_probe_could_not_delete(repos, store, monkeypatch):
    store.objects["_probe/0123456789abcdef"] = b"agnes artifacts store write probe\n"
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))
    assert out["unknown_deleted"] == 1
    assert "_probe/0123456789abcdef" not in store.objects


def test_reconcile_keeps_a_write_probe_object_inside_the_grace_period(repos, store, monkeypatch):
    store.objects["_probe/0123456789abcdef"] = b"agnes artifacts store write probe\n"
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10)
    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))
    assert out["unknown_deleted"] == 0
    assert "_probe/0123456789abcdef" in store.objects


def test_reconcile_keeps_an_unreferenced_object_whose_age_is_unknown(repos, store, monkeypatch):
    """A failed HEAD must not delete: the referenced set was read before the
    listing, so a version reserved meanwhile is unreferenced but live."""
    store.objects["artifacts/zzz/v9/index.html"] = b"maybe-live"
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: None)
    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))
    assert out["unknown_deleted"] == 0
    assert "artifacts/zzz/v9/index.html" in store.objects


def test_object_age_is_unknown_when_the_store_cannot_tell():
    from src.artifacts.gc import _object_age_seconds

    class _Failing(FakeObjectStore):
        def last_modified(self, key):
            raise RuntimeError("503 SlowDown")

    assert _object_age_seconds(_Failing(), "artifacts/x/v1/index.html") is None
    assert _object_age_seconds(FakeObjectStore(), "artifacts/x/v1/index.html") is None


def test_object_age_comes_from_last_modified():
    from datetime import UTC, datetime, timedelta

    from src.artifacts.gc import _object_age_seconds

    store = FakeObjectStore()
    store.put_bytes("artifacts/x/v1/index.html", b"x", "m")
    store.modified["artifacts/x/v1/index.html"] = datetime.now(UTC) - timedelta(hours=1)

    age = _object_age_seconds(store, "artifacts/x/v1/index.html")
    assert age is not None and 3500 < age < 3700


def test_reconcile_counts_the_orphans_it_kept_for_an_unknown_age(repos, store):
    store.objects["artifacts/zzz/v9/index.html"] = b"maybe-live"
    store.objects["artifacts/zzz/v9/source.md"] = b"maybe-live"

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out["unknown_deleted"] == 0
    assert out["skipped_unknown_age"] == 2


def test_reconcile_on_a_local_disk_store_sweeps_by_file_age(repos, tmp_path):
    import os
    import time

    from src.artifacts.store_local import LocalDiskObjectStore

    local = LocalDiskObjectStore(tmp_path / "blobs", prefix="agnes/artifacts")
    local.put_bytes("artifacts/old/v1/index.html", b"old", "m")
    local.put_bytes("artifacts/new/v1/index.html", b"new", "m")
    old_path = local.root / "agnes" / "artifacts" / "artifacts" / "old" / "v1" / "index.html"
    past = time.time() - 10_000
    os.utime(old_path, (past, past))

    out = reconcile(repo=repos, store=local, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out["unknown_deleted"] == 1
    assert local.get_bytes("artifacts/old/v1/index.html") is None
    assert local.get_bytes("artifacts/new/v1/index.html") == b"new"


def test_reconcile_on_a_local_disk_store_sweeps_abandoned_part_files(repos, tmp_path):
    import os
    import time

    from src.artifacts.store_local import LocalDiskObjectStore

    local = LocalDiskObjectStore(tmp_path / "blobs", prefix="agnes/artifacts")
    local.put_bytes("artifacts/new/v1/index.html", b"new", "m")
    directory = local.root / "agnes" / "artifacts" / "artifacts" / "new" / "v1"
    stale = directory / ".index.html.0123456789abcdef.part"
    stale.write_bytes(b"half")
    past = time.time() - 100_000
    os.utime(stale, (past, past))

    reconcile(repo=repos, store=local, grace_seconds=900, design_systems_repo=_ds(repos))

    assert not stale.exists()


def test_data_key_sweepable_spares_only_a_run_still_in_flight():
    from src.artifacts.gc import data_key_sweepable

    gens = {"p1": 4}
    assert data_key_sweepable("artifacts/p1/data/g3.aa/q.json", gens)  # older generation
    assert data_key_sweepable("artifacts/p1/data/g4.bb/q.json", gens)  # lost the race at 4
    assert not data_key_sweepable("artifacts/p1/data/g5.cc/q.json", gens)  # still writing
    assert data_key_sweepable("artifacts/gone/data/g9.dd/q.json", gens)  # artifact purged
    assert data_key_sweepable("artifacts/p1/data/q.json", gens)  # pre-fix layout


def test_an_abandoned_future_generation_is_swept_after_the_grace():
    """A run whose commit failed leaves ``g{n+1}`` objects nothing will ever
    reference; the committed generation never advances past them, so the
    generation alone would protect them forever. The run's start time is in
    its key, and past the grace the key is swept whatever its generation."""
    from src.artifacts.gc import data_key_sweepable

    now = 1_800_000_000
    gens = {"p1": 3}
    stale = f"artifacts/p1/data/g4.{now - 5000:x}.aa/q.json"
    fresh = f"artifacts/p1/data/g4.{now - 60:x}.bb/q.json"
    assert data_key_sweepable(stale, gens, grace_seconds=3600, now=now)
    assert not data_key_sweepable(fresh, gens, grace_seconds=3600, now=now)
    # At or below the committed generation the age never matters.
    assert data_key_sweepable(f"artifacts/p1/data/g3.{now - 60:x}.cc/q.json", gens, grace_seconds=3600, now=now)


def test_reconcile_sweeps_an_abandoned_refresh_but_keeps_a_running_one(repos, store, monkeypatch):
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    import time

    pub = _mk(repos)
    pid = pub["id"]
    now = int(time.time())
    abandoned = f"artifacts/{pid}/data/g1.{now - 10_000:x}.aa/revenue.json"
    running = f"artifacts/{pid}/data/g1.{now - 30:x}.bb/revenue.json"
    for key in (abandoned, running):
        store.objects[key] = b"{}"

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos), data_grace_seconds=3600)

    assert out["unknown_deleted"] == 1
    assert abandoned not in store.objects and running in store.objects


def _head_with_queries_hash(repos, pid, queries_hash):
    """Give the artifact a live head version that publishes ``queries_hash``
    (``None`` = a head without any queries)."""
    n, _ = _reserve(repos, pid, state="live")
    with repos.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET queries_hash = :h WHERE artifact_id = :pid AND number = :n"),
            {"h": queries_hash, "pid": pid, "n": n},
        )
    return n


def test_reconcile_sweeps_superseded_snapshot_objects_and_keeps_current_ones(repos, store, monkeypatch):
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    pub = _mk(repos)
    pid = pub["id"]
    _head_with_queries_hash(repos, pid, "h")
    current = f"artifacts/{pid}/data/g2.aa/revenue.json"
    with repos.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_data_snapshots (artifact_id, query_name, generation, version_number, "
                "queries_hash, object_key) VALUES (:pid, 'revenue', 2, 1, 'h', :key)"
            ),
            {"pid": pid, "key": current},
        )
    loser = f"artifacts/{pid}/data/g2.bb/revenue.json"
    older = f"artifacts/{pid}/data/g1.cc/revenue.json"
    in_flight = f"artifacts/{pid}/data/g3.dd/revenue.json"
    for key in (current, loser, older, in_flight):
        store.objects[key] = b"{}"

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out["unknown_deleted"] == 2
    assert current in store.objects and in_flight in store.objects
    assert loser not in store.objects and older not in store.objects


@pytest.mark.parametrize("head_hash", [None, "other"])
def test_reconcile_drops_snapshots_the_head_no_longer_serves(repos, store, head_hash, monkeypatch):
    """A head that removed every query (a refresh can no longer run to prune)
    or publishes a different query set leaves snapshot rows nobody can be
    served; the reconcile pass drops them so their objects are collected."""
    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    pub = _mk(repos)
    pid = pub["id"]
    _head_with_queries_hash(repos, pid, head_hash)
    key = f"artifacts/{pid}/data/g1.aa/revenue.json"
    with repos.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_data_snapshots (artifact_id, query_name, generation, version_number, "
                "queries_hash, object_key) VALUES (:pid, 'revenue', 1, 1, 'h', :key)"
            ),
            {"pid": pid, "key": key},
        )
    store.objects[key] = b"{}"

    reconcile(repo=repos, store=store, grace_seconds=0, design_systems_repo=_ds(repos), data_grace_seconds=0)

    with repos.engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT count(*) FROM artifact_data_snapshots WHERE artifact_id = :pid"), {"pid": pid}
        ).scalar()
    assert left == 0
    assert key not in store.objects


def test_reconcile_keeps_referenced_and_reserved_keys(repos, store):
    pub = _mk(repos)
    pid = pub["id"]
    _live_n, live_key = _reserve(repos, pid, state="live")
    _reserved_n, reserved_key = _reserve(repos, pid)  # left 'reserved' on purpose

    store.objects[live_key] = b"live"
    store.objects[reserved_key] = b"still-uploading"

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out == {"unknown_deleted": 0, "skipped_unknown_age": 0, "missing": []}
    assert live_key in store.objects
    assert reserved_key in store.objects


def test_reconcile_keeps_design_system_bundle_keys(repos, store):
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    ds_repo = DesignSystemsPgRepository(repos.engine)
    ds = ds_repo.create(slug="acme-ds", name="Acme", description=None, owner_user_id="u1")
    with ds_repo.engine.begin() as conn:
        n = ds_repo.allocate_version_number(conn, ds["id"])
        bundle_key = f"design-systems/{ds['id']}/v{n}/bundle.json"
        ds_repo.add_version(
            conn, ds["id"], n, bundle_key=bundle_key, bundle_sha256="x", bundle_bytes=10, author_user_id="u1"
        )
    store.objects[bundle_key] = b"{}"

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out == {"unknown_deleted": 0, "skipped_unknown_age": 0, "missing": []}
    assert bundle_key in store.objects


def test_reconcile_skips_pending_outbox_keys(repos, store):
    """A key already queued for deletion is neither an "unknown orphan" (it
    IS accounted for) nor deleted a second time here -- drain owns it."""
    store.objects["artifacts/p1/v1/index.html"] = b"pending"
    with repos.engine.begin() as conn:
        repos.enqueue_blob_deletions(conn, "p1", ["artifacts/p1/v1/index.html"])

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out == {"unknown_deleted": 0, "skipped_unknown_age": 0, "missing": []}
    assert "artifacts/p1/v1/index.html" in store.objects


def test_reconcile_reports_missing_referenced_key(repos, store):
    pub = _mk(repos)
    pid = pub["id"]
    _n, html_key = _reserve(repos, pid, state="live")
    # Deliberately never put the blob in the store -- simulates a lost upload.

    out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))

    assert out["missing"] == [html_key]


def test_reconcile_skips_when_lease_already_held(repos, store):
    from app.coordination.factory import coordination

    store.objects["artifacts/zzz/v9/index.html"] = b"orphan"
    other_holder = "someone-else:1"
    assert coordination().lease_acquire("artifacts-reconcile", other_holder, ttl_s=60)
    try:
        out = reconcile(repo=repos, store=store, grace_seconds=900, design_systems_repo=_ds(repos))
        assert out == {"unknown_deleted": 0, "skipped_unknown_age": 0, "missing": [], "skipped": "lock_held"}
        assert "artifacts/zzz/v9/index.html" in store.objects  # untouched
    finally:
        coordination().lease_release("artifacts-reconcile", other_holder)


# ---------------------------------------------------------------------------
# artifact_counters cleanup
# ---------------------------------------------------------------------------


def _counter_buckets(repos) -> set[tuple[str, str]]:
    with repos.engine.connect() as conn:
        return {(r[0], r[1]) for r in conn.execute(sa.text("SELECT scope, bucket FROM artifact_counters"))}


def test_prune_counters_deletes_only_buckets_past_their_margin(repos):
    """Quota windows roll over by writing a new row (the bucket is in the
    key), so nothing ever deleted the old ones. An hour bucket goes once it is
    more than 48 h old, a day bucket once it is more than 3 days old — both
    far past the window any check still reads — and a bucket in a shape this
    pass does not know is left alone."""
    from datetime import UTC, datetime

    now = datetime(2026, 9, 28, 12, 30, tzinfo=UTC)
    rows = [
        ("exports", "2026-09-28T12"),  # current hour
        ("export_reads", "2026-09-26T12"),  # exactly at the 48 h margin: kept
        ("comments", "2026-09-26T11"),  # past it
        ("unlock", "2025-01-01T00"),
        ("versions", "2026-09-28"),  # today
        ("refreshes", "2026-09-25"),  # exactly at the 3-day margin: kept
        ("versions", "2026-09-24"),  # past it
        ("webhook_tests", "not-a-bucket"),  # unknown shape: never touched
    ]
    with repos.engine.begin() as conn:
        for scope, bucket in rows:
            repos.bump_counter(conn, scope, "k", bucket)

    assert prune_counters(repo=repos, now=now) == {"counters_deleted": 3}
    assert _counter_buckets(repos) == {
        ("exports", "2026-09-28T12"),
        ("export_reads", "2026-09-26T12"),
        ("versions", "2026-09-28"),
        ("refreshes", "2026-09-25"),
        ("webhook_tests", "not-a-bucket"),
    }
    # Idempotent.
    assert prune_counters(repo=repos, now=now) == {"counters_deleted": 0}


def test_a_live_quota_is_unaffected_by_the_prune(repos):
    """The current hour's and day's counts survive, so a prune never hands a
    sender a fresh quota mid-window."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    hour, day = now.strftime("%Y-%m-%dT%H"), now.strftime("%Y-%m-%d")
    with repos.engine.begin() as conn:
        repos.bump_counter(conn, "exports", "a:b", hour)
        repos.bump_counter(conn, "exports", "a:b", hour)
        repos.bump_counter(conn, "versions", "a:b", day)

    prune_counters(repo=repos)

    assert repos.read_counter("exports", "a:b", hour) == 2
    assert repos.read_counter("versions", "a:b", day) == 1


def test_the_daily_reserved_expire_job_also_prunes_counters(monkeypatch):
    """Wired into the EXISTING daily artifacts GC (`artifacts-reserved-expire`,
    the database-only sweep) rather than a new job kind."""
    import src.artifacts.gc as gc_mod
    from app.worker import kinds

    calls = []
    monkeypatch.setattr(gc_mod, "expire_reserved", lambda **k: calls.append("expire") or {"expired": 1})
    monkeypatch.setattr(gc_mod, "prune_counters", lambda **k: calls.append("prune") or {"counters_deleted": 7})
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: object())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: object())
    monkeypatch.setattr(kinds, "_artifacts_grace_seconds", lambda payload: 900)
    monkeypatch.setattr(kinds, "log_safe", lambda **k: None)

    assert kinds._run_artifacts_reserved_expire({}) == {"expired": 1, "counters_deleted": 7}
    assert calls == ["expire", "prune"]


def test_a_failed_counter_prune_still_records_the_expiry(monkeypatch):
    """`expire_reserved` has already committed; a prune failure must not turn
    that into a failed job with no summary."""
    import src.artifacts.gc as gc_mod
    from app.worker import kinds

    def _boom(**k):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(gc_mod, "expire_reserved", lambda **k: {"expired": 2})
    monkeypatch.setattr(gc_mod, "prune_counters", _boom)
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: object())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: object())
    monkeypatch.setattr(kinds, "_artifacts_grace_seconds", lambda payload: 900)
    recorded = []
    monkeypatch.setattr(kinds, "log_safe", lambda **k: recorded.append(k["params"]))

    assert kinds._run_artifacts_reserved_expire({}) == {"expired": 2, "counters_error": True}
    assert recorded == [{"expired": 2, "counters_error": True}]
