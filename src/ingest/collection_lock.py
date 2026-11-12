from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from collections.abc import Iterator, Sequence

import duckdb

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.coordination.leases import default_holder_id
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

LOCK_TTL_S = 120
RENEW_INTERVAL_S = 30.0
POLL_INTERVAL_S = 0.2
MAX_WAIT_S = 1800.0


class CollectionIngestBusy(RuntimeError):
    pass


class CollectionLockLost(RuntimeError):
    pass


class CollectionLock:
    def __init__(self, corpus_id: str, held: bool, ttl_s: float = LOCK_TTL_S) -> None:
        self.corpus_id = corpus_id
        self.held = held
        self._ttl_s = ttl_s
        self._lost = threading.Event()
        self._confirmed_until = time.monotonic() + ttl_s if held else float("inf")

    def mark_lost(self) -> None:
        self._lost.set()

    def mark_renewed(self) -> None:
        self._confirmed_until = time.monotonic() + self._ttl_s

    @property
    def lost(self) -> bool:
        return self._lost.is_set() or time.monotonic() >= self._confirmed_until

    def ensure_held(self) -> None:
        if self.lost:
            raise CollectionLockLost(f"the ingest lease for collection {self.corpus_id} was lost mid-ingest")


def _lock_name(corpus_id: str) -> str:
    return f"ingest:collection:{corpus_id}"


def _renew_until_stopped(name: str, holder: str, stop: threading.Event, lock: CollectionLock) -> None:
    while not stop.wait(RENEW_INTERVAL_S):
        try:
            if not coordination().lease_renew(name, holder, ttl_s=LOCK_TTL_S):
                logger.warning("collection ingest lock %s was lost before its holder finished", name)
                lock.mark_lost()
                return
            lock.mark_renewed()
        except CoordinationUnavailable:
            logger.warning("collection ingest lock %s: coordination unavailable while renewing", name)


def _wait_for_lease(name: str, holder: str, corpus_id: str) -> bool:
    deadline = time.monotonic() + MAX_WAIT_S
    try:
        while not coordination().lease_acquire(name, holder, ttl_s=LOCK_TTL_S):
            if time.monotonic() >= deadline:
                raise CollectionIngestBusy(f"another ingest of collection {corpus_id} did not finish in time")
            time.sleep(POLL_INTERVAL_S)
    except CoordinationUnavailable:
        logger.warning("collection ingest lock %s: coordination unavailable, ingesting unserialized", name)
        return False
    return True


@contextlib.contextmanager
def collection_ingest_lock(corpus_id: str) -> Iterator[CollectionLock]:
    name = _lock_name(corpus_id)
    holder = f"{default_holder_id()}:{uuid.uuid4().hex}"
    if not _wait_for_lease(name, holder, corpus_id):
        yield CollectionLock(corpus_id, held=False)
        return

    lock = CollectionLock(corpus_id, held=True, ttl_s=LOCK_TTL_S)
    stop = threading.Event()
    renewer = threading.Thread(target=_renew_until_stopped, args=(name, holder, stop, lock), daemon=True)
    renewer.start()
    try:
        yield lock
    finally:
        stop.set()
        renewer.join(timeout=5)
        try:
            coordination().lease_release(name, holder)
        except CoordinationUnavailable:
            logger.warning("collection ingest lock %s: release failed, it expires on its own", name)


def master_view_error(table_id: str) -> str | None:
    from src.db import get_analytics_db_readonly

    try:
        conn = get_analytics_db_readonly()
    except Exception as exc:  # noqa: BLE001
        logger.info("master view %s cannot be checked, analytics database unavailable: %s", table_id, exc)
        return "analytics_db_unavailable"
    try:
        conn.execute(f"SELECT 1 FROM {quote_ident(table_id)} LIMIT 0")
        return None
    except duckdb.CatalogException as exc:
        logger.info("master view %s does not answer yet: %s", table_id, exc)
        return "view_missing"
    except Exception as exc:  # noqa: BLE001
        logger.info("master view %s does not answer: %s", table_id, exc)
        return "view_unreadable"
    finally:
        conn.close()


def master_view_answers(table_id: str) -> bool:
    return master_view_error(table_id) is None


def ensure_master_views(corpus_id: str, table_ids: Sequence[str]) -> dict[str, str]:
    from src.orchestrator import SyncOrchestrator

    missing = [table_id for table_id in table_ids if not master_view_answers(table_id)]
    if not missing:
        return {}
    rebuild_error = ""
    try:
        SyncOrchestrator().rebuild_source(f"collection_{corpus_id}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("retry rebuild_source for collection %s failed: %s", corpus_id, exc)
        rebuild_error = "rebuild_failed"
    errors = {table_id: master_view_error(table_id) for table_id in missing}
    return {table_id: rebuild_error or error for table_id, error in errors.items() if error is not None}


def ensure_master_view(corpus_id: str, table_id: str) -> bool:
    return not ensure_master_views(corpus_id, [table_id])
