"""Artifacts garbage collection (Task 8, spec §6 "Reconcile", §18).

Four independent passes, each a plain, injectable, synchronous function so
they are unit-testable against a real Postgres-backed
:class:`~src.repositories.artifacts_pg.ArtifactsPgRepository` and a
:class:`~tests.artifacts.fakes.FakeObjectStore` double without any worker
plumbing:

- :func:`drain_blob_deletions` — works off ``artifact_blob_deletions``,
  the two-phase-delete outbox (spec §6): every row there is an object key a
  publish/promote/purge already committed to removing, enqueued in the SAME
  transaction as the metadata change (see
  ``ArtifactsPgRepository.enqueue_blob_deletions``'s docstring), so this
  pass never has to *decide* whether a key is safe to delete — that decision
  was already made.
- :func:`expire_reserved` — a version stuck in ``'reserved'`` past the
  upload grace window means the upload that was supposed to finalize it
  never landed (a crashed request, a client that gave up mid-upload). The
  version row and any blob it managed to write are both cleaned up.
- :func:`prune_counters` — deletes quota-counter rows whose time bucket
  closed long ago (``artifact_counters`` rolls a window over by writing a new
  row, so the old ones otherwise accumulate forever).
- :func:`reconcile` — the belt-and-braces sweep: list every object actually
  IN the bucket and diff it against what the metadata database says should
  be there. A key nothing references any more is deleted; a key the
  database references but the bucket doesn't have is a real problem
  (``artifact.blob_missing``), not something this pass can fix.

None of them call :mod:`app.worker.kinds` or FastAPI — that layer
(Task 8's other half) just wraps each of these in a job handler, decides the
grace/limit values from config, and records the summary.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.store_probe import WRITE_PROBE_PREFIX
from src.audit_helpers import log_safe
from src.object_store import ObjectStore

logger = logging.getLogger(__name__)

_SWEPT_PREFIXES = ("artifacts/", "design-systems/", WRITE_PROBE_PREFIX)

#: A wave-2 live-data snapshot object:
#: ``artifacts/{id}/data/g{gen}.{start}.{nonce}/...`` where ``start`` is the
#: run's start time in hex epoch seconds (see ``LiveDataService._object_key``).
#: The ``start`` segment is optional so a key without one is still recognised.
_DATA_KEY = re.compile(r"^artifacts/([^/]+)/data/g(\d+)\.(?:([0-9a-f]+)\.)?[0-9a-f]+/")


def data_key_sweepable(
    key: str,
    generations: dict[str, int],
    *,
    grace_seconds: int = 0,
    now: float | None = None,
) -> bool:
    """May the reconcile pass delete this UNREFERENCED ``artifacts/`` key?

    Unreferenced is not enough for a live-data object: a refresh writes its
    objects first and points the rows at them in a later fenced transaction,
    so a key from a run still in flight is unreferenced too. That run always
    holds a generation ABOVE the artifact's latest committed one, so a key at
    or below it is swept -- a lost race (same generation, other run), an
    older generation, or a failed run that can never commit now.

    A key ABOVE the committed generation is either a run still in flight or
    a run whose commit failed; the committed generation never advances past
    the latter, so the generation alone would protect it forever and every
    failed retry would leak another full result set. The run's start time is
    in its key, so such a key is protected only for ``grace_seconds`` after
    the run started; past that it is swept whatever its generation. A key
    with no start time (no current writer produces one) stays protected.

    ``generations`` maps every existing artifact id to its latest committed
    generation; a key of an artifact that no longer exists, or in a layout
    no current writer produces, is always sweepable.
    """
    match = _DATA_KEY.match(key)
    if match is None:
        return True
    pid, generation, start = match.group(1), int(match.group(2)), match.group(3)
    if pid not in generations:
        return True
    if generation <= generations[pid]:
        return True
    if start is None:
        return False
    current = datetime.now(UTC).timestamp() if now is None else now
    return current - int(start, 16) >= grace_seconds


def current_card_keys(repo: Any) -> set[str]:
    if not hasattr(repo, "card_inputs"):
        return set()
    from src.artifacts import covers

    return {covers.card_key(str(row["id"]), covers.card_hash_for_row(row)) for row in repo.card_inputs()}


def is_part_key(key: str) -> bool:
    from src.artifacts.composed_publish import is_part_key as check

    return check(key)


def collect_rowless_part(store: ObjectStore, key: str) -> bool:
    from src.artifacts.composed_publish import collect_rowless_part as collect

    return collect(store, key)


def sweep_parts(*, store: ObjectStore, grace_seconds: int) -> int:
    from src.artifacts.composed_publish import sweep_parts as sweep

    return sweep(store=store, grace_seconds=grace_seconds)


def is_asset_key(key: str) -> bool:
    from src.repositories.artifact_assets_pg import is_asset_key as check

    return check(key)


ORPHAN_ASSET_MIN_AGE_S = 2 * 21600


def sweep_orphan_asset_objects(*, assets: Any, store: ObjectStore, limit: int, now: datetime) -> int:
    deleted = 0
    batch: list[str] = []

    def flush() -> None:
        nonlocal deleted
        present = assets.present_keys(batch)
        for key in batch:
            if deleted >= limit:
                break
            if key in present:
                continue
            try:
                modified = store.last_modified(key)
            except Exception as exc:  # noqa: BLE001 - an unreadable age keeps the object
                logger.warning("artifacts-asset-gc: could not read the age of %s: %s", key, exc)
                continue
            if modified is None or (now - modified).total_seconds() < ORPHAN_ASSET_MIN_AGE_S:
                continue
            try:
                store.delete_object(key)
            except Exception as exc:  # noqa: BLE001 - retried on the next pass
                logger.warning("artifacts-asset-gc: could not delete orphan %s: %s", key, exc)
                continue
            deleted += 1
        batch.clear()

    for key in store.list_keys("artifacts/"):
        if not is_asset_key(key):
            continue
        batch.append(key)
        if len(batch) >= 500:
            flush()
        if deleted >= limit:
            break
    if deleted < limit:
        flush()
    return deleted


def gc_assets(
    *, assets: Any, store: ObjectStore, grace_days: int, now: datetime | None = None, limit: int = 200
) -> dict:
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=max(1, int(grace_days)))
    dangling = assets.prune_dangling(now, limit)
    expired = assets.expire_pending(now, limit)
    for row in expired:
        try:
            store.delete_object(row["object_key"])
        except Exception as exc:  # noqa: BLE001 - the outbox row retries it
            logger.warning("artifacts-asset-gc: could not delete %s now; the outbox will: %s", row["object_key"], exc)
    claimed = 0
    for artifact_id, sha256 in assets.candidates(cutoff, now, limit):
        if assets.claim_for_delete(artifact_id, sha256, cutoff, now) is not None:
            claimed += 1
    removed = 0
    failed = 0
    for row in assets.deleting(limit):
        try:
            store.delete_object(row["object_key"])
        except Exception as exc:  # noqa: BLE001 - the row stays and is retried on the next pass
            logger.warning("artifacts-asset-gc: failed to delete %s: %s", row["object_key"], exc)
            failed += 1
            continue
        if assets.finish_deleting(row["artifact_id"], row["sha256"], int(row["generation"])):
            removed += 1
    leases = assets.delete_expired_leases(now)
    orphans = sweep_orphan_asset_objects(assets=assets, store=store, limit=limit, now=now)
    return {
        "asset_refs_pruned": dangling,
        "asset_orphans_deleted": orphans,
        "assets_pending_expired": len(expired),
        "assets_claimed": claimed,
        "assets_deleted": removed,
        "assets_failed": failed,
        "asset_leases_expired": leases,
    }


#: Single global lease name — reconcile is an instance-wide sweep, not
#: per-artifact, so there is exactly one lease to hold regardless of how
#: many artifacts/design systems exist.
_RECONCILE_LEASE_NAME = "artifacts-reconcile"
#: Comfortably above one sweep's expected wall-clock cost (bucket listing +
#: a handful of metadata queries) without being so long that a crashed
#: holder blocks the next scheduled tick for an unreasonable stretch.
_RECONCILE_LEASE_TTL_S = 300

#: A large-but-bounded page size for reading the WHOLE pending-deletion
#: outbox inside reconcile (as opposed to :func:`drain_blob_deletions`'s
#: default page of 100) — reconcile only needs the *key set*, never touches
#: the rows, so one big read beats paginating.
#: Unlike the referenced set, a cap here can never delete anything that
#: should stay: a pending key past the page is already committed to
#: deletion, so at worst it is deleted here rather than by the drain.
_RECONCILE_OUTBOX_PAGE = 100_000


def drain_blob_deletions(*, repo: Any, store: ObjectStore, limit: int = 100) -> dict:
    """Delete every pending ``artifact_blob_deletions`` row's object.

    Idempotent and safe to call repeatedly: a key already gone from the
    store is a no-op delete (``ObjectStore.delete_object`` mirrors S3's own
    DELETE-is-idempotent semantics), and a row already marked ``done_at`` is
    never returned by :meth:`~.ArtifactsPgRepository.pending_blob_
    deletions` again. A failed delete keeps the row (``done_at`` stays
    ``NULL``) and bumps ``attempts``/``last_error`` so it is retried on the
    next drain rather than lost.

    Returns ``{"deleted": n, "failed": m}``.
    """
    deleted = 0
    failed = 0
    pending = repo.pending_blob_deletions(limit=limit)
    live = repo.referenced_among([r["object_key"] for r in pending]) if hasattr(repo, "referenced_among") else set()
    for row in pending:
        if row["object_key"] in live:
            repo.mark_blob_deletion(row["id"], done=True, error="kept: a live row references this object")
            continue
        try:
            store.delete_object(row["object_key"])
        except Exception as exc:  # noqa: BLE001 - any backend failure keeps the row for retry
            logger.warning("artifacts-blob-delete: failed to delete %s: %s", row["object_key"], exc)
            repo.mark_blob_deletion(row["id"], done=False, error=str(exc))
            failed += 1
            continue
        repo.mark_blob_deletion(row["id"], done=True, error=None)
        deleted += 1
    return {"deleted": deleted, "failed": failed}


def expire_reserved(*, repo: Any, store: ObjectStore, grace_seconds: int) -> dict:
    """Drop every ``'reserved'`` version whose upload never finalized.

    A version is reserved (its row written, its object keys claimed) BEFORE
    the blob upload starts (spec §6's two-phase dance) — so a row still
    ``'reserved'`` past ``grace_seconds`` means the client that started the
    publish never came back to finish it.

    The rows are CLAIMED, not selected-then-deleted
    (:meth:`~.ArtifactsPgRepository.claim_expired_reserved`): one guarded
    ``DELETE ... RETURNING`` that also queues their object keys on the
    deletion outbox. A slow upload that finalizes before the claim keeps
    its now-live version; one that finalizes after it is refused
    (``ReservationLost``) and its publish fails cleanly. Only claimed rows'
    blobs are ever deleted: here, straight away, and again (a no-op) by
    :func:`drain_blob_deletions`, which covers a crash in between and an
    upload that lands its object after this pass deleted it.

    Returns ``{"expired": n}``.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)
    claimed = repo.claim_expired_reserved(cutoff)
    for row in claimed:
        for key in (
            row.get("html_key"),
            row.get("source_key"),
            row.get("queries_key"),
            row.get("imported_queries_key"),
            row.get("workbook_key"),
        ):
            if not key:
                continue
            try:
                store.delete_object(key)
            except Exception as exc:  # noqa: BLE001 - the outbox row retries it
                logger.warning("artifacts-reserved-expire: could not delete %s now; the outbox will: %s", key, exc)
    return {"expired": len(claimed)}


