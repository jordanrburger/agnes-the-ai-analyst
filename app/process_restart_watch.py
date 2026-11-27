"""Per-process watcher for admin-triggered restarts.

Started from ``app/main.py``'s lifespan on every app process (api, gateway,
worker, or all three). It reads the newest ``process_restart_requests`` id
as its baseline — every older request is already satisfied by this process
having started — then polls for newer rows. The first that addresses this
process (``src.process_restart.request_matches``) is acked in the row and
answered with :func:`trigger_self_restart`: the same SIGTERM ``docker stop``
sends, so uvicorn finishes in-flight requests and the lifespan drains the
worker exactly as on a deploy, with a hard-exit backstop for a shutdown that
never finishes. The container's restart policy starts the process again.

Postgres-only, like the table: on the frozen DuckDB app-state backend the
loop returns at once. Design:
``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import threading
import time
from collections.abc import Callable

from src.process_restart import (
    APP_POLL_INTERVAL_SECONDS,
    OUTCOME_RESTARTING,
    OUTCOME_SKIPPED_UNSUPERVISED,
    RESTART_EXIT_CODE,
    RETURN_SETTLE_SECONDS,
    TURN_TIMEOUT_SECONDS,
    request_matches,
    supervisor_detected,
)

logger = logging.getLogger(__name__)

#: Past the worker's own drain budget, how long the backstop still waits for
#: the graceful path before exiting hard. With the default 45 s drain this is
#: 60 s — the containers' ``stop_grace_period``, i.e. when ``docker stop``
#: would have sent SIGKILL.
_HARD_EXIT_MARGIN_S = 15.0

_serving = threading.Event()
_START_BASELINE_TIMEOUT_S = 5.0


def _read_start_baseline() -> int | None:
    from src.db_pg import bounded_statements
    from src.repositories import use_pg

    if not use_pg():
        return None
    with bounded_statements(int(_START_BASELINE_TIMEOUT_S * 1000)):
        return _repo().latest_id()


async def capture_start_baseline() -> int | None:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_read_start_baseline), timeout=_START_BASELINE_TIMEOUT_S)
    except Exception:
        logger.warning("process restart: could not read the baseline at start; reading it later", exc_info=True)
        return None


def _ready_to_return() -> bool:
    from app.api.health_probes import readiness, readiness_state

    return readiness_state()[0] and readiness.last_canary_ok()


def mark_serving() -> None:
    _serving.set()


def _identity() -> tuple[str, list[str], list[str]]:
    from app.roles import Role, active_roles
    from app.worker.runtime import default_worker_id, selected_lanes

    roles = sorted(r.value for r in active_roles())
    lanes = list(selected_lanes()) if Role.WORKER in active_roles() else []
    return default_worker_id(), roles, lanes


def _hard_exit_deadline_s() -> float:
    from app.worker.runtime import _drain_timeout_s

    return _drain_timeout_s() + _HARD_EXIT_MARGIN_S


def _hard_exit() -> None:
    logger.error("process restart: graceful shutdown still running at the deadline; exiting now")
    for handler in logging.getLogger().handlers:
        with contextlib.suppress(OSError, ValueError):
            handler.flush()
    os._exit(RESTART_EXIT_CODE)


def trigger_self_restart(*, hard_exit_after_s: float | None = None) -> None:
    """Shut this process down the way ``docker stop`` would.

    SIGTERM runs uvicorn's graceful shutdown and the lifespan's drains; when
    they finish, uvicorn re-raises the signal and the process ends (status
    143) without waiting on a handler thread that never returns. A daemon
    timer covers a graceful shutdown that itself never finishes: a
    self-initiated exit — unlike ``docker stop`` — has no SIGKILL coming.
    """
    deadline = _hard_exit_deadline_s() if hard_exit_after_s is None else hard_exit_after_s
    timer = threading.Timer(deadline, _hard_exit)
    timer.daemon = True
    timer.name = "process-restart-hard-exit"
    timer.start()
    os.kill(os.getpid(), signal.SIGTERM)


def _repo():
    from src.repositories import process_restart_requests_repo

    return process_restart_requests_repo()


async def restart_watch_loop(
    *,
    poll_interval_s: float = APP_POLL_INTERVAL_SECONDS,
    restart: Callable[[], None] | None = None,
    supervised: Callable[[], bool] = supervisor_detected,
    start_baseline: int | None = None,
) -> None:
    """Poll for restart requests addressed to this process; see module
    docstring. Returns after triggering a restart."""
    from app.api.health_probes import to_thread_drain_on_cancel
    from src.repositories import use_pg

    if not use_pg():
        return
    identity: tuple[str, list[str], list[str]] | None = None
    baseline: int | None = None
    returned_reported = False
    ready_since: float | None = None
    probe: asyncio.Future[bool] | None = None
    waiting_on: int | None = None
    while True:
        try:
            if identity is None:
                identity = _identity()
            process_id, roles, lanes = identity
            if baseline is None:
                baseline = (
                    start_baseline
                    if start_baseline is not None
                    else await to_thread_drain_on_cancel(lambda: _repo().latest_id())
                )
            if not returned_reported and _serving.is_set():
                if probe is not None and probe.done():
                    ready = not probe.cancelled() and probe.exception() is None and probe.result()
                    probe = None
                    if not ready:
                        ready_since = None
                    elif ready_since is None:
                        ready_since = time.monotonic()
                    elif time.monotonic() - ready_since >= RETURN_SETTLE_SECONDS:
                        handed_back = await to_thread_drain_on_cancel(
                            lambda pid=process_id: _repo().report_returned(pid)
                        )
                        returned_reported = True
                        if handed_back:
                            logger.info("process restart: %s serves again after request(s) %s", process_id, handed_back)
                if not returned_reported and probe is None:
                    probe = asyncio.ensure_future(asyncio.to_thread(_ready_to_return))
            rows = await to_thread_drain_on_cancel(lambda after=baseline: _repo().list_after(after))
            for row in rows:
                if not request_matches(row["target"], row["lane"], roles=roles, lanes=lanes):
                    baseline = max(baseline, row["id"])
                    continue
                entry = {"process_id": process_id, "roles": roles, "lanes": lanes}
                if not supervised():
                    baseline = max(baseline, row["id"])
                    try:
                        await to_thread_drain_on_cancel(
                            lambda rid=row["id"], e=entry: _repo().ack(
                                rid, {**e, "outcome": OUTCOME_SKIPPED_UNSUPERVISED}
                            )
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning("process restart: ack of request %s failed", row["id"], exc_info=True)
                    logger.warning(
                        "process restart: request %s (target=%s) addresses this process, but it is not the "
                        "main process of a container, so nothing would start it again; not restarting",
                        row["id"],
                        row["target"],
                    )
                    continue
                claimed = await to_thread_drain_on_cancel(
                    lambda rid=row["id"], e=entry: _repo().claim_turn(
                        rid, {**e, "outcome": OUTCOME_RESTARTING}, turn_timeout_seconds=TURN_TIMEOUT_SECONDS
                    )
                )
                if claimed is None:
                    baseline = max(baseline, row["id"])
                    continue
                if not claimed:
                    if waiting_on != row["id"]:
                        waiting_on = row["id"]
                        logger.info(
                            "process restart: request %s waits until the process restarting before %s serves again",
                            row["id"],
                            process_id,
                        )
                    break
                baseline = max(baseline, row["id"])
                logger.warning(
                    "process restart: request %s (target=%s lane=%s by %s) — restarting %s",
                    row["id"],
                    row["target"],
                    row["lane"],
                    row["requested_by"],
                    process_id,
                )
                (restart or trigger_self_restart)()
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("process restart: poll failed; retrying", exc_info=True)
        await asyncio.sleep(poll_interval_s)
