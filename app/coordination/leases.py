"""Leader-lease helper for singleton consumers (wave-2C task 3).

Some consumers must run on at most one replica at a time even when the
process topology is multi-replica behind a shared `redis` coordination
backend — a Slack Socket Mode WebSocket, a Telegram long-poll loop, and
the paused-sandbox TTL sweep all fall into this bucket (see
``app/main.py._start_slack_socket_transport``,
``services/telegram_bot/bot.py`` and ``app/chat/manager.py``'s
``_reap_once`` for the three call sites).

:func:`run_with_lease` is the shared acquire-or-wait loop: it takes a
lease `name`, a per-process `holder_id`, and two callables (`start`/
`stop`) the caller supplies to actually begin/end the singleton work. It
never runs the work itself — that decoupling is what lets a caller wrap
"start a WebSocket dispatcher" and "start an HTTP long-poll loop" with
the exact same lease machinery.

FLUSHALL story (the operational scenario every call site's comment
should point back to): if the coordination backend loses its state (a
Redis ``FLUSHALL``, a Redis restart with no persistence, or any renew
call raising :class:`~app.coordination.base.CoordinationUnavailable` for
longer than one ``ttl_s``), the current holder's next renew fails (or
keeps failing past the grace window) -> this loop calls ``stop()`` on
that replica -> re-enters the acquire loop -> some replica (possibly the
same one) re-acquires the free lease within one ``ttl_s`` and calls
``start()`` again. No replica is ever left believing it holds a lease it
does not, and no two replicas ever believe they hold the same lease at
once (mutual exclusion is the backend's job — see
``CoordinationBackend.lease_acquire``/``lease_renew``'s docstrings).

In ``memory`` mode (the zero-config, single-process default) the lease
is process-local: nothing else in the process ever contends for it, so
the very first ``lease_acquire`` always succeeds and every subsequent
``lease_renew`` from the same holder always succeeds too (barring a
``ttl_s`` shorter than the renew cadence, which callers should not
configure). The net effect is exactly today's pre-lease behavior —
``start()`` runs once at boot and keeps running for the process
lifetime — with zero new failure modes introduced for the common
single-container deployment.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from collections.abc import Awaitable, Callable

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

_release_tasks: set[asyncio.Future] = set()

#: Floor so a misconfigured/very short ``ttl_s`` (e.g. in a test) can't
#: spin the renew loop into a busy-wait.
_MIN_RENEW_INTERVAL_S = 0.05

#: Defensive cap on how long :func:`_reconcile_late_renew` waits for a
#: renew that outran the safety margin to actually finish. Independent of
#: any particular ``ttl_s`` — this only guards against a backend
#: implementation that never bounds its own calls (the whole reason
#: :class:`CoordinationUnavailable` exists is that a well-behaved backend
#: does); a real Redis client's socket timeout is a small fraction of this.
_LATE_RENEW_RECONCILE_TIMEOUT_S = 60.0


def default_holder_id() -> str:
    """``<hostname>:<pid>`` — stable per-process identity for lease
    holders. Mirrors ``app.worker.runtime.default_worker_id`` (not
    imported directly so ``app.coordination`` has no dependency on
    ``app.worker``); every lease call site in this process shares one
    holder id, which is fine — lease names are already per-consumer, so
    two leases held by the same process never collide."""
    return f"{socket.gethostname()}:{os.getpid()}"


async def _invoke(fn: Callable[[], Awaitable[None] | None]) -> None:
    """Call `fn()`, awaiting the result iff it returned an awaitable.

    Lets `start`/`stop` callables be either `async def` or plain `def`
    (a plain callback that only flips a flag or clears local state has
    no reason to be a coroutine function).
    """
    result = fn()
    if result is not None:
        await result


def _reconcile_late_renew(
    name: str,
    holder_id: str,
    renew_task: asyncio.Task[bool],
) -> None:
    """Fire-and-forget follow-up for a renew call whose ``asyncio.wait_for``
    timed out against the safety margin.

    Cancelling that ``wait_for`` wrapper does not stop the blocking backend
    call already in flight in its own thread — a ``asyncio.to_thread``
    executor future can't be interrupted once it has started running — so
    `renew_task` (shielded from that cancellation) can still complete
    *after* the caller has already called `stop()` and gone back to
    believing it holds nothing. If it turns out that late call actually
    succeeded, it extended the lease's TTL on the backend for a full extra
    ``ttl_s`` with no replica running the singleton work in the meantime —
    left alone, every replica would sit idle until that extension expires
    on its own. Wait (bounded) for the real outcome off to the side and, if
    it did succeed, best-effort release the lease right away so a healthy
    replica isn't stuck waiting it out. Never touches the caller's `held`/
    `last_ok` — by the time this is scheduled, that loop has already moved
    on to polling for reacquisition and must stay there regardless of what
    this late result turns out to be.
    """

    async def _await_then_release() -> None:
        try:
            renewed = await asyncio.wait_for(renew_task, timeout=_LATE_RENEW_RECONCILE_TIMEOUT_S)
        except (TimeoutError, CoordinationUnavailable, asyncio.CancelledError):
            return
        except Exception:
            logger.exception("lease %r: late renew reconciliation raised unexpectedly", name)
            return
        if not renewed:
            return
        logger.warning(
            "lease %r: a renew already treated as a stop-worthy timeout landed late and "
            "succeeded; releasing it now so another replica isn't stuck waiting out the "
            "extended ttl_s",
            name,
        )
        try:
            await asyncio.to_thread(coordination().lease_release, name, holder_id)
        except CoordinationUnavailable:
            pass

    release_task = asyncio.ensure_future(_await_then_release())
    _release_tasks.add(release_task)
    release_task.add_done_callback(_release_tasks.discard)


async def run_with_lease(
    name: str,
    holder_id: str,
    *,
    ttl_s: int = 15,
    start: Callable[[], Awaitable[None] | None],
    stop: Callable[[], Awaitable[None] | None],
) -> None:
    """Acquire-or-wait loop around a named lease, running until cancelled.

    While not holding the lease: poll `coordination().lease_acquire`
    every ``ttl_s / 3`` seconds. On success, call `start()` and switch to
    the renew phase. If `start()` raises, this holder never actually
    began delivering the singleton work, so holding onto the lease would
    starve every other replica for no benefit: log the failure, best-effort
    `coordination().lease_release` the lease immediately (so a healthier
    replica can pick it up right away rather than waiting out this
    holder's `ttl_s`), back off for ``ttl_s`` seconds (so a `start()` that
    fails deterministically — e.g. a persistently unreachable upstream —
    doesn't spin this replica in a hot acquire/fail loop), then re-enter
    the acquire loop.

    All three `coordination()` lease calls (`lease_acquire`, `lease_renew`,
    `lease_release`) run via `asyncio.to_thread` — the Redis backend makes
    a blocking socket call per invocation, and this loop's own sleeps are
    the only other thing sharing the event loop with everything else the
    process is serving; without the offload, a slow/hung Redis round-trip
    on this heartbeat would stall unrelated request handling for the
    whole process.

    While holding the lease: sleep ``ttl_s / 3`` then call
    `coordination().lease_renew`. A `False` return means the lease was
    lost (expired and taken by another holder, or released out from
    under us) — call `stop()` and go back to polling for acquisition.
    A `CoordinationUnavailable` from `lease_renew` is tolerated, but only
    relative to the last time this holder actually confirmed it still
    held the lease (its last successful acquire/renew) — never relative
    to when the outage started. Once ``ttl_s`` minus one renew interval
    has elapsed since that last success, this holder stops *before* the
    lease can have expired on the backend (a healthier replica is free
    to take over at ``ttl_s``, and this holder must have already let go
    by then): call `stop()` and resume polling. Measuring from the first
    failed renew instead would let a partitioned holder keep believing it
    holds the lease for up to one extra renew interval past actual
    expiry — long enough for another replica to legitimately acquire it
    first, breaking mutual exclusion.

    That safety margin is only as good as the assumption that a single
    `lease_renew` call cannot itself run long enough to eat it: each
    renew is wrapped in `asyncio.wait_for` with whatever's left of the
    margin as of the moment it's issued (never the backend's own socket
    timeout, which can be a large fraction of ``ttl_s``) — a renew that
    is still hanging when the margin runs out is treated exactly like a
    `CoordinationUnavailable`, i.e. `stop()` is called right away rather
    than after the socket eventually times out. Cancelling that
    `wait_for` does not, and cannot, stop the underlying blocking call
    already running in its own thread — so it can still land on the
    backend *after* `stop()` has already run, extending the lease's TTL
    for a full extra ``ttl_s`` with nobody actually doing the work. See
    :func:`_reconcile_late_renew`, scheduled for exactly that call,
    which best-effort releases the lease if it turns out to have
    succeeded late, rather than leaving every replica idle until that
    extension expires on its own. The one gap this cannot close: a
    *successful* acquire/renew is timestamped when its response reaches
    this process, which is always at or after the moment the backend
    actually started (or extended) the lease's own TTL — a round-trip's
    worth of optimism baked into ``last_ok``. In practice that is small
    next to the safety margin (both bounded by the same backend call
    timeout) and is not itself compensated for here.

    On cancellation (caller shutdown): call `stop()` if currently
    holding the lease, then best-effort `coordination().lease_release`
    (a no-op if the lease already expired/moved on), then re-raise
    `CancelledError` so the caller's own `await task` unwinds normally.

    Never returns on its own — the caller is expected to run this as a
    background `asyncio.Task` and cancel it at shutdown (see the three
    call sites' shutdown code for the exact pattern).
    """
    renew_interval = max(ttl_s / 3, _MIN_RENEW_INTERVAL_S)
    # Stop *before* the lease can have expired on the backend, not merely
    # before it has been unreachable for a full ttl_s: the safety margin is
    # one renew interval, so the last chance to detect an outage and call
    # stop() lands at least one tick ahead of the moment another replica is
    # free to acquire the same lease.
    safety_margin = renew_interval
    stop_after_s = ttl_s - safety_margin
    if renew_interval >= stop_after_s:
        raise ValueError(
            f"run_with_lease({name!r}): ttl_s={ttl_s} is too small for its renew "
            f"interval ({renew_interval:.2f}s) — the {safety_margin:.2f}s safety "
            "margin would leave no room to detect an outage before the lease "
            "expires; increase ttl_s or shorten the renew cadence"
        )
    held = False
    # Monotonic time this holder last confirmed (via acquire or renew) that
    # it actually holds the lease. The stop decision below is always
    # relative to this, never to when an outage started — see the
    # docstring's `CoordinationUnavailable` paragraph.
    last_ok: float | None = None
    try:
        while True:
            if not held:
                try:
                    acquired = await asyncio.to_thread(coordination().lease_acquire, name, holder_id, ttl_s=ttl_s)
                except CoordinationUnavailable:
                    logger.warning(
                        "lease %r: coordination backend unavailable while acquiring; retrying in %.1fs",
                        name,
                        renew_interval,
                    )
                    await asyncio.sleep(renew_interval)
                    continue
                if not acquired:
                    await asyncio.sleep(renew_interval)
                    continue
                held = True
                last_ok = time.monotonic()
                logger.info("lease %r: acquired by %s", name, holder_id)
                try:
                    await _invoke(start)
                except Exception:
                    # start() never got the singleton work running, so
                    # holding the lease buys nothing except starving every
                    # other replica -> release it immediately (best-effort;
                    # a backend outage here just means the lease expires on
                    # its own ttl_s instead) and back off before retrying so
                    # a deterministically-failing start() doesn't spin this
                    # replica in a hot acquire/fail loop.
                    logger.exception(
                        "lease %r: start() failed after acquiring; releasing lease and backing off %ds before retrying",
                        name,
                        ttl_s,
                    )
                    held = False
                    last_ok = None
                    try:
                        await asyncio.to_thread(coordination().lease_release, name, holder_id)
                    except CoordinationUnavailable:
                        pass
                    await asyncio.sleep(ttl_s)
                continue

            await asyncio.sleep(renew_interval)
            # Bound the call itself, not just the check after it: a renew
            # that blocks for its full socket timeout (see
            # ``app.coordination.factory``'s ``_REDIS_SOCKET_TIMEOUT_S``)
            # must not be allowed to push the *next* elapsed-time check past
            # the safety deadline on its own — that gap is exactly what let
            # a stuck-but-not-yet-failed renew delay stop() past actual
            # lease expiry. ``remaining`` is what's left of the safety
            # margin as of *now*; the call is not allowed to run longer.
            remaining = max((last_ok + stop_after_s) - time.monotonic(), 0.0) if last_ok is not None else 0.0
            # A real asyncio.Task (not a bare coroutine), and shielded from
            # the wait_for below: if the timeout fires, cancelling the
            # shield wrapper must not cancel this task itself, or its
            # eventual real result (see _reconcile_late_renew) would be
            # lost rather than merely delayed.
            renew_task: asyncio.Task[bool] = asyncio.ensure_future(
                asyncio.to_thread(coordination().lease_renew, name, holder_id, ttl_s=ttl_s)
            )
            try:
                renewed = await asyncio.wait_for(asyncio.shield(renew_task), timeout=remaining)
            except (TimeoutError, CoordinationUnavailable):
                now = time.monotonic()
                # last_ok is always set here (it's assigned right after
                # every successful acquire/renew, and this branch is only
                # reachable while held == True), but fall back to "elapsed"
                # so a future refactor can't turn this into a crash.
                elapsed = now - last_ok if last_ok is not None else stop_after_s
                if elapsed < stop_after_s:
                    logger.warning(
                        "lease %r: coordination backend unavailable while renewing "
                        "(%.1fs since last confirmed hold); tolerating for up to %.1fs before stopping",
                        name,
                        elapsed,
                        stop_after_s,
                    )
                    continue
                logger.warning(
                    "lease %r: coordination backend unavailable for %.1fs since last confirmed hold "
                    "(>= %.1fs safety margin before ttl_s=%ds expiry); stopping consumer and "
                    "re-entering acquire loop",
                    name,
                    elapsed,
                    stop_after_s,
                    ttl_s,
                )
                held = False
                last_ok = None
                await _invoke(stop)
                if not renew_task.done():
                    # Only reachable via the TimeoutError branch above (a
                    # CoordinationUnavailable means the call already failed
                    # and renew_task is done) — the call is still running
                    # in the background and might yet succeed late.
                    _reconcile_late_renew(name, holder_id, renew_task)
                continue

            last_ok = time.monotonic()
            if not renewed:
                logger.warning(
                    "lease %r: lost (renew failed); stopping consumer and re-entering acquire loop",
                    name,
                )
                held = False
                last_ok = None
                await _invoke(stop)
    except asyncio.CancelledError:
        logger.info("lease %r: cancelled (holder=%s, held=%s); stopping and releasing", name, holder_id, held)
        if held:
            await _invoke(stop)
            try:
                await asyncio.to_thread(coordination().lease_release, name, holder_id)
            except CoordinationUnavailable:
                pass
        raise