#: How long a closed quota bucket in ``artifact_counters`` is kept. Every
#: counter is keyed by its time bucket (``%Y-%m-%dT%H`` or ``%Y-%m-%d``, see
#: ``src/artifacts/service.py::_utc_hour``/``_utc_day``), so a window rolls
#: over by writing a NEW row and nothing ever deleted the old ones. No check
#: reads a bucket once its window has passed, so these are safety margins
#: against clock skew between processes, not a policy anyone tunes — which is
#: why they are constants and not instance configuration.
COUNTER_HOUR_BUCKET_RETENTION = timedelta(hours=48)
COUNTER_DAY_BUCKET_RETENTION = timedelta(days=3)


def prune_counters(*, repo: Any, now: datetime | None = None) -> dict:
    """Delete ``artifact_counters`` rows whose bucket is past its margin —
    hour buckets older than :data:`COUNTER_HOUR_BUCKET_RETENTION`, day
    buckets older than :data:`COUNTER_DAY_BUCKET_RETENTION`. The current
    window's rows are never touched, so a prune cannot reset a live quota.

    Returns ``{"counters_deleted": n}``.
    """
    now = now or datetime.now(UTC)
    deleted = repo.delete_expired_counters(
        hour_before=(now - COUNTER_HOUR_BUCKET_RETENTION).strftime("%Y-%m-%dT%H"),
        day_before=(now - COUNTER_DAY_BUCKET_RETENTION).strftime("%Y-%m-%d"),
    )
    return {"counters_deleted": deleted}


