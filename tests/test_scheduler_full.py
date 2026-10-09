"""Tests for schedule parsing and due-check logic in src/scheduler.py."""

import pytest

from src.scheduler import parse_interval_minutes


# ---------------------------------------------------------------------------
# parse_interval_minutes
# ---------------------------------------------------------------------------

class TestParseIntervalMinutes:
    def test_every_15m(self):
        assert parse_interval_minutes("every 15m") == 15

    def test_every_1h(self):
        assert parse_interval_minutes("every 1h") == 60

    def test_every_2h(self):
        assert parse_interval_minutes("every 2h") == 120

    def test_every_30m(self):
        assert parse_interval_minutes("every 30m") == 30

    def test_every_0m(self):
        # Edge case: zero minutes is still a valid parse
        assert parse_interval_minutes("every 0m") == 0


# ---------------------------------------------------------------------------
# is_table_due  — interval schedules
# ---------------------------------------------------------------------------
