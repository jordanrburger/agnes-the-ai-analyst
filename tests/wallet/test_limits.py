from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.wallet.limits import LimitCheck, ReservationSettings, Usage, day_bounds, first_violation, month_bounds
from src.wallet.refusals import Refusal


def test_first_violation_boundaries():
    checks = [LimitCheck(Refusal.mandate_exhausted, 10, Usage(settled=4, outstanding=3))]
    assert first_violation(3, checks) is None
    assert first_violation(4, checks) is Refusal.mandate_exhausted


def test_first_violation_returns_first_failing_check_in_order():
    checks = [
        LimitCheck(Refusal.mandate_exhausted, 100, Usage(0, 0)),
        LimitCheck(Refusal.allowance_daily_exhausted, 5, Usage(5, 0)),
        LimitCheck(Refusal.over_purchase_cap, 0, Usage(0, 0)),
    ]
    assert first_violation(1, checks) is Refusal.allowance_daily_exhausted
    assert first_violation(1, []) is None


@pytest.mark.parametrize(
    ("mandate_cap", "merchant_max", "amount", "expected"),
    [
        (None, None, 50, None),
        (None, None, 101, Refusal.over_instance_ceiling),
        (10, None, 11, Refusal.over_purchase_cap),
        (None, 10, 11, Refusal.over_purchase_cap),
        (30, 10, 20, Refusal.over_purchase_cap),
        (10, 30, 10, None),
    ],
)
def test_per_purchase_checks_take_the_lower_cap_then_the_ceiling(mandate_cap, merchant_max, amount, expected):
    from src.wallet.limits import per_purchase_checks

    checks = per_purchase_checks(
        {"per_purchase_cap_atomic": mandate_cap}, {"published_max_atomic": merchant_max}, max_purchase_atomic=100
    )
    assert first_violation(amount, checks) is expected


def test_per_purchase_checks_without_a_merchant_use_the_mandate_cap():
    from src.wallet.limits import per_purchase_checks

    checks = per_purchase_checks({"per_purchase_cap_atomic": 5}, None, max_purchase_atomic=100)
    assert first_violation(6, checks) is Refusal.over_purchase_cap


def test_window_bounds_are_utc_day_and_calendar_month():
    now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert day_bounds(now) == (datetime(2026, 12, 31, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert month_bounds(now) == (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    assert month_bounds(datetime(2026, 2, 10, tzinfo=UTC)) == (
        datetime(2026, 2, 1, tzinfo=UTC),
        datetime(2026, 3, 1, tzinfo=UTC),
    )


def test_window_bounds_reject_naive_datetimes():
    with pytest.raises(ValueError):
        day_bounds(datetime(2026, 1, 1))  # noqa: DTZ001


def test_reservation_settings_is_frozen():
    settings = ReservationSettings(duplicate_window_s=60, max_purchase_atomic=1, reserved_lease_s=30)
    with pytest.raises(AttributeError):
        settings.max_purchase_atomic = 2  # type: ignore[misc]