def _design_system_referenced_keys(ds_repo: Any) -> set[str]:
    """Every ``bundle_key`` any design system's version still points at.

    ``ds_repo`` is the design-systems repository handed in by the caller —
    the worker job obtains it through the ``design_systems_repo()`` factory
    (the only sanctioned way to reach a repo, ``tests/test_backend_split_guard``),
    a test binds one to its isolated ``pg_engine``.

    One query over every version row (``all_bundle_keys``), never a walk of
    the UI listing: ``list()`` is capped at 1,000 systems, and anything a
    capped page leaves out would be deleted below as an orphan.
    """
    return set(ds_repo.all_bundle_keys())


def _object_age_seconds(store: ObjectStore, key: str) -> float | None:
    try:
        modified = store.last_modified(key)
    except Exception:  # noqa: BLE001
        return None
    if modified is None:
        return None
    return (datetime.now(UTC) - modified).total_seconds()


def reconcile(
    *,
    repo: Any,
    store: ObjectStore,
    grace_seconds: int,
    design_systems_repo: Any = None,
    data_grace_seconds: int | None = None,
) -> dict:
    """Diff the bucket against the metadata database (spec §6, §18).

    Every key under ``artifacts/`` or ``design-systems/`` that nothing
    references (not a live/reserved version, not a design-system
    bundle version, not already queued on the deletion outbox) is an
    orphan. It is deleted only once its real age (see
    :func:`_object_age_seconds`) is known and older than ``grace_seconds`` —
    an object that just landed could still be mid-upload, or belong to a
    publish that committed after the referenced set was read. When the age
    is UNKNOWN (a failed HEAD, or a store with no timestamps) the object is
    kept: "unreferenced so far" is not proof, and the next pass retries. A
    key the database references but the
    bucket does not have is returned under ``"missing"`` and logged as
    ``artifact.blob_missing`` — that is a real integrity problem, not
    something a GC pass fixes.

    A live-data object above its artifact's committed generation is kept
    for ``data_grace_seconds`` (default ``grace_seconds``) after its run
    started, then swept: see :func:`data_key_sweepable`. The caller sizes it
    to outlast the longest refresh a manifest can legally run.

    Single-run guarded by the ``artifacts-reconcile`` coordination
    lease: a second call while one is in flight returns immediately
    instead of racing the same bucket listing.
    """
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id

    this_holder = default_holder_id()
    #: ``None`` once we know there is nothing of ours to release — either
    #: the backend is unavailable (never acquired anything) or the lease
    #: is held by someone else (also never acquired).
    held_by_us: str | None = None
    try:
        if coordination().lease_acquire(_RECONCILE_LEASE_NAME, this_holder, ttl_s=_RECONCILE_LEASE_TTL_S):
            held_by_us = this_holder
        else:
            logger.info("artifacts-reconcile: lease already held by another run — skipping")
            return {
                "unknown_deleted": 0,
                "skipped_unknown_age": 0,
                "missing": [],
                "missing_assets": [],
                "skipped": "lock_held",
            }
    except CoordinationUnavailable:
        logger.warning("artifacts-reconcile: coordination backend unavailable; proceeding unserialized")

    try:
        if design_systems_repo is None:
            from src.repositories import design_systems_repo as _factory

            design_systems_repo = _factory()
        result = _reconcile_locked(
            repo=repo,
            store=store,
            grace_seconds=grace_seconds,
            design_systems_repo=design_systems_repo,
            data_grace_seconds=grace_seconds if data_grace_seconds is None else data_grace_seconds,
        )
        try:
            result["parts_deleted"] = sweep_parts(store=store, grace_seconds=grace_seconds)
        except Exception:
            logger.exception("artifacts-reconcile: the composed parts sweep failed; the next pass retries")
        return result
    finally:
        if held_by_us is not None:
            try:
                coordination().lease_release(_RECONCILE_LEASE_NAME, held_by_us)
            except CoordinationUnavailable:
                pass


