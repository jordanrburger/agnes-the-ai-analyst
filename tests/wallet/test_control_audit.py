from datetime import UTC, datetime

import pytest

from src.wallet import control_audit
from src.wallet.control_audit import ControlAudit, ControlAuditFailed, control_state

_ALLOWANCE_NONE = {
    "set_by": None,
    "frozen_by": None,
    "frozen_reason": None,
}


def test_control_audit_writes_before_after_reason_on_the_given_connection(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(control_audit, "insert_audit_row", lambda conn, **kw: calls.append((conn, kw)))
    at = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
    before = {"id": "a1", "daily_atomic": 2_000_000, "monthly_atomic": 10_000_000, "frozen": False, "frozen_at": None}
    after = {"id": "a1", "daily_atomic": 1, "monthly_atomic": 10_000_000, "frozen": True, "frozen_at": at, "task": "x"}
    conn = object()

    ControlAudit("admin1", "wallet.allowance.set", "allowance", "lost laptop", resource="user:u1").write(
        conn, before, after
    )

    assert calls == [
        (
            conn,
            {
                "user_id": "admin1",
                "action": "wallet.allowance.set",
                "resource": "user:u1",
                "params": {
                    "before": {
                        "daily_usd": "2",
                        "monthly_usd": "10",
                        "frozen": False,
                        "frozen_at": None,
                        **_ALLOWANCE_NONE,
                    },
                    "after": {
                        "daily_usd": "0.000001",
                        "monthly_usd": "10",
                        "frozen": True,
                        "frozen_at": "2026-10-04T12:00:00+00:00",
                        **_ALLOWANCE_NONE,
                    },
                    "reason": "lost laptop",
                },
            },
        )
    ]


def test_control_audit_keeps_missing_before_and_names_the_row(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(control_audit, "insert_audit_row", lambda conn, **kw: calls.append(kw))

    ControlAudit("admin1", "wallet.freeze", "wallet", None).write(object(), None, {"id": "w1", "status": "frozen"})

    assert calls[0]["resource"] == "wallet:w1"
    assert calls[0]["params"]["before"] is None
    assert calls[0]["params"]["after"]["status"] == "frozen"


def test_control_audit_failure_is_typed(monkeypatch):
    def broken(conn, **kw):
        raise RuntimeError("down")

    monkeypatch.setattr(control_audit, "insert_audit_row", broken)

    with pytest.raises(ControlAuditFailed) as failed:
        ControlAudit("admin1", "wallet.freeze", "wallet", None).write(object(), None, {"id": "w1"})
    assert failed.value.action == "wallet.freeze"


def test_control_state_projects_only_control_fields():
    mandate = {
        "id": "m1",
        "task": "secret task text",
        "status": "revoked",
        "revoked_by": "u1",
        "revoked_at": None,
        "revoke_reason": "done",
        "amount_atomic": 5,
    }

    assert control_state("mandate", mandate) == {
        "status": "revoked",
        "revoked_by": "u1",
        "revoked_at": None,
        "revoke_reason": "done",
    }
    assert control_state("mandate", None) is None
