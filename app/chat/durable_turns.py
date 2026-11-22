from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from app.chat import routing, runtime_handoff
from app.chat.types import SessionState
from src.agent_runs import COMPLETION_UNVERIFIED, completion_verified
from src.repositories import RequiresPostgresBackend, chat_turns_repo, use_pg
from src.repositories.chat_turns_pg import (
    EVIDENCE_UNVERIFIED,
    EVIDENCE_VERIFIED,
    EXEC_AMBIGUOUS,
    EXEC_DELIVERED,
    EXEC_PENDING,
    FINALIZE_APPLIED,
    FINALIZE_FAILED,
    MAX_STOP_ATTEMPTS,
    REASON_STOPPED_BY_USER,
    REASON_STOPPED_WITH_PREVIOUS,
    RESERVATION_CONCURRENCY_CAP,
    RESERVATION_FENCED,
    RESERVATION_OK,
    RESERVATION_OPEN_TURN,
    RESERVATION_QUIESCING,
    RESERVATION_UNTRACKED,
    STOP_STATE_CONFIRMED,
    STOP_STATE_REQUESTED,
    STOP_STATE_UNCONFIRMED,
    Finalized,
)

if TYPE_CHECKING:
    from app.chat.manager import ChatManager, LiveSession

logger = logging.getLogger(__name__)

DEFAULT_OWNER_LEASE_SECONDS = 120.0
DEFAULT_RETENTION_DAYS = 30
PURGE_INTERVAL_SECONDS = 3600.0
RELEASE_TIMEOUT_SECONDS = 5.0
OPERATION_TIMEOUT_SECONDS = 10.0
PREPARED_TTL_SECONDS = 30.0
MAX_TRACKED_IDS = 20
LATE_EVIDENCE_ATTEMPTS = 3
LATE_EVIDENCE_RETRY_SECONDS = 1.0

TEARDOWN_VERIFIED = "verified"
TEARDOWN_NOT_VERIFIED = "not_verified"
TEARDOWN_REFUSED = "refused"

REASON_OWNER_LOST = "owner_lost"
REASON_SERVER_RESTART = "server_restart"
REASON_DELIVERY_UNCERTAIN = "delivery_uncertain"
REASON_RUNNER_LOST = "runner_lost"

STATE_QUEUED = "queued"
STATE_RUNNING = "running"
STATE_STALE = "stale"
STATE_QUIESCING = "quiescing"


class ChatTurnQuiescing(Exception):
    pass


class ChatOwnedElsewhere(Exception):
    pass


class TurnAlreadySettled(Exception):
    pass


def enabled(config: Any = None) -> bool:
    from app.switches import switch_value

    try:
        return bool(switch_value("chat_durable_turns")) and bool(use_pg())
    except Exception:
        logger.warning("chat_durable_turns could not be resolved; treating it as off", exc_info=True)
        return False