_MIN_PART_AGE_SECONDS = 3600


def _sweep_stale_parts(store: ObjectStore, older_than_seconds: float) -> None:
    from src.artifacts.store_local import LocalDiskObjectStore

    if not isinstance(store, LocalDiskObjectStore):
        return
    swept = store.sweep_stale_parts(older_than_seconds)
    if swept:
        logger.info("artifacts-reconcile: removed %d abandoned partial upload file(s)", swept)


def _reconcile_locked(
    *, repo: Any, store: ObjectStore, grace_seconds: int, design_systems_repo: Any, data_grace_seconds: int
) -> dict:
    # Read BEFORE the referenced set: a refresh that commits in between then
    # only makes a key look older than it is relative to a stale map, never
    # sweepable while it is still the one a row points at.
    generations = repo.data_generations() if hasattr(repo, "data_generations") else {}
    # Then drop snapshot rows the head no longer serves, so their objects fall
    # out of the referenced set below and get swept like any orphan. After
    # the generations read on purpose: pruning an artifact's last rows would
    # otherwise make its committed generation look like 0 and shield the
    # objects as "a run still in flight".
    if hasattr(repo, "prune_stale_snapshots"):
        repo.prune_stale_snapshots()
    retained_cards = current_card_keys(repo)
    referenced = repo.all_referenced_keys() | _design_system_referenced_keys(design_systems_repo)
    asset_ready = repo.ready_asset_keys() if hasattr(repo, "ready_asset_keys") else set()
    pending = {row["object_key"] for row in repo.pending_blob_deletions(limit=_RECONCILE_OUTBOX_PAGE)}
    hidden_imports = repo.hidden_import_artifact_ids() if hasattr(repo, "hidden_import_artifact_ids") else set()

    unknown_deleted = 0
    skipped_unknown_age = 0
    seen: set[str] = set()
    for prefix in _SWEPT_PREFIXES:
        for key in store.list_keys(prefix):
            seen.add(key)
            if key in referenced or key in retained_cards or key in pending:
                continue
            if is_asset_key(key):
                continue
            if is_part_key(key):
                age = _object_age_seconds(store, key)
                if age is not None and age >= grace_seconds and collect_rowless_part(store, key):
                    unknown_deleted += 1
                continue
            if hidden_imports and key.startswith("artifacts/") and key.split("/", 2)[1] in hidden_imports:
                continue
            if prefix == "artifacts/" and not data_key_sweepable(key, generations, grace_seconds=data_grace_seconds):
                continue
            age = _object_age_seconds(store, key)
            # An age that cannot be read (a transient HEAD failure, a store
            # without timestamps) keeps the object: the referenced set above
            # was read BEFORE this listing, so a version reserved since, a
            # ``queries.json`` not yet committed or a design-system bundle
            # uploaded ahead of its commit is legitimately unreferenced here.
            # The next pass retries; deleting would orphan a live version.
            if age is None:
                skipped_unknown_age += 1
            elif age >= grace_seconds:
                store.delete_object(key)
                unknown_deleted += 1

    _sweep_stale_parts(store, max(grace_seconds, _MIN_PART_AGE_SECONDS))

    missing = sorted(key for key in referenced if key not in seen and not is_asset_key(key))
    missing_assets = sorted(key for key in asset_ready if key not in seen)
    for key in missing_assets:
        log_safe(
            user_id=None,
            action="artifact.blob_missing",
            resource=f"object:{key}",
            params={"key": key, "kind": "asset"},
            result="error.missing",
            client_kind="system",
        )
    for key in missing:
        log_safe(
            user_id=None,
            action="artifact.blob_missing",
            resource=f"object:{key}",
            params={"key": key},
            result="error.missing",
            client_kind="system",
        )

    if skipped_unknown_age:
        logger.warning(
            "artifacts-reconcile: kept %d unreferenced object(s) whose age the store could not report",
            skipped_unknown_age,
        )
    return {
        "unknown_deleted": unknown_deleted,
        "skipped_unknown_age": skipped_unknown_age,
        "missing": missing,
        "missing_assets": missing_assets,
    }


def remove_read_aloud_files() -> dict:
    import shutil

    from app.utils import get_data_dir

    root = get_data_dir() / "read_aloud"
    if not root.exists():
        return {}
    shutil.rmtree(root, ignore_errors=True)
    return {"read_aloud_removed": not root.exists()}
