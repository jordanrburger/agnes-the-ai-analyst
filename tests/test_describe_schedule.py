"""`src.scheduler.describe_schedule` — a cadence the way a person says it.

Display only, beside the stored expression. Anything it cannot say plainly
comes back verbatim: a wrong English sentence is worse than an honest cron
line."""

from __future__ import annotations

import pytest

from src.scheduler import describe_schedule, is_valid_schedule


@pytest.mark.parametrize(
    ("expr", "said"),
    [
        ("every 1h", "Every hour"),
        ("every 4h", "Every 4 hours"),
        ("every 30m", "Every 30 minutes"),
        ("every 1m", "Every minute"),
        ("every 120m", "Every 2 hours"),
        ("daily 07:00", "Every day at 07:00 UTC"),
        ("daily 19:00,07:00", "Every day at 07:00 and 19:00 UTC"),
        ("daily 07:00,12:00,19:00", "Every day at 07:00, 12:00 and 19:00 UTC"),
        ("cron 0 7 * * 1-5", "Weekdays at 07:00 UTC"),
        ("cron 30 7 * * *", "Every day at 07:30 UTC"),
        ("cron 0 9 * * 1", "Mondays at 09:00 UTC"),
        ("cron 0 9 * * 4,1", "Mondays and Thursdays at 09:00 UTC"),
        ("cron 0 9 * * 0", "Sundays at 09:00 UTC"),
        ("cron 0 9 * * 0,6", "Weekends at 09:00 UTC"),
        ("cron 15 * * * *", "Every hour at :15"),
        ("cron 0 9 1 * *", "Monthly on the 1st at 09:00 UTC"),
        ("cron 0 9 22 * *", "Monthly on the 22nd at 09:00 UTC"),
        ("cron 0 9 13 * *", "Monthly on the 13th at 09:00 UTC"),
        ("cron 0 9 1 */3 *", "Every 3 months on the 1st at 09:00 UTC"),
    ],
)
def test_common_shapes_are_said_plainly(expr, said):
    assert is_valid_schedule(expr), "the table only holds cadences the scheduler accepts"
    assert describe_schedule(expr) == said


@pytest.mark.parametrize(
    "expr", ["cron 0 9 * */3 1", "cron */5 * * * *", "cron 0 9-17 * * 1-5", "every 0m", "manual", "on_change"]
)
def test_anything_else_comes_back_verbatim(expr):
    assert describe_schedule(expr) == expr


@pytest.mark.parametrize("expr", [None, "", "daily 25:00", "nonsense"])
def test_an_invalid_or_empty_cadence_is_not_described(expr):
    assert describe_schedule(expr) == (expr or "")


def test_a_month_step_that_does_not_divide_the_year_stays_an_expression():
    """`*/5` fires in Jan, Jun and Nov, then Jan two months later."""
    from src.scheduler import describe_schedule

    assert describe_schedule("cron 0 9 1 */5 *") == "cron 0 9 1 */5 *"
    assert describe_schedule("cron 0 9 1 */3 *") == "Every 3 months on the 1st at 09:00 UTC"