def _positive_number(section: str, key: str, default: float) -> float:
    from app.instance_config import get_value

    raw = get_value(section, key, default=default)
    if raw is None or isinstance(raw, bool):
        return float(default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return float(default)
    return value if value > 0 else float(default)


def owner_lease_seconds() -> float:
    return _positive_number("chat", "durable_turn_lease_seconds", DEFAULT_OWNER_LEASE_SECONDS)


def retention_days() -> float:
    return _positive_number("chat", "durable_turn_retention_days", DEFAULT_RETENTION_DAYS)


def _gateway() -> str:
    return routing.this_gateway_id()


def stop_state_of(row: dict[str, Any]) -> str | None:
    if row.get("stop_requested_at") is None:
        return None
    if row.get("stop_confirmed_at") is not None:
        return STOP_STATE_CONFIRMED
    if int(row.get("stop_signal_attempts") or 0) >= MAX_STOP_ATTEMPTS or row.get("stop_expired"):
        return STOP_STATE_UNCONFIRMED
    return STOP_STATE_REQUESTED


def derive_turn_states(rows: list[dict[str, Any]], owner: dict[str, Any] | None) -> list[dict[str, Any]]:
    executing_seq = min(
        (int(r["seq"]) for r in rows if r["exec_state"] in (EXEC_DELIVERED, EXEC_AMBIGUOUS)),
        default=None,
    )
    quiescing = owner is not None and owner.get("quiesce_generation") is not None
    records: list[dict[str, Any]] = []
    for row in rows:
        if row["outcome"]:
            state = row["outcome"]
        elif row["exec_state"] == EXEC_PENDING:
            state = STATE_QUEUED
        elif quiescing:
            state = STATE_QUIESCING
        elif owner is None or not owner.get("lease_live") or int(owner["generation"]) != int(row["generation"]):
            state = STATE_STALE
        elif executing_seq is not None and int(row["seq"]) == executing_seq:
            state = STATE_RUNNING
        else:
            state = STATE_QUEUED
        records.append(
            {
                "turn_id": row["turn_id"],
                "seq": int(row["seq"]),
                "state": state,
                "exec_state": row["exec_state"],
                "evidence": row["evidence"],
                "stop": stop_state_of(row),
            }
        )
    return records


@dataclass(frozen=True)
class TurnSnapshot:
    records: list[dict[str, Any]]
    tracked: bool


def turn_snapshot(chat_id: str, turn_ids: list[str]) -> TurnSnapshot | None:
    active = enabled()
    if not active and not use_pg():
        return None
    try:
        repo = chat_turns_repo()
        if active:
            rows = repo.list_turns(chat_id, turn_ids[:MAX_TRACKED_IDS])
        else:
            rows = [
                row
                for turn_id in dict.fromkeys(turn_ids[:MAX_TRACKED_IDS])
                if (row := repo.get_turn(chat_id, turn_id)) is not None and row.get("admission_payload") is not None
            ]
            if not rows:
                return None
        owner = repo.get_owner(chat_id)
    except RequiresPostgresBackend:
        return None
    return TurnSnapshot(derive_turn_states(rows, owner), tracked=owner is not None or bool(rows))


def turn_records(chat_id: str, turn_ids: list[str]) -> list[dict[str, Any]] | None:
    snapshot = turn_snapshot(chat_id, turn_ids)
    return snapshot.records if snapshot is not None else None


class DurableTurns:
    def __init__(self, manager: ChatManager) -> None:
        self._m = manager
        self._prepared: dict[str, tuple[int, float]] = {}
        self._owned: dict[str, int] = {}
        self._recovering: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._last_purge = float("-inf")
        self._finalizing: dict[tuple[str, str], asyncio.Future] = {}
        self._pending_claims: set[asyncio.Task] = set()

    @staticmethod
    def _repo() -> Any:
        return chat_turns_repo()

    @staticmethod
    def active(live: LiveSession) -> bool:
        return live.owner_generation is not None and enabled()

    async def prepare(self, chat_id: str) -> int | None:
        if not enabled():
            return None
        cached = self._prepared.get(chat_id)
        if cached is not None and time.monotonic() - cached[1] < PREPARED_TTL_SECONDS:
            return cached[0]
        repo = self._repo()
        gateway = _gateway()
        try:
            generation = await asyncio.to_thread(repo.acquire_owner, chat_id, gateway, owner_lease_seconds())
        except sa.exc.IntegrityError as exc:
            from app.chat.manager import SessionNotFound

            raise SessionNotFound(chat_id) from exc
        if generation is None:
            raise ChatOwnedElsewhere(chat_id)
        self._owned[chat_id] = generation
        try:
            await self._recover_abandoned(chat_id, generation)
        except BaseException:
            self._owned.pop(chat_id, None)
            await self._release_quietly(chat_id, generation)
            raise
        self._prepared[chat_id] = (generation, time.monotonic())
        return generation

    async def adopt(self, live: LiveSession) -> None:
        if not enabled():
            return
        cached = self._prepared.pop(live.chat_id, None)
        if cached is not None and time.monotonic() - cached[1] < PREPARED_TTL_SECONDS:
            live.owner_generation = cached[0]
            live.owner_renewed_at = time.monotonic()
            return
        live.owner_generation = await self.prepare(live.chat_id)
        live.owner_renewed_at = time.monotonic()
        self._prepared.pop(live.chat_id, None)

    def forget(self, chat_id: str) -> None:
        for key in [k for k in self._finalizing if k[0] == chat_id]:
            self._finalizing.pop(key).cancel()

    async def release_chat(self, chat_id: str) -> None:
        self.forget(chat_id)
        self._prepared.pop(chat_id, None)
        generation = self._owned.pop(chat_id, None)
        if generation is not None:
            await self._release_quietly(chat_id, generation)

    async def clear_refs(self, live: LiveSession) -> bool:
        if live.fenced:
            return False
        try:
            return bool(
                await asyncio.wait_for(
                    asyncio.to_thread(self._repo().clear_session_refs, live.chat_id, _gateway(), live.owner_generation),
                    timeout=OPERATION_TIMEOUT_SECONDS,
                )
            )
        except Exception:
            logger.warning("clearing the sandbox reference of %s failed; it stays", live.chat_id, exc_info=True)
            return False

    async def purge_if_due(self) -> int:
        now = time.monotonic()
        if not enabled() or now - self._last_purge < PURGE_INTERVAL_SECONDS:
            return 0
        self._last_purge = now
        try:
            return int(await asyncio.to_thread(self._repo().purge_ended, retention_days()))
        except Exception:
            logger.warning("purging old chat turns failed", exc_info=True)
            return 0

    async def release_all(self, timeout: float = RELEASE_TIMEOUT_SECONDS) -> None:
        owned = list(self._owned.items())
        self._owned.clear()
        for chat_id, _ in owned:
            self.forget(chat_id)
        if not owned:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(*(self._release_quietly(chat_id, generation) for chat_id, generation in owned)),
                timeout=timeout,
            )
        except TimeoutError:
            logger.warning("releasing %d chat ownership claim(s) timed out; they lapse on their own", len(owned))

    async def _release_quietly(self, chat_id: str, generation: int) -> None:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self._repo().release_owner, chat_id, _gateway(), generation),
                timeout=RELEASE_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("releasing chat ownership of %s failed", chat_id, exc_info=True)

    async def renew(self, chat_id: str, live: LiveSession) -> None:
        if not self.active(live) or live.fenced:
            return
        if live.state == SessionState.PAUSED and not live.turns_undone:
            return
        repo = self._repo()
        gateway = _gateway()
        generation = live.owner_generation
        try:
            renewed = await asyncio.wait_for(
                asyncio.to_thread(repo.renew_owner, chat_id, gateway, generation, owner_lease_seconds()),
                timeout=OPERATION_TIMEOUT_SECONDS,
            )
            if renewed:
                live.owner_renewed_at = time.monotonic()
                return
            owner = await asyncio.wait_for(
                asyncio.to_thread(repo.get_owner, chat_id), timeout=OPERATION_TIMEOUT_SECONDS
            )
        except Exception:
            lapsed = time.monotonic() - live.owner_renewed_at >= owner_lease_seconds()
            logger.warning("renewing chat ownership of %s failed (lapsed=%s)", chat_id, lapsed, exc_info=True)
            if not lapsed:
                return
            live.fenced = True
            await self._m._fence_lost_ownership(chat_id, live)
            return
        if owner is not None and owner["owner_gateway"] == gateway and int(owner["generation"]) == generation:
            live.owner_renewed_at = time.monotonic()
            return
        logger.warning("chat ownership of %s was taken by another gateway; fencing the local session", chat_id)
        live.fenced = True
        await self._m._fence_lost_ownership(chat_id, live)

    @contextlib.asynccontextmanager
    async def _heartbeat(self, chat_id: str, generation: int) -> AsyncIterator[None]:
        async def beat() -> None:
            while True:
                await asyncio.sleep(owner_lease_seconds() / 3)
                try:
                    await asyncio.to_thread(
                        self._repo().renew_owner, chat_id, _gateway(), generation, owner_lease_seconds()
                    )
                except Exception:
                    logger.warning("ownership heartbeat for %s failed", chat_id, exc_info=True)

        task = asyncio.create_task(beat())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def still_owner(self, live: LiveSession) -> bool:
        if not self.active(live):
            return True
        try:
            owner = await asyncio.wait_for(
                asyncio.to_thread(self._repo().get_owner, live.chat_id), timeout=OPERATION_TIMEOUT_SECONDS
            )
        except Exception:
            logger.warning("reading the owner of %s failed; assuming it is still ours", live.chat_id, exc_info=True)
            return True
        return bool(
            owner is not None
            and owner["owner_gateway"] == _gateway()
            and int(owner["generation"]) == live.owner_generation
        )

    async def renew_prepared(self, chat_id: str, generation: int | None) -> None:
        if generation is None:
            return
        if self._owned.get(chat_id) != generation:
            raise ChatOwnedElsewhere(chat_id)
        gateway = _gateway()
        renewed = await asyncio.wait_for(
            asyncio.to_thread(lambda: self._repo().renew_owner(chat_id, gateway, generation, owner_lease_seconds())),
            timeout=OPERATION_TIMEOUT_SECONDS,
        )
        if not renewed or self._owned.get(chat_id) != generation:
            raise ChatOwnedElsewhere(chat_id)

    async def renew_for_resume(self, live: LiveSession) -> None:
        if not self.active(live):
            return
        if live.fenced:
            raise ChatOwnedElsewhere(live.chat_id)
        from app.chat.critical_threads import critical_thread

        async with asyncio.timeout(OPERATION_TIMEOUT_SECONDS):
            renewed = await critical_thread(
                self._repo().renew_owner, live.chat_id, _gateway(), live.owner_generation, owner_lease_seconds()
            )
        if not renewed:
            live.fenced = True
            await self._m._fence_lost_ownership(live.chat_id, live)
            raise ChatOwnedElsewhere(live.chat_id)
        live.owner_renewed_at = time.monotonic()

    async def verify_dispatchable(self, live: LiveSession) -> None:
        if not self.active(live):
            return
        if live.quiescing:
            self._schedule_recovery(live, REASON_DELIVERY_UNCERTAIN)
            raise ChatTurnQuiescing(live.chat_id)
        if live.fenced or not await self.still_owner(live):
            if not live.fenced:
                live.fenced = True
                await self._m._fence_lost_ownership(live.chat_id, live)
            raise ChatOwnedElsewhere(live.chat_id)

    def tracks(self, live: LiveSession, turn_id: str | None) -> bool:
        return bool(turn_id) and turn_id in live.durable_turns and self.active(live)

    async def reserve(self, live: LiveSession, turn_id: str, sender_email: str | None) -> bool:
        if not self.active(live):
            return False
        if live.quiescing:
            self._schedule_recovery(live, REASON_DELIVERY_UNCERTAIN)
            raise ChatTurnQuiescing(live.chat_id)
        if live.fenced:
            raise ChatOwnedElsewhere(live.chat_id)
        if self._m._agent_job_turns.get(live.chat_id, turn_id) is not None:
            return False
        cap_options: dict[str, Any] = {}
        if use_pg():
            from app.chat.config import concurrency_cap_for

            sender = sender_email or live.user_email
            active = await asyncio.to_thread(self._m.cap_counted_session_ids, sender)
            cap_options = {
                "concurrency_limit": concurrency_cap_for(self._m._config, sender),
                "other_active_chat_ids": tuple(sorted(active - {live.chat_id})),
            }
        reservation = await asyncio.to_thread(
            self._repo().reserve_turn,
            live.chat_id,
            turn_id,
            _gateway(),
            live.owner_generation,
            getattr(live.handle, "sandbox_id", None) or None,
            sender_email or live.user_email,
            owner_lease_seconds(),
            **cap_options,
        )
        if reservation.status == RESERVATION_CONCURRENCY_CAP:
            from app.chat.manager import ConcurrencyCapHit

            raise ConcurrencyCapHit("The active conversation limit was reached")
        if reservation.status == RESERVATION_OK:
            live.durable_turns.add(turn_id)
            live.owner_renewed_at = time.monotonic()
            return True
        if reservation.status in (RESERVATION_QUIESCING, RESERVATION_OPEN_TURN):
            raise ChatTurnQuiescing(live.chat_id)
        if reservation.status == RESERVATION_UNTRACKED:
            raise TurnAlreadySettled(turn_id)
        if reservation.status == RESERVATION_FENCED:
            live.fenced = True
            raise ChatOwnedElsewhere(live.chat_id)
        return False

    def _own_pending_claim(self, work: Any) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._pending_claims.add(task)
        task.add_done_callback(self._pending_claims.discard)
        task.add_done_callback(lambda done: not done.cancelled() and done.exception())
        return task

    async def settle_pending_claims(self, timeout: float | None) -> None:
        deadline = None if timeout is None else time.monotonic() + max(timeout, 0.0)
        while self._pending_claims:
            remaining = None if deadline is None else max(deadline - time.monotonic(), 0.0)
            _done, pending = await asyncio.wait(self._pending_claims, timeout=remaining)
            if pending:
                logger.warning("Pending claim writes remain owned through shutdown settlement")
                return

    async def _abandon_pending_claim(
        self, live: LiveSession, turn_id: str, owner: str, generation: int, claiming: asyncio.Task
    ) -> None:
        claimed = await asyncio.shield(claiming)
        if claimed.status != "claimed":
            return
        await self._settle_unwritten_admission(live.chat_id, turn_id, owner, generation)

    async def _settle_unwritten_admission(self, chat_id: str, turn_id: str, owner: str, generation: int) -> None:
        applied = await asyncio.to_thread(self._repo().settle_not_submitted, chat_id, turn_id, owner, generation)
        if applied:
            await asyncio.to_thread(
                self._repo().record_done,
                chat_id,
                turn_id,
                owner,
                generation,
                evidence=EVIDENCE_VERIFIED,
                evidence_source="not_submitted",
                failure_reason=None,
            )
            await self._m.publish_admitted_turn_state(chat_id, turn_id)

    async def claim_pending(self, live: LiveSession, row: dict[str, Any], refusal_reason: str | None) -> Any:
        owner, generation = _gateway(), live.owner_generation
        assert generation is not None
        claiming = self._own_pending_claim(
            asyncio.to_thread(
                self._repo().claim_pending_for_dispatch,
                live.chat_id,
                row["turn_id"],
                gateway=owner,
                generation=generation,
                sandbox_id=getattr(live.handle, "sandbox_id", None),
                actor_user_id=row["admission_payload"]["actor_user_id"],
                refusal_reason=refusal_reason,
            )
        )
        try:
            claimed = await asyncio.shield(claiming)
        except asyncio.CancelledError:
            cleanup = self._own_pending_claim(
                self._abandon_pending_claim(live, row["turn_id"], owner, generation, claiming)
            )
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            if not cleanup.cancelled() and cleanup.exception() is not None:
                logger.warning(
                    "Cancelled pending claim cleanup failed for %s", live.chat_id, exc_info=cleanup.exception()
                )
            raise
        if claimed.status == "claimed":
            live.durable_turns.add(row["turn_id"])
            live.owner_renewed_at = time.monotonic()
        await self._m.publish_admitted_turn_state(live.chat_id, row["turn_id"])
        if claimed.status == "fenced":
            raise ChatOwnedElsewhere(live.chat_id)
        if claimed.status == "quiescing":
            raise ChatTurnQuiescing(live.chat_id)
        if claimed.status != "claimed":
            raise TurnAlreadySettled(row["turn_id"])
        return claimed

    async def settle_unwritten_admission(self, live: LiveSession, turn_id: str) -> None:
        generation = live.owner_generation
        if generation is None:
            return
        cleanup = self._own_pending_claim(
            self._settle_unwritten_admission(live.chat_id, turn_id, _gateway(), generation)
        )
        await asyncio.shield(cleanup)
        live.durable_turns.discard(turn_id)

    async def mark_delivered(self, live: LiveSession, turn_id: str) -> None:
        if not self.tracks(live, turn_id):
            return
        try:
            await asyncio.to_thread(
                self._repo().mark_delivered, live.chat_id, turn_id, _gateway(), live.owner_generation
            )
            if use_pg():
                await self._m.publish_admitted_turn_state(live.chat_id, turn_id)
        except Exception:
            logger.warning("recording delivery of turn %s in %s failed", turn_id, live.chat_id, exc_info=True)

    async def settle_failed_delivery(self, live: LiveSession, turn_id: str, write_started: bool) -> None:
        if not self.tracks(live, turn_id):
            return
        repo = self._repo()
        write = repo.mark_ambiguous if write_started else repo.settle_not_submitted
        try:
            await asyncio.wait_for(
                asyncio.to_thread(write, live.chat_id, turn_id, _gateway(), live.owner_generation),
                timeout=OPERATION_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("settling failed delivery of %s in %s failed", turn_id, live.chat_id, exc_info=True)
            if write_started:
                live.quiescing = True
                self._schedule_recovery(live, REASON_DELIVERY_UNCERTAIN)
            return
        if not write_started:
            live.durable_turns.discard(turn_id)
            self._announce_turn(live, turn_id, outcome="not_answered")
            return
        live.quiescing = True
        self._schedule_recovery(live, REASON_DELIVERY_UNCERTAIN)

    async def on_done(self, live: LiveSession, turn_id: str | None, completion: str) -> None:
        if not self.tracks(live, turn_id):
            return
        verified = completion_verified(completion)
        failure = live.turn_error_kind or live.last_turn_outcome or "no_answer"
        pending = self._finalizing.get((live.chat_id, turn_id))
        deferred = False
        if pending is not None and not pending.done():
            await asyncio.wait({pending}, timeout=OPERATION_TIMEOUT_SECONDS)
            deferred = not pending.done()
        try:
            await asyncio.wait_for(
                asyncio.to_thread(
                    self._repo().record_done,
                    live.chat_id,
                    turn_id,
                    _gateway(),
                    live.owner_generation,
                    evidence=EVIDENCE_VERIFIED if verified else EVIDENCE_UNVERIFIED,
                    evidence_source=completion if verified else "done_unverified",
                    failure_reason=None if deferred else failure,
                ),
                timeout=OPERATION_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("recording the end of turn %s in %s failed", turn_id, live.chat_id, exc_info=True)
            return
        if deferred and pending is not None:
            pending.add_done_callback(lambda _f: self._schedule_fail_unanswered(live, turn_id, failure))
        live.durable_turns.discard(turn_id)
        fields: dict[str, Any] = {"exec_state": "ended", "evidence": "verified" if verified else "unverified"}
        fields.update(await self._stop_fields_after_done(live, turn_id, verified))
        self._announce_turn(live, turn_id, **fields)

    async def route_late_done(self, live: LiveSession, frame: dict[str, Any], completion: str) -> bool:
        turn_id = frame.get("turn_id")
        if not isinstance(turn_id, str) or not turn_id or not self.active(live):
            return False
        if turn_id in live.turns_undone or turn_id in live.durable_turns:
            return False
        task = asyncio.get_running_loop().create_task(self._record_late_evidence(live, turn_id, completion))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _record_late_evidence(self, live: LiveSession, turn_id: str, completion: str) -> None:
        verified = completion_verified(completion)
        for attempt in range(LATE_EVIDENCE_ATTEMPTS):
            try:
                recorded = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._repo().record_late_evidence,
                        live.chat_id,
                        turn_id,
                        evidence=EVIDENCE_VERIFIED if verified else EVIDENCE_UNVERIFIED,
                        evidence_source=completion if verified else "done_unverified",
                    ),
                    timeout=OPERATION_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.warning(
                    "recording late evidence for turn %s in %s failed (attempt %d)",
                    turn_id,
                    live.chat_id,
                    attempt + 1,
                    exc_info=True,
                )
                await asyncio.sleep(LATE_EVIDENCE_RETRY_SECONDS * 2**attempt)
                continue
            if not recorded:
                return
            fields: dict[str, Any] = {"evidence": "verified" if verified else "unverified"}
            fields.update(await self._stop_fields_after_done(live, turn_id, verified))
            self._announce_turn(live, turn_id, **fields)
            return
        logger.warning("late evidence for turn %s in %s could not be recorded; giving up", turn_id, live.chat_id)

    async def _stop_fields_after_done(self, live: LiveSession, turn_id: str, verified: bool) -> dict[str, Any]:
        if not verified:
            return {}
        try:
            turn = await asyncio.wait_for(
                asyncio.to_thread(self._repo().get_turn, live.chat_id, turn_id), timeout=OPERATION_TIMEOUT_SECONDS
            )
        except Exception:
            logger.warning("reading the stop state of %s in %s failed", turn_id, live.chat_id, exc_info=True)
            return {}
        stop = stop_state_of(turn) if turn is not None else None
        if stop is None:
            return {}
        fields: dict[str, Any] = {"stop": stop}
        if turn.get("outcome"):
            fields["outcome"] = turn["outcome"]
        return fields

    async def finalize(
        self,
        live: LiveSession,
        turn_id: str,
        outcome: str,
        reason: str | None,
        message: dict[str, Any] | None,
    ) -> Finalized:
        key = (live.chat_id, turn_id)
        future = asyncio.ensure_future(
            asyncio.to_thread(
                self._repo().finalize_outcome,
                live.chat_id,
                turn_id,
                _gateway(),
                live.owner_generation,
                outcome=outcome,
                reason=reason,
                message=message,
            )
        )
        self._finalizing[key] = future

        def settled(done: asyncio.Future) -> None:
            if self._finalizing.get(key) is done:
                del self._finalizing[key]
            if not done.cancelled():
                done.exception()

        timed_out = False

        def announce_late(done: asyncio.Future) -> None:
            if not timed_out or done.cancelled() or done.exception() is not None:
                return
            late = done.result()
            if late.status == FINALIZE_APPLIED:
                self._announce_turn(live, turn_id, outcome=outcome, late=True)

        future.add_done_callback(settled)
        future.add_done_callback(announce_late)
        try:
            result = await asyncio.wait_for(asyncio.shield(future), timeout=OPERATION_TIMEOUT_SECONDS)
        except Exception:
            timed_out = True
            logger.exception("recording the outcome of turn %s in %s failed", turn_id, live.chat_id)
            return Finalized(FINALIZE_FAILED)
        if result.status == FINALIZE_APPLIED:
            self._announce_turn(live, turn_id, outcome=outcome)
        return result

    def _schedule_fail_unanswered(self, live: LiveSession, turn_id: str, reason: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._fail_unanswered(live, turn_id, reason))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _fail_unanswered(self, live: LiveSession, turn_id: str, reason: str) -> None:
        try:
            await asyncio.wait_for(
                asyncio.to_thread(
                    self._repo().fail_unanswered, live.chat_id, turn_id, _gateway(), live.owner_generation, reason
                ),
                timeout=OPERATION_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning("failing the unanswered turn %s of %s failed", turn_id, live.chat_id, exc_info=True)

    def _announce_turn(self, live: LiveSession, turn_id: str, **fields: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        frame = {"type": "turn_state", "turn_id": turn_id, **fields}
        task = loop.create_task(self._broadcast_quietly(live, frame))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _broadcast_quietly(self, live: LiveSession, frame: dict[str, Any]) -> None:
        try:
            await self._m._broadcast(live, frame)
        except Exception:
            logger.warning("broadcasting %s for %s failed", frame.get("type"), live.chat_id, exc_info=True)

    async def teardown_matching(self, sandbox_id: str | None, *, fixed_session: Any = None) -> str:
        if not isinstance(sandbox_id, str) or not sandbox_id:
            return TEARDOWN_REFUSED
        if fixed_session is not None and runtime_handoff.runtime_of_ref(sandbox_id) == "docker":
            verified = await self._m._terminate_within_deadline(
                sandbox_id, operation=self._m._release_foreign_docker_sandbox(fixed_session, verify=True)
            )
        else:
            verified = await self._m._terminate_within_deadline(sandbox_id)
        return TEARDOWN_VERIFIED if verified is True else TEARDOWN_NOT_VERIFIED

    def _holds_handle_bound_to(self, sandbox_id: str, disposed: LiveSession | None) -> bool:
        for live in self._m._live.values():
            if live is disposed:
                continue
            if live.handle is not None and getattr(live.handle, "sandbox_id", None) == sandbox_id:
                return True
        return False

    def _isolated_on_new_handle(self, sandbox_id: str, disposed: LiveSession | None) -> bool:
        if getattr(self._m._provider, "isolates_turns_on_new_handle", False) is not True:
            return False
        return not self._holds_handle_bound_to(sandbox_id, disposed)

    async def quiesce_and_recover(
        self,
        chat_id: str,
        generation: int,
        sandbox_id: str | None,
        max_turn_generation: int,
        reason: str,
        *,
        stop_runner: Callable[[], Awaitable[LiveSession | None]] | None = None,
        partials: dict[str, dict[str, Any]] | None = None,
        clear_flag: bool = True,
        stop_turn_id: str | None = None,
        on_verified: Callable[[], None] | None = None,
    ) -> bool:
        repo = self._repo()
        gateway = _gateway()
        if not await asyncio.to_thread(repo.renew_owner, chat_id, gateway, generation, owner_lease_seconds()):
            return False
        if stop_turn_id is None:
            if not await asyncio.to_thread(repo.begin_quiesce, chat_id, gateway, generation, sandbox_id):
                return False
        else:
            if sandbox_id is None:
                return False
            begun = await asyncio.to_thread(
                repo.begin_stop_quiesce, chat_id, gateway, generation, stop_turn_id, sandbox_id
            )
            if not begun.begun:
                logger.info("stop of turn %s in %s not escalated: %s", stop_turn_id, chat_id, begun.reason)
                return False
        disposed = await stop_runner() if stop_runner is not None else None
        current_session = await asyncio.to_thread(self._m._repo.get_session, chat_id)
        fixed = current_session is not None and current_session.relay_protocol_version in (0, 4, 5)
        if current_session is not None and fixed and current_session.sandbox_id != sandbox_id:
            return False
        verified = False
        allowed = sandbox_id is None
        if sandbox_id is not None:
            async with self._heartbeat(chat_id, generation):
                teardown = await self.teardown_matching(
                    sandbox_id, **({"fixed_session": current_session} if fixed else {})
                )
            if teardown == TEARDOWN_VERIFIED:
                allowed = verified = True
                if on_verified is not None:
                    on_verified()
            elif not fixed and teardown == TEARDOWN_NOT_VERIFIED and self._isolated_on_new_handle(sandbox_id, disposed):
                allowed = True
        if not allowed:
            logger.warning("chat %s: sandbox %s is not verified stopped; input stays refused", chat_id, sandbox_id)
            return False
        recovered = await asyncio.to_thread(
            repo.recover,
            chat_id,
            gateway,
            generation,
            sandbox_id,
            max_turn_generation,
            verified=verified,
            reason=reason,
            partials=partials,
            clear_flag=clear_flag,
            **({"stop_turn_id": stop_turn_id} if stop_turn_id is not None else {}),
        )
        if recovered is not None:
            self._announce_recovered(chat_id, recovered)
        return recovered is not None

    def _announce_recovered(self, chat_id: str, recovered: list[Any]) -> None:
        live = self._m._live.get(chat_id)
        if live is None:
            return
        for turn in recovered:
            fields: dict[str, Any] = {"exec_state": "quiesced"}
            if turn.outcome:
                fields["outcome"] = turn.outcome
            if turn.stop_confirmed:
                fields["stop"] = STOP_STATE_CONFIRMED
            self._announce_turn(live, turn.turn_id, **fields)

    async def _recover_abandoned(self, chat_id: str, generation: int) -> None:
        repo = self._repo()
        abandoned = await asyncio.to_thread(repo.find_abandoned, chat_id, generation)
        owner = await asyncio.to_thread(repo.get_owner, chat_id)
        pending: list[tuple[str | None, int]] = [(row["sandbox_id"], int(row["max_generation"])) for row in abandoned]
        flagged = owner.get("quiesce_sandbox_id") if owner and owner.get("quiesce_generation") is not None else None
        if flagged is not None and all(sandbox != flagged for sandbox, _ in pending):
            pending.append((flagged, generation - 1))
        for index, (sandbox_id, max_generation) in enumerate(pending):
            last = index == len(pending) - 1
            if not await self.quiesce_and_recover(
                chat_id, generation, sandbox_id, max_generation, REASON_OWNER_LOST, clear_flag=last
            ):
                raise ChatTurnQuiescing(chat_id)

    def _schedule_recovery(self, live: LiveSession, reason: str) -> None:
        if live.chat_id in self._recovering:
            return
        self._recovering.add(live.chat_id)
        task = asyncio.create_task(self._recover_live(live, reason))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _recover_live(self, live: LiveSession, reason: str) -> None:
        chat_id = live.chat_id
        try:
            recovered = False
            async with self._m._get_session_lock(chat_id):
                if self._m._live.get(chat_id) is not live or not self.active(live):
                    return
                recovered = await self._stop_and_recover(live, reason)
            if recovered:
                await self._m.kill(chat_id, reason="delivery_uncertain")
        except Exception:
            logger.exception("recovering the quiesced session %s failed", chat_id)
        finally:
            self._recovering.discard(chat_id)

    async def _dispose_handle(self, live: LiveSession) -> LiveSession | None:
        if live.handle is None:
            return live
        try:
            await asyncio.wait_for(live.handle.kill(), timeout=OPERATION_TIMEOUT_SECONDS)
        except Exception:
            logger.warning("stopping the runner of %s failed", live.chat_id, exc_info=True)
            return None
        return live

    async def _stop_local_runner(self, live: LiveSession) -> LiveSession | None:
        live.state = SessionState.DEAD
        current = asyncio.current_task()
        for task in list(live.tasks):
            if task is not current and not task.done():
                task.cancel()
        return await self._dispose_handle(live)

    async def _stop_and_recover(
        self, live: LiveSession, reason: str, partials: dict[str, dict[str, Any]] | None = None
    ) -> bool:
        chat_id = live.chat_id
        generation = live.owner_generation
        async with live._stdin_lock:
            groups = await asyncio.to_thread(self._repo().open_turn_sandboxes, chat_id, generation)
            for index, group in enumerate(groups):
                ok = await self.quiesce_and_recover(
                    chat_id,
                    generation,
                    group["sandbox_id"],
                    int(group["max_generation"]),
                    reason,
                    stop_runner=lambda: self._stop_local_runner(live),
                    partials=partials,
                    clear_flag=index == len(groups) - 1,
                )
                if not ok:
                    await self._release_quietly(chat_id, generation)
                    return False
        return True

    async def teardown_settled(self, live: LiveSession) -> bool:
        if not self.active(live):
            return False
        try:
            if await self.has_open_turns(live):
                return False
            return not await asyncio.to_thread(self._repo().has_unresolved_stops, live.chat_id)
        except Exception:
            logger.warning("reading the open turns of %s failed", live.chat_id, exc_info=True)
            return False

    async def stop_unconfirmed(self, live: LiveSession) -> bool:
        if not self.active(live):
            return False
        try:
            return bool(await asyncio.to_thread(self._repo().has_unconfirmed_stops, live.chat_id))
        except Exception:
            logger.warning("reading the stop state of %s failed", live.chat_id, exc_info=True)
            return True

    async def _stop_runner_for_stop(self, live: LiveSession) -> LiveSession | None:
        live.cancel_teardown_pending = True
        live.stop_teardown_pending = True
        return await self._stop_local_runner(live)

    async def stop_confirmed(self, chat_id: str, turn_id: str) -> bool:
        try:
            turn = await asyncio.wait_for(
                asyncio.to_thread(self._repo().get_turn, chat_id, turn_id), timeout=OPERATION_TIMEOUT_SECONDS
            )
        except Exception:
            logger.warning("reading turn %s of %s failed", turn_id, chat_id, exc_info=True)
            return False
        return bool(turn is not None and turn.get("stop_confirmed_at") is not None)

    async def escalate_stop(self, chat_id: str, turn_id: str, live: LiveSession | None) -> bool:
        if getattr(self._m._provider, "verifies_termination", False) is not True:
            return False
        turn = await asyncio.to_thread(self._repo().get_turn, chat_id, turn_id)
        sandbox_id = turn.get("sandbox_id") if turn is not None else None
        if (
            turn is None
            or not sandbox_id
            or turn.get("stop_requested_at") is None
            or turn.get("stop_confirmed_at") is not None
            or turn["exec_state"] not in (EXEC_DELIVERED, EXEC_AMBIGUOUS)
        ):
            return False
        if live is not None:
            if not self.active(live) or live.fenced:
                return False
            recovered = await self.quiesce_and_recover(
                chat_id,
                live.owner_generation,
                sandbox_id,
                live.owner_generation,
                REASON_STOPPED_WITH_PREVIOUS,
                stop_runner=lambda: self._stop_runner_for_stop(live),
                partials=self._m._partial_snapshot(live, REASON_STOPPED_BY_USER),
                stop_turn_id=turn_id,
                on_verified=lambda: setattr(live, "stop_teardown_verified", True),
            )
            if not recovered and live.state == SessionState.DEAD:
                await self._release_quietly(chat_id, live.owner_generation)
            return recovered
        generation = await asyncio.to_thread(self._repo().acquire_owner, chat_id, _gateway(), owner_lease_seconds())
        if generation is None:
            return False
        try:
            return await self.quiesce_and_recover(
                chat_id,
                generation,
                sandbox_id,
                generation,
                REASON_STOPPED_WITH_PREVIOUS,
                stop_turn_id=turn_id,
            )
        finally:
            await self._release_quietly(chat_id, generation)

    async def recover_before_respawn(self, live: LiveSession) -> None:
        if not self.active(live):
            return
        chat_id = live.chat_id
        generation = live.owner_generation
        groups = await asyncio.to_thread(self._repo().open_turn_sandboxes, chat_id, generation)
        partials = self._m._partial_snapshot(live, REASON_RUNNER_LOST)
        for index, group in enumerate(groups):
            ok = await self.quiesce_and_recover(
                chat_id,
                generation,
                group["sandbox_id"],
                int(group["max_generation"]),
                REASON_RUNNER_LOST,
                stop_runner=lambda: self._dispose_handle(live),
                partials=partials,
                clear_flag=index == len(groups) - 1,
            )
            if not ok:
                raise ChatTurnQuiescing(chat_id)
        live.durable_turns.clear()

    async def has_open_turns(self, live: LiveSession) -> bool:
        if not self.active(live):
            return False
        groups = await asyncio.to_thread(self._repo().open_turn_sandboxes, live.chat_id, live.owner_generation)
        return bool(groups)

    async def _announce_restart(self, live: LiveSession) -> None:
        try:
            await self._m._broadcast(
                live,
                {
                    "type": "error",
                    "kind": "server_restarting",
                    "message": "The chat server is restarting — please resend your last message.",
                },
            )
            await self._m._broadcast(live, {"type": "done", "completion": COMPLETION_UNVERIFIED})
        except Exception:
            logger.exception("shutdown drain notice failed for %s", live.chat_id)

    async def shutdown_recover(self, live: LiveSession) -> bool:
        chat_id = live.chat_id
        try:
            if not await self.has_open_turns(live):
                return False
        except Exception:
            logger.warning(
                "shutdown: reading the open turns of %s failed; using the default pause", chat_id, exc_info=True
            )
            return False
        try:
            was_in_flight = live.turn_in_flight
            partials = self._m._partial_snapshot(live, REASON_SERVER_RESTART)
            await self._m._partial_save(live, reason=REASON_SERVER_RESTART, persist=False)
            if was_in_flight:
                await self._announce_restart(live)
            async with self._m._get_session_lock(chat_id):
                recovered = await self._stop_and_recover(live, REASON_SERVER_RESTART, partials)
            if recovered:
                await self._m.kill(chat_id, reason="server_shutdown")
            else:
                await self._m._release_routing_lease(chat_id)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await asyncio.shield(self._release_quietly(chat_id, live.owner_generation))
            raise
        except Exception:
            logger.exception("shutdown: recovering the open turns of %s failed; refs kept for the successor", chat_id)
        return True
