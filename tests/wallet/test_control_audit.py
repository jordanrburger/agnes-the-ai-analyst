from datetime import UTC, datetime

from src.wallet import control_audit
from src.wallet.control_audit import control_state, log_control_change


def test_log_control_change_carries_before_after_reason(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(control_audit, "log_safe", lambda **kw: calls.append(kw))
    at = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
    before = {"daily_atomic": 2_000_000, "monthly_atomic": 10_000_000, "frozen": False, "frozen_at": None}
    after = {"daily_atomic": 1, "monthly_atomic": 10_000_000, "frozen": True, "frozen_at": at}

    log_control_change("admin1", "wallet.allowance.set", "user:u1", before, after, "lost laptop")

    assert calls == [
        {
            "user_id": "admin1",
            "action": "wallet.allowance.set",
            "resource": "user:u1",
            "params": {
                "before": {"daily_usd": "2", "monthly_usd": "10", "frozen": False, "frozen_at": None},
                "after": {
                    "daily_usd": "0.000001",
                    "monthly_usd": "10",
                    "frozen": True,
                    "frozen_at": "2026-10-04T12:00:00+00:00",
                },
                "reason": "lost laptop",
            },
        }
    ]


def test_log_control_change_keeps_missing_before(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(control_audit, "log_safe", lambda **kw: calls.append(kw))

    log_control_change("admin1", "wallet.allowance.set", "user:u1", None, {"frozen": False}, None)

    assert calls[0]["params"] == {"before": None, "after": {"frozen": False}, "reason": None}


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
