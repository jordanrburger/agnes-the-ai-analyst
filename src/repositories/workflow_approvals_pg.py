from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.workflow_event_webhooks_pg import EVENT_WAITING, enqueue_run_event_in
from src.workflows.errors import ApprovalClosed, NotEligible, PayloadConflict, new_id
from src.workflows.fence import Fence, assert_fence
from src.workflows.locks import lock_root, root_of_invocation


_STILL_UNAVAILABLE = (
    "WHERE id = :id AND state = 'pending' AND policy = 'agent' AND decision_code = 'approver_unavailable' "
    "AND expires_at > :now AND expires_at > clock_timestamp() RETURNING *"
)
_RETRY_UNAVAILABLE = (
    "UPDATE workflow_approvals SET approver_agent_run_id = NULL, decision_code = NULL, decision_reason = NULL "
    + _STILL_UNAVAILABLE
)
_HAND_TO_PERSON = (
    "UPDATE workflow_approvals SET state = 'escalated', decided_via = 'person', decided_by_user_id = :user, "
    "decided_at = :now, decision_code = 'handed_to_person' " + _STILL_UNAVAILABLE
)


def _row(mapping: Any) -> dict[str, Any] | None:
    return dict(mapping) if mapping is not None else None


def consume_in(
    conn: Connection,
    *,
    approval_id: str,
    invocation_id: str,
    payload_hash: str,
    evidence_digest: str | None,
    policy_digest: str | None,
    authority_epoch: int,
    attempt_id: str | None,
) -> bool:
    conn.execute(
        sa.text("SELECT id FROM workflow_approvals WHERE id = :id AND invocation_id = :invocation FOR UPDATE"),
        {"id": approval_id, "invocation": invocation_id},
    ).all()
    row = conn.execute(
        sa.text(
            "UPDATE workflow_approvals SET state = 'consumed', consumed_at = CURRENT_TIMESTAMP, "
            "consumed_by_attempt_id = :attempt WHERE id = :id AND state = 'approved' "
            "AND invocation_id = :invocation AND payload_hash = :payload AND authority_epoch = :epoch "
            "AND evidence_digest IS NOT DISTINCT FROM :evidence AND policy_digest IS NOT DISTINCT FROM :policy "
            "AND expires_at > clock_timestamp() RETURNING id"
        ),
        {
            "id": approval_id,
            "attempt": attempt_id,
            "invocation": invocation_id,
            "payload": payload_hash,
            "evidence": evidence_digest,
            "policy": policy_digest,
            "epoch": authority_epoch,
        },
    ).first()
    return row is not None


class WorkflowApprovalsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def request(
        self,
        *,
        root_run_id: str,
        invocation_id: str,
        policy: str,
        stage: int,
        payload_hash: str,
        evidence_digest: str,
        policy_digest: str,
        authority_epoch: int,
        assignee_user_id: str | None,
        owner_routed: bool,
        approver_agent_id: str | None,
        expires_at: datetime,
        escalated_from: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            locked_root = root_of_invocation(conn, invocation_id)
            lock_root(conn, locked_root)
            if escalated_from is not None:
                settled = (
                    conn.execute(
                        sa.text(
                            "SELECT * FROM workflow_approvals WHERE escalated_from = :f "
                            "ORDER BY created_at DESC LIMIT 1"
                        ),
                        {"f": escalated_from},
                    )
                    .mappings()
                    .first()
                )
                if settled is not None:
                    return dict(settled), False
            invocation = (
                conn.execute(
                    sa.text(
                        "SELECT payload_hash, evidence_digest, policy_digest FROM workflow_invocations "
                        "WHERE id = :id FOR SHARE"
                    ),
                    {"id": invocation_id},
                )
                .mappings()
                .first()
            )
            if invocation is None or (
                invocation["payload_hash"],
                invocation["evidence_digest"],
                invocation["policy_digest"],
            ) != (payload_hash, evidence_digest, policy_digest):
                raise PayloadConflict("the approval does not match the invocation's payload, evidence and policy")
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO workflow_approvals (id, root_run_id, invocation_id, policy, stage, payload_hash, "
                    "evidence_digest, policy_digest, authority_epoch, assignee_user_id, owner_routed, "
                    "approver_agent_id, expires_at, escalated_from) VALUES (:id, :root, :inv, :policy, :stage, "
                    ":payload, :evidence, :policy_digest, :epoch, :assignee, :routed, :agent, :expires, :escalated) "
                    "ON CONFLICT (invocation_id, stage) "
                    "WHERE state IN ('pending', 'approved', 'consumed') DO NOTHING RETURNING id"
                ),
                {
                    "id": new_id("wfd"),
                    "root": root_run_id,
                    "inv": invocation_id,
                    "policy": policy,
                    "stage": stage,
                    "payload": payload_hash,
                    "evidence": evidence_digest,
                    "policy_digest": policy_digest,
                    "epoch": authority_epoch,
                    "assignee": assignee_user_id,
                    "routed": owner_routed,
                    "agent": approver_agent_id,
                    "expires": expires_at,
                    "escalated": escalated_from,
                },
            ).first()
            if inserted is not None:
                enqueue_run_event_in(conn, locked_root, EVENT_WAITING)
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM workflow_approvals WHERE invocation_id = :inv AND stage = :stage "
                        "AND state IN ('pending', 'approved', 'consumed')"
                    ),
                    {"inv": invocation_id, "stage": stage},
                )
                .mappings()
                .one()
            )
        identity = (
            row["payload_hash"],
            row["evidence_digest"],
            row["policy_digest"],
            row["policy"],
            row["assignee_user_id"],
            row["owner_routed"],
            row["approver_agent_id"],
            row["authority_epoch"],
        )
        if identity != (
            payload_hash,
            evidence_digest,
            policy_digest,
            policy,
            assignee_user_id,
            owner_routed,
            approver_agent_id,
            authority_epoch,
        ):
            raise PayloadConflict("an approval with other content, approvers or authority is already open")
        if inserted is None and row["state"] == "consumed":
            raise ApprovalClosed("this approval was already used")
        return dict(row), inserted is not None

    def sync_notices(
        self, approval_id: str, recipients: list[str], notice: dict[str, Any], now: datetime, departed_resolution: str
    ) -> list[str] | None:
        from src.push.inbox_signal import CLOSED, PENDING, request_drain_on_commit
        from src.repositories import notifications_inbox_repo
        from src.repositories.notifications_inbox_pg import push_on_reopen

        inbox = notifications_inbox_repo()
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                return None
            lock_root(conn, root)
            live = conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_approvals WHERE id = :id AND state = 'pending' AND expires_at > :now "
                    "FOR UPDATE"
                ),
                {"id": approval_id, "now": now},
            ).first()
            if live is None:
                return None
            added = [user for user in recipients if inbox.add_on(conn, user_id=user, **notice)]
            target = {"kind": notice["kind"], "tt": notice["target_type"], "tid": approval_id, "keep": recipients}
            reopened = conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = NULL, resolution = NULL, resolved_by = NULL, "
                    f"read_at = NULL, created_at = now(), {push_on_reopen()} "
                    "WHERE user_id = ANY(CAST(:keep AS text[])) AND event_key = :ek AND resolved_at IS NOT NULL "
                    "AND resolution = CAST(:res AS text) RETURNING user_id"
                ),
                {"keep": recipients, "ek": notice["event_key"], "res": departed_resolution},
            ).scalars()
            added += [str(user) for user in reopened]
            request_drain_on_commit(conn, PENDING)
            request_drain_on_commit(conn, CLOSED)
            conn.execute(
                sa.text(
                    "UPDATE notifications SET resolved_at = now(), resolution = CAST(:res AS text) "
                    "WHERE kind = :kind AND target_type = :tt AND target_id = :tid AND resolved_at IS NULL "
                    "AND NOT (user_id = ANY(CAST(:keep AS text[])))"
                ),
                {**target, "res": departed_resolution},
            )
        return added

    def closed_with_open_notice(self, now: datetime, limit: int = 200) -> dict[str, list[str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id, CASE WHEN a.state = 'pending' THEN 'expired' ELSE a.state END AS state "
                    "FROM workflow_approvals a WHERE (a.state <> 'pending' OR a.expires_at <= :now) AND EXISTS ("
                    "SELECT 1 FROM notifications n WHERE n.kind = 'workflow_approval' "
                    "AND n.target_type = 'workflow_approval' AND n.target_id = a.id AND n.resolved_at IS NULL) "
                    "ORDER BY a.id LIMIT :limit"
                ),
                {"now": now, "limit": limit},
            ).all()
        grouped: dict[str, list[str]] = {}
        for approval_id, state in rows:
            grouped.setdefault(state, []).append(approval_id)
        return grouped

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _row(
                conn.execute(sa.text("SELECT * FROM workflow_approvals WHERE id = :id"), {"id": approval_id})
                .mappings()
                .first()
            )

    def decide(
        self,
        approval_id: str,
        *,
        approve: bool,
        decided_by_user_id: str | None,
        via: str,
        now: datetime,
        agent_run_id: str | None = None,
        in_txn: Callable[[Connection, dict[str, Any]], None] | None = None,
        reason: str | None = None,
        code: str | None = None,
        idempotency_key: str | None = None,
        idempotency_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                raise ApprovalClosed("no such approval")
            lock_root(conn, root)
            row = (
                conn.execute(
                    sa.text(
                        "SELECT a.*, w.owner_user_id AS workflow_owner, ir.artifact_id AS invocation_artifact_id "
                        "FROM workflow_approvals a "
                        "JOIN workflow_invocations i ON i.id = a.invocation_id "
                        "JOIN workflow_runs ir ON ir.id = i.run_id "
                        "JOIN workflows w ON w.artifact_id = ir.artifact_id WHERE a.id = :id FOR UPDATE OF a"
                    ),
                    {"id": approval_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise ApprovalClosed("no such approval")
            expired_now = conn.execute(
                sa.text("SELECT expires_at <= clock_timestamp() FROM workflow_approvals WHERE id = :id"),
                {"id": approval_id},
            ).scalar()
            if row["state"] != "pending" or row["expires_at"] <= now or expired_now:
                raise ApprovalClosed("the approval is no longer open")
            if via != row["policy"]:
                raise NotEligible(f"a {row['policy']} approval is decided by {row['policy']}, not {via}")
            if via == "agent" and (
                agent_run_id is None
                or row["approver_agent_run_id"] != agent_run_id
                or not self._agent_run_belongs(conn, agent_run_id, row["approver_agent_id"])
            ):
                raise NotEligible("the decision does not come from the run started for this approval")
            if via == "person" and (
                decided_by_user_id is None or not self._eligible(conn, row, decided_by_user_id, now)
            ):
                raise NotEligible("this person may not decide the approval")
            if via == "person" and approve:
                submitted = (
                    conn.execute(
                        sa.text(
                            "SELECT initiator_user_id, owner_user_id FROM workflow_runs "
                            "WHERE id = :root AND trigger_kind = 'form'"
                        ),
                        {"root": root},
                    )
                    .mappings()
                    .first()
                )
                if (
                    submitted is not None
                    and submitted["initiator_user_id"] == decided_by_user_id
                    and decided_by_user_id != submitted["owner_user_id"]
                ):
                    raise NotEligible("the person who submitted this form cannot approve its actions")
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_approvals SET state = :state, decided_by_user_id = :by, decided_via = :via, "
                        "approver_agent_run_id = :agent_run, decided_at = :now, decision_reason = :reason, "
                        "decision_code = :code, idempotency_key = :ikey, idempotency_fingerprint = :ifp "
                        "WHERE id = :id RETURNING *"
                    ),
                    {
                        "id": approval_id,
                        "state": "approved" if approve else "denied",
                        "by": decided_by_user_id,
                        "via": via,
                        "agent_run": agent_run_id,
                        "now": now,
                        "reason": reason,
                        "code": code,
                        "ikey": idempotency_key,
                        "ifp": idempotency_fingerprint if idempotency_key else None,
                    },
                )
                .mappings()
                .one()
            )
            if in_txn is not None:
                in_txn(conn, dict(updated))
        return dict(updated)

    def escalate(self, approval_id: str, *, agent_run_id: str, reason: str | None, now: datetime) -> dict[str, Any]:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                raise ApprovalClosed("no such approval")
            lock_root(conn, root)
            row = (
                conn.execute(sa.text("SELECT * FROM workflow_approvals WHERE id = :id FOR UPDATE"), {"id": approval_id})
                .mappings()
                .first()
            )
            if row is None or row["state"] != "pending" or row["expires_at"] <= now:
                raise ApprovalClosed("the approval is no longer open")
            if row["policy"] != "agent" or not self._agent_run_belongs(conn, agent_run_id, row["approver_agent_id"]):
                raise NotEligible("the answer does not come from the run started for this approval")
            if row["approver_agent_run_id"] != agent_run_id:
                raise NotEligible("the answer does not come from the run started for this approval")
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE workflow_approvals SET state = 'escalated', decided_via = 'agent', "
                        "decided_at = :now, decision_reason = :reason, decision_code = 'escalated' "
                        "WHERE id = :id RETURNING *"
                    ),
                    {"id": approval_id, "now": now, "reason": reason},
                )
                .mappings()
                .one()
            )
        return dict(updated)

    def mark_unavailable(self, approval_id: str, *, agent_run_id: str, reason: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                raise ApprovalClosed("no such approval")
            lock_root(conn, root)
            conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET decision_code = 'approver_unavailable', decision_reason = :reason "
                    "WHERE id = :id AND state = 'pending' AND policy = 'agent' AND approver_agent_run_id = :run"
                ),
                {"id": approval_id, "run": agent_run_id, "reason": reason},
            )
            row = (
                conn.execute(sa.text("SELECT * FROM workflow_approvals WHERE id = :id"), {"id": approval_id})
                .mappings()
                .one()
            )
        return dict(row)

    def _answer_unavailable(
        self,
        approval_id: str,
        *,
        statement: str,
        params: dict[str, Any],
        now: datetime,
        in_txn: Callable[[Connection, dict[str, Any]], None] | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                raise ApprovalClosed("no such approval")
            lock_root(conn, root)
            row = conn.execute(sa.text(statement), {**params, "id": approval_id, "now": now}).mappings().first()
            if row is None:
                raise ApprovalClosed("the approval no longer waits for this answer")
            if in_txn is not None:
                in_txn(conn, dict(row))
        return dict(row)

    def retry_unavailable(
        self,
        approval_id: str,
        *,
        now: datetime,
        in_txn: Callable[[Connection, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        return self._answer_unavailable(
            approval_id,
            statement=_RETRY_UNAVAILABLE,
            params={},
            now=now,
            in_txn=in_txn,
        )

    def hand_to_person(
        self,
        approval_id: str,
        *,
        user_id: str,
        now: datetime,
        in_txn: Callable[[Connection, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        return self._answer_unavailable(
            approval_id,
            statement=_HAND_TO_PERSON,
            params={"user": user_id},
            now=now,
            in_txn=in_txn,
        )

    def cancel_agent_rows(self, invocation_id: str) -> int:
        with self._engine.begin() as conn:
            lock_root(conn, root_of_invocation(conn, invocation_id))
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET state = 'cancelled' WHERE invocation_id = :id "
                    "AND policy = 'agent' AND state IN ('pending', 'approved')"
                ),
                {"id": invocation_id},
            )
        return int(result.rowcount or 0)

    def bind_agent_run(self, approval_id: str, agent_run_id: str) -> bool:
        with self._engine.begin() as conn:
            root = conn.execute(
                sa.text("SELECT root_run_id FROM workflow_approvals WHERE id = :id"), {"id": approval_id}
            ).scalar()
            if root is None:
                return False
            lock_root(conn, root)
            row = conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET approver_agent_run_id = :run WHERE id = :id AND state = 'pending' "
                    "AND policy = 'agent' AND approver_agent_run_id IS NULL AND EXISTS (SELECT 1 FROM agent_runs r "
                    "WHERE r.id = :run AND r.agent_id = workflow_approvals.approver_agent_id) RETURNING id"
                ),
                {"id": approval_id, "run": agent_run_id},
            ).first()
        return row is not None

    def for_invocation(self, invocation_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM workflow_approvals WHERE invocation_id = :id ORDER BY stage, created_at DESC"),
                {"id": invocation_id},
            ).mappings()
            return [dict(r) for r in rows]

    def for_root(self, root_run_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM workflow_approvals WHERE root_run_id = :root ORDER BY invocation_id, stage, created_at"
                ),
                {"root": root_run_id},
            ).mappings()
            return [dict(r) for r in rows]

    def decisions_for_root(self, root_run_id: str) -> list[dict[str, Any]]:
        return self.decisions_for_roots([root_run_id]).get(root_run_id, [])

    def decisions_for_roots(self, root_run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not root_run_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.root_run_id, i.step_run_id, a.state, a.decided_via, a.decided_at, a.decision_reason, "
                    "a.decision_code, "
                    "COALESCE(NULLIF(u.name, ''), u.email) AS decided_by_name, ag.slug AS agent_slug, "
                    "r.artifact_id AS run_artifact_id "
                    "FROM workflow_approvals a "
                    "JOIN workflow_invocations i ON i.id = a.invocation_id "
                    "JOIN workflow_runs r ON r.id = i.run_id "
                    "LEFT JOIN users u ON u.id = a.decided_by_user_id "
                    "LEFT JOIN agent_runs ar ON ar.id = a.approver_agent_run_id "
                    "LEFT JOIN agents ag ON ag.id = ar.agent_id "
                    "WHERE a.root_run_id = ANY(:roots) AND i.step_run_id IS NOT NULL "
                    "AND a.state IN ('approved', 'denied', 'expired', 'consumed') "
                    "ORDER BY COALESCE(a.decided_at, a.expires_at), a.stage, a.created_at"
                ),
                {"roots": list(root_run_ids)},
            ).mappings()
            found: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                found.setdefault(row["root_run_id"], []).append(dict(row))
            return found

    def context_for(self, approval_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not approval_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id, i.contract_name, i.invocation_key, i.run_id, r.artifact_id, r.activation_id, "
                    "s.step_path, s.branch, s.decision FROM workflow_approvals a "
                    "JOIN workflow_invocations i ON i.id = a.invocation_id "
                    "JOIN workflow_runs r ON r.id = i.run_id "
                    "LEFT JOIN workflow_step_runs s ON s.id = i.step_run_id "
                    "WHERE a.id = ANY(CAST(:ids AS VARCHAR[]))"
                ),
                {"ids": list(approval_ids)},
            ).mappings()
            return {r["id"]: dict(r) for r in rows}

    @staticmethod
    def _agent_run_belongs(conn: Connection, agent_run_id: str | None, approver_agent_id: str | None) -> bool:
        if agent_run_id is None or approver_agent_id is None:
            return False
        return bool(
            conn.execute(
                sa.text("SELECT 1 FROM agent_runs WHERE id = :run AND agent_id = :agent"),
                {"run": agent_run_id, "agent": approver_agent_id},
            ).first()
        )

    @staticmethod
    def _eligible(conn: Connection, approval: Any, user_id: str, now: datetime) -> bool:
        if approval["assignee_user_id"] is not None:
            return approval["assignee_user_id"] == user_id
        if not approval["owner_routed"]:
            return False
        if approval["workflow_owner"] == user_id:
            return True
        return bool(
            conn.execute(
                sa.text(
                    "SELECT 1 FROM workflow_deputies d WHERE d.artifact_id = :artifact "
                    "AND d.deputy_user_id = :user AND d.ends_at > clock_timestamp()"
                ),
                {"artifact": approval["invocation_artifact_id"], "user": user_id},
            ).first()
        )

    def expire_due(self, now: datetime) -> int:
        with self._engine.connect() as conn:
            roots = (
                conn.execute(
                    sa.text(
                        "SELECT DISTINCT root_run_id FROM workflow_approvals WHERE state IN ('pending', 'approved') "
                        "AND expires_at <= :now ORDER BY root_run_id"
                    ),
                    {"now": now},
                )
                .scalars()
                .all()
            )
        total = 0
        for root in roots:
            with self._engine.begin() as conn:
                lock_root(conn, root)
                result = conn.execute(
                    sa.text(
                        "UPDATE workflow_approvals SET state = 'expired' WHERE root_run_id = :root "
                        "AND state IN ('pending', 'approved') AND expires_at <= :now"
                    ),
                    {"root": root, "now": now},
                )
                total += int(result.rowcount or 0)
        return total

    def cancel_open_for_root(self, root_run_id: str, *, fence: Fence | None = None) -> int:
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            conn.execute(
                sa.text(
                    "SELECT id FROM workflow_approvals WHERE root_run_id = :root "
                    "AND state IN ('pending', 'approved') ORDER BY id FOR UPDATE"
                ),
                {"root": root_run_id},
            ).all()
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_approvals SET state = 'cancelled' WHERE root_run_id = :root "
                    "AND state IN ('pending', 'approved')"
                ),
                {"root": root_run_id},
            )
        return int(result.rowcount or 0)

    def pending_for_user(
        self, user_id: str, now: datetime, limit: int = 100, artifact_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.* FROM workflow_approvals a JOIN workflow_invocations i ON i.id = a.invocation_id "
                    "JOIN workflow_runs r ON r.id = i.run_id "
                    "JOIN workflows w ON w.artifact_id = r.artifact_id WHERE a.state = 'pending' "
                    "AND a.expires_at > :now AND ((a.policy = 'person' AND a.assignee_user_id = :user) OR "
                    "((a.policy = 'person' AND a.owner_routed OR a.policy = 'agent' "
                    "AND a.decision_code = 'approver_unavailable') AND (w.owner_user_id = :user OR EXISTS "
                    "(SELECT 1 FROM workflow_deputies d WHERE d.artifact_id = w.artifact_id "
                    "AND d.deputy_user_id = :user AND d.ends_at > :now)))) "
                    "AND (CAST(:artifact AS VARCHAR) IS NULL OR r.artifact_id = :artifact) "
                    "ORDER BY a.created_at LIMIT :limit"
                ),
                {"user": user_id, "now": now, "limit": limit, "artifact": artifact_id},
            ).mappings()
            return [dict(r) for r in rows]
