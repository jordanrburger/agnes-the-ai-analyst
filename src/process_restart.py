"""Admin-triggered restart of Agnes's own processes — the shared vocabulary.

A restart is cooperative: the API records a request row
(``process_restart_requests``, Postgres-only), every process polls for rows
newer than its own start, and a process a row addresses shuts itself down
gracefully so its container's restart policy (``restart: unless-stopped`` on
every compose service) brings it back. The API process gains no Docker or
host privilege. Design:
``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``.

This module is dependency-free on purpose: the scheduler (a DB-less HTTP
clock, ``services/scheduler/__main__.py``) imports it as well as the app.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from datetime import datetime

TARGET_SCHEDULER = "scheduler"
TARGET_WORKER = "worker"
TARGET_API = "api"
TARGET_GATEWAY = "gateway"

#: Every process kind a restart can address. ``worker``/``api``/``gateway``
#: are ``app.roles.Role`` values, so on a single-process (``all``) instance
#: each of them addresses the one ``app`` process.
TARGETS: tuple[str, ...] = (TARGET_SCHEDULER, TARGET_WORKER, TARGET_API, TARGET_GATEWAY)

#: Lanes a ``worker`` restart can be narrowed to — mirrors
#: ``app.worker.registry._VALID_LANES`` (kept literal so the scheduler never
#: imports the worker registry).
WORKER_LANES: tuple[str, ...] = ("heavy", "light", "extraction", "agent")

#: One request per ``(target, lane)`` per this many seconds.
COOLDOWN_SECONDS = 120

#: How often an app process looks for a request addressed to it.
APP_POLL_INTERVAL_SECONDS = 10.0

#: How long the scheduler waits for its in-flight job calls before exiting.
SCHEDULER_DRAIN_SECONDS = 30.0

#: Exit status of a self-restart that does not end through uvicorn's own
#: graceful path (which re-raises SIGTERM, i.e. status 143): EX_TEMPFAIL.
#: Non-zero so a supervisor with an ``on-failure`` policy restarts it too,
#: not only ``always``/``unless-stopped``.
RESTART_EXIT_CODE = 75

OUTCOME_RESTARTING = "restarting"
OUTCOME_SKIPPED_UNSUPERVISED = "skipped_unsupervised"
OUTCOME_RETURNED = "returned"
OUTCOMES: tuple[str, ...] = (OUTCOME_RESTARTING, OUTCOME_SKIPPED_UNSUPERVISED, OUTCOME_RETURNED)

#: How long a process that took its turn to restart may keep the others of the
#: same request waiting before they go on without its ``returned`` answer.
TURN_TIMEOUT_SECONDS = 300


def supervisor_detected() -> bool:
    """True when this process exiting makes its supervisor start it again.

    Every Agnes image runs its process as the container's main process —
    PID 1, no init (the image ``CMD`` and every compose ``command:``) — under
    ``restart: unless-stopped`` (or a pod's ``restartPolicy: Always``), so
    PID 1 exiting restarts the container. Anywhere else — ``uvicorn`` on a
    laptop, a test run, a process under a shell or a bare-host service
    manager this feature cannot see — an exit may be a stop, so the process
    declines the restart and says so in its ack instead.
    """
    return os.getpid() == 1


def request_matches(
    target: str,
    lane: str | None,
    *,
    roles: Iterable[str],
    lanes: Iterable[str] = (),
    is_scheduler: bool = False,
) -> bool:
    """Whether a request for ``target`` (narrowed to ``lane``) addresses a
    process serving ``roles`` and running worker ``lanes``."""
    if target == TARGET_SCHEDULER:
        return is_scheduler
    if is_scheduler or target not in set(roles):
        return False
    if lane is None:
        return True
    return target == TARGET_WORKER and lane in set(lanes)


def _acked_at(entry: Mapping[str, object]) -> datetime | None:
    value = entry.get("acknowledged_at")
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def turn_held_by_other(
    acks: Iterable[Mapping[str, object]], process_id: str, *, now: datetime, timeout_s: float
) -> bool:
    """Whether another process of the same request is still restarting.

    Processes a request addresses take turns, so the ones behind a load
    balancer never all stop together: a process holds the turn from its
    ``restarting`` answer until it answers ``returned`` once it serves again,
    or for at most ``timeout_s``.
    """
    acks = list(acks)
    returned = {a.get("process_id") for a in acks if a.get("outcome") == OUTCOME_RETURNED}
    for entry in acks:
        holder = entry.get("process_id")
        if entry.get("outcome") != OUTCOME_RESTARTING or holder == process_id or holder in returned:
            continue
        acked_at = _acked_at(entry)
        if acked_at is not None and (now - acked_at).total_seconds() < timeout_s:
            return True
    return False


def awaits_return(acks: Iterable[Mapping[str, object]], process_id: str) -> bool:
    """Whether ``process_id`` took its turn on a request and has not yet
    answered that it serves again."""
    acks = list(acks)
    restarted = any(a.get("outcome") == OUTCOME_RESTARTING and a.get("process_id") == process_id for a in acks)
    returned = any(a.get("outcome") == OUTCOME_RETURNED and a.get("process_id") == process_id for a in acks)
    return restarted and not returned
