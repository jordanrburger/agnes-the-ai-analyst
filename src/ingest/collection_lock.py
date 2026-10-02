from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from collections.abc import Iterator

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


def _lock_name(corpus_id: str) -> str:
    return f"ingest:collection:{corpus_id}"


def _renew_until_stopped(name: str, holder: str, stop: threading.Event) -> None:
    while not stop.wait(RENEW_INTERVAL_S):
        try:
            if not coordination().lease_renew(name, holder, ttl_s=LOCK_TTL_S):
                logger.warning("collection ingest lock %s was lost before its holder finished", name)
                return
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
def collection_ingest_lock(corpus_id: str) -> Iterator[None]:
    name = _lock_name(corpus_id)
    holder = f"{default_holder_id()}:{uuid.uuid4().hex}"
    if not _wait_for_lease(name, holder, corpus_id):
        yield
        return

    stop = threading.Event()
    renewer = threading.Thread(target=_renew_until_stopped, args=(name, holder, stop), daemon=True)
    renewer.start()
    try:
        yield
    finally:
        stop.set()
        renewer.join(timeout=5)
        try:
            coordination().lease_release(name, holder)
        except CoordinationUnavailable:
            logger.warning("collection ingest lock %s: release failed, it expires on its own", name)


def master_view_answers(table_id: str) -> bool:
    from src.db import get_analytics_db_readonly

    conn = get_analytics_db_readonly()
    try:
        conn.execute(f"SELECT 1 FROM {quote_ident(table_id)} LIMIT 0")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.info("master view %s does not answer yet: %s", table_id, exc)
        return False
    finally:
        conn.close()


def ensure_master_view(corpus_id: str, table_id: str) -> bool:
    from src.orchestrator import SyncOrchestrator

    if master_view_answers(table_id):
        return True
    try:
        SyncOrchestrator().rebuild_source(f"collection_{corpus_id}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("retry rebuild_source for collection %s failed: %s", corpus_id, exc)
    return master_view_answers(table_id)
