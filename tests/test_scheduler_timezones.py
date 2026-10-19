from datetime import UTC, datetime

import pytest

from src.scheduler import describe_schedule, is_table_due, is_valid_timezone, next_due_at

PRAGUE = "Europe/Prague"


def utc(month, day, hour, minute=0, year=2026):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def due(schedule, last, now, tz=PRAGUE):
    return is_table_due(schedule, last.isoformat(), now=now, tz=tz)


class TestSpringGap:
    @pytest.mark.parametrize(
        ("schedule", "last", "now", "expected"),
        [
            ("daily 02:30", utc(3, 28, 1, 30), utc(3, 29, 0, 59), False),
            ("daily 02:30", utc(3, 28, 1, 30), utc(3, 29, 1, 0), True),
            ("every 1h", utc(3, 29, 0, 30), utc(3, 29, 1, 30), True),
            ("every 1h", utc(3, 29, 0, 30), utc(3, 29, 1, 29), False),
        ],
    )
    def test_gap_fires_at_first_valid_minute_and_intervals_stay_elapsed(self, schedule, last, now, expected):
        assert due(schedule, last, now) is expected

    def test_gap_slots_coalesce_into_one_run(self):
        assert due("daily 02:00,02:30", utc(3, 29, 0, 0), utc(3, 29, 1, 0))
        assert not due("daily 02:00,02:30", utc(3, 29, 1, 0), utc(3, 29, 5, 0))

    def test_next_due_names_the_first_valid_minute(self):
        after_run = utc(3, 28, 1, 30)
        assert next_due_at("daily 02:30", after_run.isoformat(), now=utc(3, 28, 12, 0), tz=PRAGUE) == utc(3, 29, 1, 0)


class TestFallFold:
    def test_ambiguous_time_uses_first_occurrence_and_fires_once(self):
        last = utc(10, 25, 0, 0)
        assert not due("daily 02:30", last, utc(10, 25, 0, 29))
        assert due("daily 02:30", last, utc(10, 25, 0, 30))
        assert not due("daily 02:30", utc(10, 25, 0, 30), utc(10, 25, 1, 30))

    def test_second_occurrence_check_neither_misses_nor_double_fires(self):
        last_before_fold = utc(10, 24, 23, 0)
        assert due("daily 02:10", last_before_fold, utc(10, 25, 1, 10))
        assert not due("daily 02:10", utc(10, 25, 1, 10), utc(10, 25, 1, 11))
        assert not due("daily 02:10", utc(10, 25, 0, 10), utc(10, 25, 1, 10))


class TestWeekdayCronKeepsLocalTime:
    SCHEDULE = "cron 0 9 * * 1-5"

    @pytest.mark.parametrize(
        ("last", "before", "at"),
        [
            (utc(3, 27, 8, 0), utc(3, 30, 6, 59), utc(3, 30, 7, 0)),
            (utc(10, 23, 7, 0), utc(10, 26, 7, 59), utc(10, 26, 8, 0)),
        ],
    )
    def test_nine_local_across_daylight_saving_changes(self, last, before, at):
        assert not due(self.SCHEDULE, last, before)
        assert due(self.SCHEDULE, last, at)
        assert next_due_at(self.SCHEDULE, last.isoformat(), now=last.replace(hour=last.hour + 1), tz=PRAGUE) == at

    def test_weekend_is_skipped(self):
        assert not due(self.SCHEDULE, utc(3, 27, 8, 0), utc(3, 29, 12, 0))


class TestHalfHourDaylightSaving:
    ZONE = "Australia/Lord_Howe"

    def test_gap_of_thirty_minutes(self):
        last = utc(10, 3, 10, 0)
        assert not due("daily 02:15", last, utc(10, 3, 15, 29), self.ZONE)
        assert due("daily 02:15", last, utc(10, 3, 15, 30), self.ZONE)

    def test_fold_of_thirty_minutes(self):
        last = utc(4, 4, 10, 0)
        assert not due("daily 01:45", last, utc(4, 4, 14, 44), self.ZONE)
        assert due("daily 01:45", last, utc(4, 4, 14, 45), self.ZONE)
        assert not due("daily 01:45", utc(4, 4, 14, 45), utc(4, 4, 15, 15), self.ZONE)


class TestOmittedZoneIsUtc:
    @pytest.mark.parametrize(
        "schedule",
        ["daily 02:30", "daily 07:00,19:00", "cron 0 9 * * 1-5", "cron */15 * * * *", "every 90m"],
    )
    def test_utc_zone_matches_no_zone(self, schedule):
        last = utc(3, 27, 8, 0)
        for hour in range(0, 24, 3):
            now = utc(3, 29, hour, 17)
            assert is_table_due(schedule, last.isoformat(), now=now) == is_table_due(
                schedule, last.isoformat(), now=now, tz="UTC"
            )
            assert next_due_at(schedule, last.isoformat(), now=now) == next_due_at(
                schedule, last.isoformat(), now=now, tz="UTC"
            )


def test_unknown_zone_is_never_due():
    assert not is_valid_timezone("Mars/Olympus")
    assert not due("daily 02:30", utc(3, 28, 0, 0), utc(3, 30, 0, 0), tz="Mars/Olympus")


def test_describe_names_the_zone():
    assert describe_schedule("cron 0 9 * * 1-5", PRAGUE) == "Weekdays at 09:00 Europe/Prague"
    assert describe_schedule("cron 0 9 * * 1-5") == "Weekdays at 09:00 UTC"
