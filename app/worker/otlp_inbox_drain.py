from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import threading
from collections.abc import Sequence
from concurrent.futures import Executor
from typing import Any

from app.api.health_probes import drain_budget_s
from app.worker.kinds_client_session_projection import enqueue_projections
from src.repositories import otlp_inbox_repo, use_pg
from src.session_telemetry import inbox
from src.session_telemetry.ledger import record_outcome
from src.session_telemetry.otlp import UndecodableBatch

logger = logging.getLogger(__name__)

CLAIM_SIZE = 4
GROUP_SIZE = 32
LEASE_SECONDS = 120
MAX_ATTEMPTS = 12
IDLE_POLL_SECONDS = 2.0
BASE_BACKOFF_SECONDS = 15
MAX_BACKOFF_SECONDS = 900


def backoff_seconds(attempts: int) -> int:
    return min(BASE_BACKOFF_SECONDS * 2 ** max(attempts - 1, 0), MAX_BACKOFF_SECONDS)


def app_version() -> str:
    return os.environ.get("AGNES_VERSION", "dev")


def describe(exc: BaseException) -> str:
    cause = getattr(exc, "orig", None) or exc
    lines = str(cause).splitlines()
    return f"{type(exc).__name__}: {lines[0][:300] if lines else ''}"


@contextlib.contextmanager
def _keep_claimed(repo: Any, rows: Sequence[Any]):
    stop = threading.Event()

    def renew_until_done() -> None:
        while not stop.wait(LEASE_SECONDS / 3):
            if not [row for row in rows if repo.renew(row, LEASE_SECONDS)]:
                return

    keeper = threading.Thread(target=renew_until_done, name=f"otlp-inbox-lease-{rows[0].id}", daemon=True)
    keeper.start()
    try:
        yield
    finally:
        stop.set()
        keeper.join(timeout=5)


def _drain_row(repo: Any, row: Any) -> None:
    version = app_version()
    if row.attempts > MAX_ATTEMPTS:
        repo.fail(row, reason="abandoned", error="claimed repeatedly without being finished", version=version)
        record_outcome(row.signal, "processing_failed")
        return
    if not repo.renew(row, LEASE_SECONDS):
        return
    try:
        with _keep_claimed(repo, [row]):
            result = inbox.process(row)
    except inbox.ClaimLost:
        logger.info("otlp inbox: row %s was taken over by another drain; leaving it to that one", row.id)
        return
    except inbox.UnknownOwner:
        logger.warning("otlp inbox: row %s belongs to an account that no longer exists; dropped", row.id)
        repo.discard(row)
        record_outcome(row.signal, "processing_failed")
        return
    except UndecodableBatch as exc:
        logger.warning("otlp inbox: row %s cannot be decoded (%s); kept as failed", row.id, exc)
        repo.fail(row, reason="undecodable", error=str(exc), version=version)
        record_outcome(row.signal, "processing_undecodable")
        return
    except Exception as exc:  # noqa: BLE001
        transient = inbox.is_transient(exc)
        message = describe(exc)
        if row.attempts >= MAX_ATTEMPTS:
            logger.warning("otlp inbox: row %s failed after %d attempts: %s", row.id, row.attempts, message)
            repo.fail(row, reason="unavailable" if transient else "error", error=message, version=version)
            record_outcome(row.signal, "processing_failed")
        else:
            logger.warning("otlp inbox: row %s attempt %d failed, retrying: %s", row.id, row.attempts, message)
            repo.release(row, error=message, retry_in_seconds=backoff_seconds(row.attempts))
        return
    record_outcome(row.signal, "processed")
    if result.conflicts:
        logger.warning(
            "otlp inbox: token %s sent %d session(s) owned by another account; their events were skipped",
            row.token_id,
            result.conflicts,
        )
    if result.changed_sessions:
        enqueue_projections(result.changed_sessions, paced=True)


def _drain_group(repo: Any, stop: threading.Event | None) -> int:
    rows = repo.claim(limit=GROUP_SIZE, lease_seconds=LEASE_SECONDS)
    if stop is not None and stop.is_set():
        for row in rows:
            repo.abandon(row)
        return len(rows)
    owners: dict[str, Any] = {}
    grouped, batches, alone = [], [], []
    for row in rows:
        if row.attempts > 1:
            alone.append(row)
            continue
        try:
            batches.append(inbox.prepare(row, owners))
        except Exception:  # noqa: BLE001
            alone.append(row)
            continue
        grouped.append(row)
    if grouped:
        try:
            with _keep_claimed(repo, grouped):
                result = inbox.process_group(grouped, batches)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "otlp inbox: a group of %d rows failed (%s); processing them one by one", len(grouped), describe(exc)
            )
            alone.extend(grouped)
        else:
            for row, conflicts in zip(grouped, result.conflicts, strict=True):
                record_outcome(row.signal, "processed")
                if conflicts:
                    logger.warning(
                        "otlp inbox: token %s sent %d session(s) owned by another account; their events were skipped",
                        row.token_id,
                        conflicts,
                    )
            if result.changed_sessions:
                enqueue_projections(result.changed_sessions, paced=True)
    for row in sorted(alone, key=lambda row: row.id):
        if stop is not None and stop.is_set():
            repo.abandon(row)
            continue
        _drain_row(repo, row)
    return len(rows)


def drain_once(repo: Any = None, stop: threading.Event | None = None) -> int:
    repo = repo or otlp_inbox_repo()
    if inbox.grouped_drain_enabled():
        return _drain_group(repo, stop)
    rows = repo.claim(limit=CLAIM_SIZE, lease_seconds=LEASE_SECONDS)
    for index, row in enumerate(rows):
        if stop is not None and stop.is_set():
            for unfinished in rows[index:]:
                repo.abandon(unfinished)
            break
        _drain_row(repo, row)
    return len(rows)


def requeue_failed_for_new_version(repo: Any = None) -> int:
    repo = repo or otlp_inbox_repo()
    return repo.requeue_failed(app_version())


async def _in_executor(executor: Executor | None, fn: Any, stop: threading.Event | None = None) -> Any:
    future = asyncio.ensure_future(asyncio.get_running_loop().run_in_executor(executor, fn))
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        if stop is not None:
            stop.set()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(future), timeout=drain_budget_s())
        raise


async def drain_slot(index: int, executor: Executor | None = None, idle_poll_s: float = IDLE_POLL_SECONDS) -> None:
    if not use_pg():
        return
    if index == 0:
        try:
            requeued = await _in_executor(executor, requeue_failed_for_new_version)
            if requeued:
                logger.info("otlp inbox: %d failed row(s) queued again for the new version", requeued)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("otlp inbox: could not queue failed rows again", exc_info=True)
    stop = threading.Event()
    drain = functools.partial(drain_once, stop=stop)
    while True:
        try:
            if not await _in_executor(executor, drain, stop):
                await asyncio.sleep(idle_poll_s + 0.1 * index)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("otlp inbox: drain iteration failed (non-fatal); retrying")
            await asyncio.sleep(idle_poll_s)
