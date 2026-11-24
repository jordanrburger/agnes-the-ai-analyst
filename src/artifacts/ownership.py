from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.engine import Connection

OWNER_CHANGED_REASON = "owner_changed"


class TransferNotApplied(Exception):
    def __init__(self, result: Any = None) -> None:
        super().__init__("ownership transfer not applied")
        self.result = result


@dataclass
class OwnershipTransferResult:
    applied: bool
    previous_owner_id: str | None = None
    handover: dict[str, int] = field(default_factory=dict)
    hook_result: Any = None


def transfer_ownership(
    repo: Any,
    artifact_id: str,
    new_owner: str,
    *,
    precheck: Callable[[], None],
    check: Callable[[dict], None],
    expected_workflow_owner: str | None = None,
    previous_owner_role: str | None = None,
    in_transaction: Callable[[Connection, dict], Any] | None = None,
) -> OwnershipTransferResult:
    from src.artifacts.audience import audience_covers, audience_exceeded, audience_gap
    from src.repositories import artifact_agent_content_grants_repo, artifact_ownership_transfers_repo, users_repo

    if previous_owner_role not in (None, "manage"):
        raise ValueError("previous_owner_role must be None or 'manage'")

    with repo.reach_lock(artifact_id):
        precheck()
        with repo.engine.begin() as conn:
            locked = conn.execute(
                sa.text("SELECT id FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id}
            ).first()
            pub = repo.get(artifact_id) if locked else None
            if pub is None:
                raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such artifact"})
            check(pub)
            hook_result: Any = None
            if in_transaction is not None:
                try:
                    hook_result = in_transaction(conn, pub)
                except TransferNotApplied as stopped:
                    return OwnershipTransferResult(applied=False, hook_result=stopped.result)
            if pub.get("status") == "trashed":
                raise HTTPException(
                    status_code=409,
                    detail={"error": "artifact_trashed", "message": "the artifact is in the bin; restore it first"},
                )
            if users_repo().get_by_id(new_owner) is None:
                raise HTTPException(status_code=400, detail={"error": "invalid_content", "message": "no such user"})
            previous_owner = str(pub.get("owner_user_id") or "")
            prospective = [uid for uid in repo.share_user_ids(artifact_id) if uid != new_owner]
            if (
                previous_owner_role
                and previous_owner
                and previous_owner != new_owner
                and previous_owner not in prospective
            ):
                prospective.append(previous_owner)
            if not audience_covers({**pub, "owner_user_id": new_owner}, grant_user_ids=prospective):
                gap = audience_gap(pub, grant_user_ids=prospective, owner_user_id=new_owner)
                exc = audience_exceeded(
                    "the artifact's backing account does not cover everyone it would reach under the new owner",
                    gap,
                    first_option="pick a new owner the account covers, or remove the grants named here",
                )
                raise HTTPException(status_code=exc.status, detail=exc.as_dict())
            repo.update_settings_in(conn, artifact_id, owner_user_id=new_owner, expiry_reminder_agent_id=None)
            repo.remove_user_grant(conn, artifact_id, new_owner)
            _drop_user_access_end(conn, artifact_id, new_owner)
            if previous_owner_role and previous_owner and previous_owner != new_owner:
                repo.upsert_user_grant_in(
                    conn, artifact_id, previous_owner, previous_owner_role, actor_id=previous_owner
                )
                _drop_user_access_end(conn, artifact_id, previous_owner)
            repo.bump_share_generation(conn, artifact_id)
            superseded = artifact_ownership_transfers_repo().supersede_pending_in(
                conn, artifact_id, None, OWNER_CHANGED_REASON
            )
            if previous_owner and previous_owner != new_owner:
                artifact_agent_content_grants_repo().delete_granted_by_in(conn, artifact_id, previous_owner)
            from src.workflows.lifecycle import handover_in

            handover = handover_in(conn, artifact_id, new_owner, expected_workflow_owner)
    if superseded:
        from src.artifacts.ownership_offers import settle_closed

        settle_closed(superseded, OWNER_CHANGED_REASON, artifact_id=artifact_id)
    return OwnershipTransferResult(
        applied=True, previous_owner_id=previous_owner or None, handover=handover, hook_result=hook_result
    )


def _drop_user_access_end(conn: Connection, artifact_id: str, user_id: str) -> None:
    from src.artifacts.access_ends import USER
    from src.repositories import artifact_access_ends_repo

    ends = artifact_access_ends_repo()
    ends.record_ended_in(conn, artifact_id, USER, user_id)
    ends.delete_in(conn, artifact_id, USER, user_id)
