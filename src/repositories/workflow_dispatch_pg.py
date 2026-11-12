from __future__ import annotations

from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.workflow_approvals_pg import consume_in
from src.repositories.workflow_engine_pg import (
    iteration_retiring_in,
    require_rework_switch,
    settle_pending_in,
)
from src.workflows.errors import (
    ActivationInactive,
    AlreadyCompleted,
    AlreadyInFlight,
    ApprovalNotValid,
    AttemptsExhausted,
    DryRunWrite,
    IterationRetired,
    OutcomeUnknown,
    PayloadConflict,
    RunCancelled,
    WorkflowError,
    WorkflowPaused,
    new_id,
)
from src.workflows.fence import Fence, assert_fence
from src.workflows.locks import (
    chain_gates,
    chain_problem,
    lock_root,
    root_of_invocation,
    run_chain_ids,
    share_chain_workflows,
)

_RESULT_STATES = {"accepted": "succeeded", "rejected": "failed", "unknown": "outcome_unknown"}
_RECONCILED_STATES = {"reconciled_accepted": "succeeded", "reconciled_not_sent": "failed"}
_UNKEYED_ATTEMPTS = 1


def rework_scoped_in(conn: Any, invocation_id: str, step_run_id: str) -> bool:
    from src.workflows.approval_policy import uses_escalation
    from src.workflows.rework import in_rework_branch
    from src.workflows.validator import iter_steps

    found = (
        conn.execute(
            sa.text(
                "SELECT s.branch, s.step_path, v.definition FROM workflow_step_runs s "
                "JOIN workflow_runs r ON r.id = s.run_id "
                "JOIN workflow_activations a ON a.id = r.activation_id "
                "JOIN workflow_versions v ON v.artifact_id = a.artifact_id AND v.version_number = a.version_number "
                "WHERE s.id = :id"
            ),
            {"id": step_run_id},
        )
        .mappings()
        .first()
    )
    if found is None:
        return False
    if in_rework_branch(found["branch"]):
        return True
    for name, body in iter_steps((found["definition"] or {}).get("do") or []):
        if name == found["step_path"] and isinstance(body, dict) and uses_escalation(body.get("approval")):
            return True
    return False


_RETRYABLE_ATTEMPTS = 3


def _lock_invocation_path(conn: Any, invocation_id: str) -> Any:
    lock_root(conn, root_of_invocation(conn, invocation_id))
    return (
        conn.execute(sa.text("SELECT * FROM workflow_invocations WHERE id = :id FOR UPDATE"), {"id": invocation_id})
        .mappings()
        .one()
    )


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


class WorkflowDispatchPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def plan_invocation(
        self,
        *,
        root_run_id: str,
        run_id: str,
        invocation_key: str,
        contract_name: str,
        effect: str,
        retry: str,
        payload_hash: str,
        destination_digest: str,
        credential_subject_user_id: str | None = None,
        consent_id: str | None = None,
        business_event_key: str | None = None,
        approvals_required: int = 0,
        evidence_digest: str | None = None,
        policy_digest: str | None = None,
        step_run_id: str | None = None,
        fence: Fence | None = None,
    ) -> tuple[dict[str, Any], bool]:
        max_attempts = _UNKEYED_ATTEMPTS if retry == "once" else _RETRYABLE_ATTEMPTS
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO workflow_invocations (id, root_run_id, run_id, invocation_key, step_run_id, "
                    "contract_name, effect, retry, payload_hash, destination_digest, credential_subject_user_id, "
                    "consent_id, business_event_key, max_attempts, approvals_required, evidence_digest, policy_digest) "
                    "VALUES (:id, :root, :run, "
                    ":key, :step, :contract, :effect, :retry, :payload, :destination, :subject, :consent, :event, "
                    ":max_attempts, :approvals, :evidence, :policy) ON CONFLICT (root_run_id, invocation_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": new_id("wfi"),
                    "root": root_run_id,
                    "run": run_id,
                    "key": invocation_key,
                    "step": step_run_id,
                    "contract": contract_name,
                    "effect": effect,
                    "retry": retry,
                    "payload": payload_hash,
                    "destination": destination_digest,
                    "subject": credential_subject_user_id,
                    "consent": consent_id,
                    "event": business_event_key,
                    "max_attempts": max_attempts,
                    "approvals": approvals_required,
                    "evidence": evidence_digest,
                    "policy": policy_digest,
                },
            ).first()
            row = (
                conn.execute(
                    sa.text("SELECT * FROM workflow_invocations WHERE root_run_id = :root AND invocation_key = :key"),
                    {"root": root_run_id, "key": invocation_key},
                )
                .mappings()
                .one()
            )
        if (
            row["payload_hash"] != payload_hash
            or row["destination_digest"] != destination_digest
            or row["evidence_digest"] != evidence_digest
            or row["policy_digest"] != policy_digest
        ):
            raise PayloadConflict("the same invocation was planned with a different payload or destination")
        return dict(row), inserted is not None

    def get_invocation(self, invocation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_invocations WHERE id = :id"), {"id": invocation_id})
                .mappings()
                .first()
            )

    def claim_attempt(
        self,
        invocation_id: str,
        *,
        worker: str,
        approval_ids: tuple[str, ...] = (),
        fence: Fence | None = None,
        in_claim: Callable[[Any, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        attempt_id = new_id("wfp")
        from src.workflows.authority import claim_precheck

        first = self.get_invocation(invocation_id)
        if first is None:
            raise WorkflowError("no such invocation")
        claim_precheck(first)
        with self._engine.begin() as conn:
            head = (
                conn.execute(
                    sa.text("SELECT run_id, root_run_id FROM workflow_invocations WHERE id = :id"),
                    {"id": invocation_id},
                )
                .mappings()
                .first()
            )
            if head is None:
                raise WorkflowError("no such invocation")
            lock_root(conn, head["root_run_id"])
            assert_fence(conn, fence)
            chain_ids = run_chain_ids(conn, head["run_id"])
            share_chain_workflows(conn, chain_ids)
            inv = (
                conn.execute(
                    sa.text("SELECT * FROM workflow_invocations WHERE id = :id FOR UPDATE"), {"id": invocation_id}
                )
                .mappings()
                .one()
            )
            gates = chain_gates(conn, chain_ids)
            gate = next(g for g in gates if g["id"] == inv["run_id"])
            problem = chain_problem(gates)
            if problem == "cancel":
                raise RunCancelled("the run is being cancelled")
            if gate["run_state"] != "running":
                raise ActivationInactive(f"the run is {gate['run_state']}, not running")
            if problem == "paused":
                raise WorkflowPaused("the workflow or one of its parents is paused")
            if problem == "authority":
                raise ActivationInactive("the run's authority epoch is no longer current")
            if inv["effect"] == "write" and gate["mode"] == "test":
                raise DryRunWrite("a test run sends nothing")
            if inv["step_run_id"] is not None and iteration_retiring_in(conn, inv["step_run_id"]):
                raise IterationRetired("the round of this invocation is being retired")
            if inv["step_run_id"] is not None and rework_scoped_in(conn, inv["id"], inv["step_run_id"]):
                require_rework_switch()
            if inv["state"] in ("claimed", "sent"):
                raise AlreadyInFlight("an attempt of this invocation is already in flight")
            if inv["state"] == "succeeded":
                raise AlreadyCompleted("this invocation already succeeded")
            if inv["state"] == "outcome_unknown":
                raise OutcomeUnknown("the outcome of this invocation is unknown; reconcile it first")
            if inv["state"] == "cancelled":
                raise RunCancelled("this invocation was cancelled")
            used = int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM workflow_attempts WHERE invocation_id = :id"), {"id": invocation_id}
                ).scalar()
                or 0
            )
            if used >= inv["max_attempts"]:
                raise AttemptsExhausted("no attempts are left for this invocation")
            from src.workflows.authority import claim_check

            claim_check(conn, inv)
            approval_link = None
            if inv["approvals_required"]:
                already = (
                    conn.execute(
                        sa.text(
                            "SELECT id FROM workflow_approvals WHERE invocation_id = :id AND state = 'consumed' "
                            "ORDER BY stage"
                        ),
                        {"id": invocation_id},
                    )
                    .scalars()
                    .all()
                )
                if used > 0 and len(already) == inv["approvals_required"]:
                    approval_link = already[0]
                else:
                    consumed = 0
                    for approval_id in sorted(set(approval_ids)):
                        if consume_in(
                            conn,
                            approval_id=approval_id,
                            invocation_id=invocation_id,
                            payload_hash=inv["payload_hash"],
                            evidence_digest=inv["evidence_digest"],
                            policy_digest=inv["policy_digest"],
                            authority_epoch=gate["run_epoch"],
                            attempt_id=attempt_id,
                        ):
                            consumed += 1
                    if consumed != inv["approvals_required"]:
                        raise ApprovalNotValid("a valid, unused approval is required for every stage")
                    approval_link = approval_ids[0]
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_attempts (id, invocation_id, attempt_no, authority_epoch, approval_id, "
                    "worker) VALUES (:id, :inv, :no, :epoch, :approval, :worker)"
                ),
                {
                    "id": attempt_id,
                    "inv": invocation_id,
                    "no": used + 1,
                    "epoch": gate["run_epoch"],
                    "approval": approval_link,
                    "worker": worker,
                },
            )
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = 'claimed', updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": invocation_id},
            )
            if in_claim is not None:
                in_claim(conn, dict(inv))
        attempt = self.get_attempt(attempt_id)
        assert attempt is not None
        return attempt

    def get_attempt(self, attempt_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_attempts WHERE id = :id"), {"id": attempt_id})
                .mappings()
                .first()
            )

    def mark_sent(self, attempt_id: str, *, fence: Fence | None = None) -> bool:
        with self._engine.begin() as conn:
            invocation_id = conn.execute(
                sa.text("SELECT invocation_id FROM workflow_attempts WHERE id = :id"), {"id": attempt_id}
            ).scalar()
            if invocation_id is None:
                return False
            _lock_invocation_path(conn, invocation_id)
            assert_fence(conn, fence)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_attempts SET state = 'sent', sent_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND state = 'claimed' RETURNING invocation_id"
                ),
                {"id": attempt_id},
            ).first()
            if row is None:
                return False
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = 'sent', updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": row[0]},
            )
        return True

    def record_result(
        self,
        attempt_id: str,
        outcome: str,
        *,
        provider_ref: str | None = None,
        response_digest: str | None = None,
        error: str | None = None,
        fence: Fence | None = None,
        in_txn: Callable[[Any, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        if outcome not in _RESULT_STATES:
            raise WorkflowError(f"unknown outcome {outcome!r}")
        with self._engine.begin() as conn:
            owner_invocation = conn.execute(
                sa.text("SELECT invocation_id FROM workflow_attempts WHERE id = :id"), {"id": attempt_id}
            ).scalar()
            if owner_invocation is None:
                raise WorkflowError("no such attempt")
            _lock_invocation_path(conn, owner_invocation)
            assert_fence(conn, fence)
            attempt = (
                conn.execute(sa.text("SELECT * FROM workflow_attempts WHERE id = :id FOR UPDATE"), {"id": attempt_id})
                .mappings()
                .first()
            )
            if attempt is None:
                raise WorkflowError("no such attempt")
            if attempt["state"] not in ("claimed", "sent"):
                existing = (
                    conn.execute(sa.text("SELECT * FROM workflow_receipts WHERE attempt_id = :id"), {"id": attempt_id})
                    .mappings()
                    .first()
                )
                if existing is None:
                    raise WorkflowError("the attempt is closed without a receipt")
                return dict(existing)
            conn.execute(
                sa.text(
                    "UPDATE workflow_attempts SET state = :state, error = :error, finished_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {"id": attempt_id, "state": outcome, "error": error},
            )
            receipt_id = new_id("wfq")
            receipt = (
                conn.execute(
                    sa.text(
                        "INSERT INTO workflow_receipts (id, invocation_id, attempt_id, state, provider_ref, "
                        "response_digest) VALUES (:id, :inv, :attempt, :state, :ref, :digest) RETURNING *"
                    ),
                    {
                        "id": receipt_id,
                        "inv": attempt["invocation_id"],
                        "attempt": attempt_id,
                        "state": outcome,
                        "ref": provider_ref,
                        "digest": response_digest,
                    },
                )
                .mappings()
                .one()
            )
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_receipt_events (receipt_id, seq, from_state, to_state) "
                    "VALUES (:id, 1, NULL, :state)"
                ),
                {"id": receipt_id, "state": outcome},
            )
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = :state, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": attempt["invocation_id"], "state": _RESULT_STATES[outcome]},
            )
            if in_txn is not None:
                in_txn(conn, dict(receipt))
        return dict(receipt)

    def unknown_receipt_id(self, invocation_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT id FROM workflow_receipts WHERE invocation_id = :id AND state = 'unknown' "
                    "ORDER BY recorded_at DESC, id DESC LIMIT 1"
                ),
                {"id": invocation_id},
            ).scalar()

    def latest_receipt(self, invocation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_receipts WHERE invocation_id = :id "
                        "ORDER BY recorded_at DESC, id DESC LIMIT 1"
                    ),
                    {"id": invocation_id},
                )
                .mappings()
                .first()
            )

    def reconcile(
        self,
        receipt_id: str,
        to_state: str,
        *,
        actor_user_id: str | None,
        note: str | None,
        in_txn: Callable[[Any, dict[str, Any]], None] | None = None,
        terminal: bool = False,
    ) -> dict[str, Any] | None:
        if to_state not in _RECONCILED_STATES:
            raise WorkflowError(f"cannot reconcile to {to_state!r}")
        with self._engine.begin() as conn:
            owner_invocation = conn.execute(
                sa.text("SELECT invocation_id FROM workflow_receipts WHERE id = :id"), {"id": receipt_id}
            ).scalar()
            if owner_invocation is None:
                return None
            _lock_invocation_path(conn, owner_invocation)
            receipt = (
                conn.execute(sa.text("SELECT * FROM workflow_receipts WHERE id = :id FOR UPDATE"), {"id": receipt_id})
                .mappings()
                .first()
            )
            if receipt is None or receipt["state"] != "unknown":
                return None
            seq = int(
                conn.execute(
                    sa.text("SELECT COALESCE(MAX(seq), 0) FROM workflow_receipt_events WHERE receipt_id = :id"),
                    {"id": receipt_id},
                ).scalar()
                or 0
            )
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_receipt_events (receipt_id, seq, from_state, to_state, actor_user_id, note) "
                    "VALUES (:id, :seq, 'unknown', :to, :actor, :note)"
                ),
                {"id": receipt_id, "seq": seq + 1, "to": to_state, "actor": actor_user_id, "note": note},
            )
            updated = (
                conn.execute(
                    sa.text("UPDATE workflow_receipts SET state = :to WHERE id = :id RETURNING *"),
                    {"id": receipt_id, "to": to_state},
                )
                .mappings()
                .one()
            )
            settle_pending_in(conn, receipt["invocation_id"], to_state == "reconciled_accepted")
            conn.execute(
                sa.text(
                    "UPDATE workflow_invocations SET state = :state, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": receipt["invocation_id"], "state": _RECONCILED_STATES[to_state]},
            )
            if terminal:
                conn.execute(
                    sa.text(
                        "UPDATE workflow_invocations SET max_attempts = GREATEST(1, "
                        "(SELECT count(*) FROM workflow_attempts WHERE invocation_id = :id)) WHERE id = :id"
                    ),
                    {"id": receipt["invocation_id"]},
                )
            if in_txn is not None:
                in_txn(conn, dict(updated))
        return dict(updated)

    def receipt_history(self, receipt_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM workflow_receipt_events WHERE receipt_id = :id ORDER BY seq"),
                {"id": receipt_id},
            ).mappings()
            return [dict(r) for r in rows]

    def list_attempts(self, invocation_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM workflow_attempts WHERE invocation_id = :id ORDER BY attempt_no"),
                {"id": invocation_id},
            ).mappings()
            return [dict(r) for r in rows]
