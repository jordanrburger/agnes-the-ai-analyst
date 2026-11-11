"""Inbound agent triggers + their deliveries — Postgres-only (A3).

No DuckDB sibling by design: ``agent_triggers`` / ``agent_trigger_deliveries``
are new app-state (``migrations/versions/0150_agent_triggers.py``), and the
PG-first ratchet makes new app-state Postgres-only. Resolving this repo on
the frozen DuckDB backend raises ``RequiresPostgresBackend``, which the
app-wide handler turns into a typed ``501``.

The repo stores the secret CIPHERTEXT only (``secret_enc``); encryption and
decryption live with the caller (``app.secrets_vault``), so this module never
holds a plaintext secret. :meth:`get` returns ``secret_enc`` for the fire
route's verifier; serializers must drop it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: Delivery statuses that make a redelivery a duplicate. Everything else
#: (``ignored``, ``rate_limited``, ``render_failed``, ``failed``) may be
#: re-claimed by a later delivery with the same id.
_TERMINAL_DELIVERY_STATUSES = ("accepted",)

#: The claim a delivery holds between winning the rate-limit slot and the
#: job actually landing in the queue — never committed as ``accepted``
#: before the enqueue succeeds (issue: a concurrent redelivery seeing
#: ``accepted`` too early would answer ``"duplicate"`` for a run that, if
#: the winner's enqueue then failed, never existed). Counted the same as
#: ``accepted`` against the hourly cap, and never re-claimable by a THIRD
#: concurrent identical delivery while it holds this status AND its lease
#: (below) has not expired.
_DISPATCHING_STATUS = "dispatching"

#: How long a ``dispatching`` claim is honoured before a retry may take it
#: over. A process that crashes between winning the claim and enqueueing the
#: job — the crash the claim exists to survive, not merely a slow enqueue —
#: would otherwise leave the delivery permanently un-retryable: every future
#: redelivery finds the same "in progress" row forever, since nothing ever
#: flips it to ``accepted`` or ``failed``. A stale claim is taken over inside
#: the SAME per-trigger advisory lock as a fresh claim, so two concurrent
#: takeover attempts still produce exactly one winner, and the winner
#: enqueues with the delivery's OWN deterministic idempotency key — reusing
#: a job that did in fact land (a crash after enqueue, before the status
#: flip) rather than ever duplicating it.
_DISPATCH_LEASE_SECONDS = 60


def _trigger_lock_key(trigger_id: str) -> str:
    """The ``pg_advisory_xact_lock(hashtext(...))`` key every claim/takeover
    operation for one trigger serializes on. Centralized so
    :meth:`AgentTriggersPgRepository.claim_guard_sql`'s caller can take the
    SAME lock (via ``JobsPgRepository.enqueue``'s ``lock_key``) around its
    guarded enqueue, closing the race a plain snapshot read of the guard
    would otherwise leave open against a concurrent takeover (see
    :meth:`AgentTriggersPgRepository.claim_guard_sql`)."""
    return f"agent_trigger:{trigger_id}"


_UPDATABLE = frozenset({"name", "event_filter", "payload_filter", "prompt_template", "enabled", "rate_limit_per_hour"})

_COLUMNS = (
    "id, agent_id, name, verifier, secret_enc, event_filter, prompt_template, enabled, "
    "rate_limit_per_hour, last_fired_at, last_status, created_at, updated_at, created_by, payload_filter"
)


def _now() -> datetime:
    return datetime.now(UTC)


def _decode_filter(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw]
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def _decode_payload_filter(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    return [c for c in raw if isinstance(c, dict)]


def _trigger_row(r: Any) -> dict[str, Any]:
    return {
        "id": r[0],
        "agent_id": r[1],
        "name": r[2],
        "verifier": r[3],
        "secret_enc": bytes(r[4]) if r[4] is not None else None,
        "event_filter": _decode_filter(r[5]),
        "prompt_template": r[6],
        "enabled": bool(r[7]),
        "rate_limit_per_hour": int(r[8]),
        "last_fired_at": r[9],
        "last_status": r[10],
        "created_at": r[11],
        "updated_at": r[12],
        "created_by": r[13],
        "payload_filter": _decode_payload_filter(r[14]),
    }


def _delivery_row(r: Any) -> dict[str, Any]:
    return {
        "trigger_id": r[0],
        "delivery_id": r[1],
        "received_at": r[2],
        "status": r[3],
        "run_id": r[4],
    }


class AgentTriggersPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    # -- triggers -----------------------------------------------------------

    def create(
        self,
        *,
        id: str,
        agent_id: str,
        name: str,
        verifier: str,
        secret_enc: bytes,
        prompt_template: str,
        created_by: str,
        event_filter: list[str] | None = None,
        payload_filter: list[dict[str, Any]] | None = None,
        enabled: bool = True,
        rate_limit_per_hour: int = 60,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_triggers
                      (id, agent_id, name, verifier, secret_enc, event_filter, payload_filter, prompt_template,
                       enabled, rate_limit_per_hour, created_by)
                    VALUES
                      (:id, :agent_id, :name, :verifier, :secret_enc, :event_filter, :payload_filter, :prompt_template,
                       :enabled, :rate_limit_per_hour, :created_by)
                    """
                ),
                {
                    "id": id,
                    "agent_id": agent_id,
                    "name": name,
                    "verifier": verifier,
                    "secret_enc": secret_enc,
                    "event_filter": json.dumps(list(event_filter or [])),
                    "payload_filter": json.dumps(list(payload_filter or [])),
                    "prompt_template": prompt_template,
                    "enabled": enabled,
                    "rate_limit_per_hour": rate_limit_per_hour,
                    "created_by": created_by,
                },
            )

    def create_within_limit(
        self,
        *,
        id: str,
        agent_id: str,
        name: str,
        verifier: str,
        secret_enc: bytes,
        prompt_template: str,
        created_by: str,
        limit: int,
        event_filter: list[str] | None = None,
        payload_filter: list[dict[str, Any]] | None = None,
        enabled: bool = True,
        rate_limit_per_hour: int = 60,
    ) -> bool:
        """Count-and-insert in ONE transaction, serialized per agent by a
        transaction-scoped advisory lock — the same pattern as
        :meth:`claim_accepted_within_limit` — so two concurrent creates
        cannot both read the same pre-insert count and both land under a
        limit neither alone would have exceeded.

        Returns ``False`` (nothing inserted) once the agent already holds
        ``limit`` triggers, ``True`` on a successful insert. A duplicate
        ``(agent_id, name)`` still raises ``sa.exc.IntegrityError`` — the
        caller's existing 409 mapping for that is unaffected; this only
        closes the COUNT race for the 20-per-agent cap.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:a))"), {"a": f"agent_triggers:agent:{agent_id}"}
            )
            count = int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_triggers WHERE agent_id = :a"), {"a": agent_id}
                ).scalar()
                or 0
            )
            if count >= limit:
                return False
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_triggers
                      (id, agent_id, name, verifier, secret_enc, event_filter, payload_filter, prompt_template,
                       enabled, rate_limit_per_hour, created_by)
                    VALUES
                      (:id, :agent_id, :name, :verifier, :secret_enc, :event_filter, :payload_filter, :prompt_template,
                       :enabled, :rate_limit_per_hour, :created_by)
                    """
                ),
                {
                    "id": id,
                    "agent_id": agent_id,
                    "name": name,
                    "verifier": verifier,
                    "secret_enc": secret_enc,
                    "event_filter": json.dumps(list(event_filter or [])),
                    "payload_filter": json.dumps(list(payload_filter or [])),
                    "prompt_template": prompt_template,
                    "enabled": enabled,
                    "rate_limit_per_hour": rate_limit_per_hour,
                    "created_by": created_by,
                },
            )
        return True

    def get(self, trigger_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_triggers WHERE id = :id"), {"id": trigger_id}
            ).first()
        return _trigger_row(r) if r is not None else None

    def get_by_name(self, agent_id: str, name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_triggers WHERE agent_id = :a AND name = :n"),
                {"a": agent_id, "n": name},
            ).first()
        return _trigger_row(r) if r is not None else None

    def list_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_triggers WHERE agent_id = :a ORDER BY created_at, id"),
                {"a": agent_id},
            ).all()
        return [_trigger_row(r) for r in rows]

    def count_for_agent(self, agent_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM agent_triggers WHERE agent_id = :a"), {"a": agent_id}
                ).scalar()
                or 0
            )

    def update(self, trigger_id: str, **fields: Any) -> None:
        with self._engine.begin() as conn:
            self.update_on(conn, trigger_id, **fields)

    @staticmethod
    def update_on(conn: Any, trigger_id: str, **fields: Any) -> None:
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"not updatable: {sorted(unknown)}")
        if not fields:
            return
        params: dict[str, Any] = {"id": trigger_id, "now": _now()}
        sets = []
        for key, value in fields.items():
            if key in ("event_filter", "payload_filter"):
                value = json.dumps(list(value or []))
            sets.append(f"{key} = :{key}")
            params[key] = value
        conn.execute(
            sa.text(f"UPDATE agent_triggers SET {', '.join(sets)}, updated_at = :now WHERE id = :id"),
            params,
        )

    def set_secret(self, trigger_id: str, secret_enc: bytes) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_triggers SET secret_enc = :s, updated_at = :now WHERE id = :id"),
                {"s": secret_enc, "now": _now(), "id": trigger_id},
            )

    def record_fire(self, trigger_id: str, status: str, *, at: datetime | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_triggers SET last_fired_at = :at, last_status = :st WHERE id = :id"),
                {"at": at or _now(), "st": status, "id": trigger_id},
            )

    def delete(self, trigger_id: str) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_trigger_deliveries WHERE trigger_id = :id"), {"id": trigger_id})
            res = conn.execute(sa.text("DELETE FROM agent_triggers WHERE id = :id"), {"id": trigger_id})
        return (res.rowcount or 0) > 0

    def delete_for_agent(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM agent_trigger_deliveries WHERE trigger_id IN "
                    "(SELECT id FROM agent_triggers WHERE agent_id = :a)"
                ),
                {"a": agent_id},
            )
            res = conn.execute(sa.text("DELETE FROM agent_triggers WHERE agent_id = :a"), {"a": agent_id})
        return int(res.rowcount or 0)

    # -- deliveries ---------------------------------------------------------

    def get_delivery(self, trigger_id: str, delivery_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(
                    "SELECT trigger_id, delivery_id, received_at, status, run_id "
                    "FROM agent_trigger_deliveries WHERE trigger_id = :t AND delivery_id = :d"
                ),
                {"t": trigger_id, "d": delivery_id},
            ).first()
        return _delivery_row(r) if r is not None else None

    def claim_delivery(
        self,
        trigger_id: str,
        delivery_id: str,
        *,
        status: str,
        run_id: str | None = None,
        received_at: datetime | None = None,
    ) -> bool:
        """Record a delivery. Returns ``False`` iff an ``accepted`` row for
        the same ``(trigger_id, delivery_id)`` already exists — that is the
        dedupe decision, made atomically by the primary key, so two
        concurrent redeliveries cannot both win. A ``dispatching`` claim is
        never overwritten either (also ``False``): only
        :meth:`claim_accepted_within_limit` may take one over, so a filtered,
        rate-limited or unrenderable redelivery of an id whose dispatch is in
        flight cannot clear the run id that dispatch is about to publish. A
        row in any other status is overwritten (its sender may legitimately
        retry). Serialized with :meth:`claim_accepted_within_limit` under the
        same per-trigger lock."""
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:t))"), {"t": _trigger_lock_key(trigger_id)})
            r = conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_trigger_deliveries (trigger_id, delivery_id, received_at, status, run_id)
                    VALUES (:t, :d, :at, :st, :run)
                    ON CONFLICT (trigger_id, delivery_id) DO UPDATE
                      SET received_at = EXCLUDED.received_at,
                          status = EXCLUDED.status,
                          run_id = EXCLUDED.run_id
                      WHERE agent_trigger_deliveries.status NOT IN :terminal
                    RETURNING trigger_id
                    """
                ).bindparams(sa.bindparam("terminal", expanding=True)),
                {
                    "t": trigger_id,
                    "d": delivery_id,
                    "at": received_at or _now(),
                    "st": status,
                    "run": run_id,
                    "terminal": [*_TERMINAL_DELIVERY_STATUSES, _DISPATCHING_STATUS],
                },
            ).first()
        return r is not None

    def claim_accepted_within_limit(
        self,
        trigger_id: str,
        delivery_id: str,
        *,
        run_id: str,
        limit: int,
        since: datetime,
        received_at: datetime | None = None,
    ) -> str:
        """Claim ``delivery_id`` as ``dispatching`` only while the trigger has
        accepted-or-dispatching fewer than ``limit`` deliveries since
        ``since`` — the count and the claim in ONE transaction, serialized
        per trigger by a transaction-scoped advisory lock, so N concurrent
        deliveries cannot all read the same pre-insert count and overshoot
        the hourly cap.

        Returns:

        - ``"dispatching"`` — this call won the claim. The caller (``app.api.
          agent_triggers.fire_trigger``) must flip the row to ``"accepted"``
          once the job is actually enqueued, not before — that is the whole
          point of this status existing rather than claiming ``"accepted"``
          directly.
        - ``"duplicate"`` — an ``accepted`` row for this delivery already
          exists (same dedupe semantics as :meth:`claim_delivery`).
        - ``"in_progress"`` — a DIFFERENT, still in-flight claim for this
          exact delivery holds ``dispatching`` right now, ITS LEASE not yet
          expired. Retryable and deliberately never ``"duplicate"``: unlike
          an ``accepted`` row, no run is guaranteed to exist yet — the
          in-flight caller's enqueue may still fail.
        - ``"rate_limited"`` — recorded as such, so the sender may redeliver
          it once there is room.

        A ``dispatching`` claim older than ``_DISPATCH_LEASE_SECONDS`` is
        instead TAKEN OVER — treated exactly like a fresh claim (falls
        through to the count-and-insert below) rather than answered
        ``"in_progress"`` forever: the caller that held it crashed before it
        could ever flip the row to ``accepted`` or ``failed``.
        """
        at = received_at or _now()
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:t))"), {"t": _trigger_lock_key(trigger_id)})
            existing = conn.execute(
                sa.text(
                    "SELECT status, received_at FROM agent_trigger_deliveries "
                    "WHERE trigger_id = :t AND delivery_id = :d"
                ),
                {"t": trigger_id, "d": delivery_id},
            ).first()
            if existing is not None and existing[0] in _TERMINAL_DELIVERY_STATUSES:
                return "duplicate"
            if existing is not None and existing[0] == _DISPATCHING_STATUS:
                claimed_at = existing[1]
                lease_expired = claimed_at is None or (at - claimed_at).total_seconds() >= _DISPATCH_LEASE_SECONDS
                if not lease_expired:
                    # Someone else's claim, still within its lease: leave
                    # their row untouched — overwriting it here would steal
                    # the run out from under whichever caller wins the
                    # enqueue race.
                    return "in_progress"
                # Lease expired: fall through and take it over below, same as
                # any other non-terminal status.
            in_flight = int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM agent_trigger_deliveries "
                        "WHERE trigger_id = :t AND status IN ('accepted', :dispatching) AND received_at >= :since "
                        # This delivery's own (expired) claim is being retried,
                        # not competing with it — counting it would rate-limit
                        # its own takeover at limit=1.
                        "AND delivery_id <> :d"
                    ),
                    {"t": trigger_id, "since": since, "dispatching": _DISPATCHING_STATUS, "d": delivery_id},
                ).scalar()
                or 0
            )
            outcome = _DISPATCHING_STATUS if in_flight < limit else "rate_limited"
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_trigger_deliveries (trigger_id, delivery_id, received_at, status, run_id)
                    VALUES (:t, :d, :at, :st, :run)
                    ON CONFLICT (trigger_id, delivery_id) DO UPDATE
                      SET received_at = EXCLUDED.received_at,
                          status = EXCLUDED.status,
                          run_id = EXCLUDED.run_id
                    """
                ),
                {
                    "t": trigger_id,
                    "d": delivery_id,
                    "at": at,
                    "st": outcome,
                    "run": run_id if outcome == _DISPATCHING_STATUS else None,
                },
            )
        return outcome

    def claim_guard_sql(
        self, trigger_id: str, delivery_id: str, *, claimed_at: datetime
    ) -> tuple[str, dict[str, Any], str]:
        """SQL fragment (for ``JobsPgRepository.enqueue``'s ``require_sql``),
        its bind params, and the advisory-lock key (for ``enqueue``'s
        ``lock_key``) to hold around the guarded insert. True iff THIS
        caller's ``dispatching`` claim -- the row written with
        ``received_at == claimed_at`` -- is still on disk, unstolen.

        A takeover by a later attempt (:meth:`claim_accepted_within_limit`
        re-claiming a lease it found expired) overwrites ``received_at``
        with ITS OWN timestamp. Passed as ``require_sql`` to ``enqueue``,
        this is evaluated in the SAME statement as the job INSERT, so a
        stale holder that stalls past its own lease (a GC pause, a starved
        replica) and only now gets around to enqueueing cannot duplicate
        work a takeover already finished: ``enqueue``'s own idempotency
        guard only covers ``queued``/``running`` jobs, not one that has
        already reached ``done``, so without this the stale holder's INSERT
        would no longer conflict.

        The guard alone is a plain (unlocked) read: under READ COMMITTED, a
        takeover's UPDATE could still be uncommitted at the instant the
        guard's snapshot is taken, so the guard could read the pre-takeover
        row and let the insert through concurrently with the takeover. The
        returned lock key is the SAME ``pg_advisory_xact_lock`` namespace
        :meth:`claim_accepted_within_limit` and :meth:`claim_delivery` take
        for this trigger; the caller holding it for the guard-check-and-
        insert (via ``enqueue``'s ``lock_key``) makes the two mutually
        exclusive, so the guard can no longer observe a takeover mid-flight
        -- it is either fully committed (and the guard correctly sees it)
        or has not started (and cannot start until the guarded insert's
        transaction releases the lock)."""
        sql = (
            "EXISTS (SELECT 1 FROM agent_trigger_deliveries "
            "WHERE trigger_id = :atd_trigger_id AND delivery_id = :atd_delivery_id "
            "AND status = :atd_status AND received_at = :atd_claimed_at)"
        )
        return (
            sql,
            {
                "atd_trigger_id": trigger_id,
                "atd_delivery_id": delivery_id,
                "atd_status": _DISPATCHING_STATUS,
                "atd_claimed_at": claimed_at,
            },
            _trigger_lock_key(trigger_id),
        )

    def set_delivery_status(self, trigger_id: str, delivery_id: str, status: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_trigger_deliveries SET status = :st WHERE trigger_id = :t AND delivery_id = :d"),
                {"st": status, "t": trigger_id, "d": delivery_id},
            )

    def count_accepted_since(self, trigger_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM agent_trigger_deliveries "
                        "WHERE trigger_id = :t AND status = 'accepted' AND received_at >= :since"
                    ),
                    {"t": trigger_id, "since": since},
                ).scalar()
                or 0
            )

    def list_deliveries(self, trigger_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT trigger_id, delivery_id, received_at, status, run_id FROM agent_trigger_deliveries "
                    "WHERE trigger_id = :t ORDER BY received_at DESC, delivery_id LIMIT :lim"
                ),
                {"t": trigger_id, "lim": int(limit)},
            ).all()
        return [_delivery_row(r) for r in rows]

    def prune_deliveries(self, older_than: datetime) -> int:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("DELETE FROM agent_trigger_deliveries WHERE received_at < :cutoff"),
                {"cutoff": older_than},
            )
        return int(res.rowcount or 0)
