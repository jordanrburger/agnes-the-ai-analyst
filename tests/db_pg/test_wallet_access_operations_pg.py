from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from tests.db_pg.test_wallet_access_pg import _expire_lease, _open, repo

__all__ = ["repo"]


def test_revoke_terminalizes_pending_operations(repo):
    cred, _ = _open(repo)
    assert repo.revoke(cred["access_id"], "fin", "policy")
    current = repo.credential(cred["id"])
    assert (current["status"], current["failure_reason"]) == ("failed", "operation_lost")
    assert current["operation_token"] != cred["operation_token"]
    assert not repo.fail_credential(cred["id"], cred["operation_token"], "validation_failed")
    assert repo.get_access(cred["access_id"])["status"] == "revoked"


def test_stale_operations_skip_revoked_accesses(repo):
    revoked, _ = _open(repo, "k-revoked")
    _expire_lease(repo, revoked["id"])
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE purchased_access SET status = 'revoked' WHERE id = :id"), {"id": revoked["access_id"]}
        )
    fresh, _ = _open(repo, "k-fresh", user="u2")
    _expire_lease(repo, fresh["id"])
    assert [c["id"] for c in repo.stale_operations(datetime.now(UTC), limit=1)] == [fresh["id"]]


def test_stale_operations_include_late_paid_delivery(repo):
    from src.repositories.wallet_access_pg import OperationLost

    cred, _ = _open(repo)
    assert repo.fail_credential(cred["id"], cred["operation_token"], "delivery_unrecoverable")
    assert repo.stale_operations(datetime.now(UTC)) == []
    with pytest.raises(OperationLost):
        repo.store_recovery(cred["id"], cred["operation_token"], 201, b"body")
    assert [c["id"] for c in repo.stale_operations(datetime.now(UTC))] == [cred["id"]]
    other, _ = _open(repo, "k-other", user="u2")
    assert repo.fail_credential(other["id"], other["operation_token"], "validation_failed")
    with pytest.raises(OperationLost):
        repo.store_recovery(other["id"], other["operation_token"], 200, b"body")
    assert [c["id"] for c in repo.stale_operations(datetime.now(UTC))] == [cred["id"]]
