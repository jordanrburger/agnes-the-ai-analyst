from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


dl = _load("rc_deadline_under_test", "scripts/rc/deadline.py")

PRAGUE = ZoneInfo("Europe/Prague")
NIGHT = date(2026, 10, 2)
CLOCK = time(5, 30)


def _budget(now: datetime, **overrides):
    kwargs = {
        "night": NIGHT,
        "clock": CLOCK,
        "tz": PRAGUE,
        "cap_minutes": 120,
        "reserve_minutes": 15,
        "min_minutes": 10,
        "max_lead_hours": 12,
    }
    kwargs.update(overrides)
    return dl.budget(now, **kwargs)


def test_early_start_is_capped_at_the_suite_timeout():
    result = _budget(datetime(2026, 10, 2, 1, 0, tzinfo=PRAGUE))
    assert result.run is True
    assert result.minutes == 120
    assert "timeout" in result.reason


def test_late_start_is_cut_to_the_deadline_minus_the_reserve():
    # 04:00 Prague: 90 minutes to 05:30, 15 kept for the semaphore.
    result = _budget(datetime(2026, 10, 2, 4, 0, tzinfo=PRAGUE))
    assert (result.run, result.minutes) == (True, 75)
    assert "deadline" in result.reason


def test_deadline_is_prague_time_in_winter_and_summer():
    summer = _budget(datetime(2026, 7, 2, 1, 0, tzinfo=UTC), night=date(2026, 7, 2))
    assert summer.deadline.astimezone(UTC) == datetime(2026, 7, 2, 3, 30, tzinfo=UTC)
    winter = _budget(datetime(2026, 12, 2, 1, 0, tzinfo=UTC), night=date(2026, 12, 2))
    assert winter.deadline.astimezone(UTC) == datetime(2026, 12, 2, 4, 30, tzinfo=UTC)


def test_too_little_time_does_not_start_the_tests():
    result = _budget(datetime(2026, 10, 2, 5, 8, tzinfo=PRAGUE))
    assert result.run is False
    assert result.minutes == 10, "a skipped step still gets a valid timeout value"
    assert "only 7 minutes" in result.reason


def test_after_the_deadline_reports_zero_minutes_left():
    result = _budget(datetime(2026, 10, 2, 6, 0, tzinfo=PRAGUE))
    assert result.run is False
    assert "only 0 minutes" in result.reason


def test_a_night_far_in_the_future_is_an_input_error():
    with pytest.raises(dl.DeadlineError, match="is the night right"):
        _budget(datetime(2026, 9, 30, 22, 0, tzinfo=PRAGUE))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [({"cap_minutes": 0}, "cap"), ({"min_minutes": -1}, "min"), ({"reserve_minutes": -5}, "reserve")],
)
def test_nonsense_limits_are_refused(overrides, message):
    with pytest.raises(dl.DeadlineError, match=message):
        _budget(datetime(2026, 10, 2, 1, 0, tzinfo=PRAGUE), **overrides)


def test_naive_now_is_refused():
    with pytest.raises(dl.DeadlineError, match="timezone-aware"):
        _budget(datetime(2026, 10, 2, 1, 0))  # noqa: DTZ001 - the naive value under test


@pytest.mark.parametrize("text", ["5:3x", "0530", "25:00"])
def test_parse_clock_refuses_malformed_times(text):
    with pytest.raises(dl.DeadlineError):
        dl.parse_clock(text)


def test_cli_writes_github_output(tmp_path, monkeypatch, capsys):
    output = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    code = dl.main(
        [
            "--night", "2026-10-02", "--deadline", "05:30", "--tz", "Europe/Prague",
            "--cap-minutes", "120", "--reserve-minutes", "15", "--min-minutes", "10",
            "--max-lead-hours", "12", "--now", "2026-10-02T02:00:00+02:00",
        ]
    )  # fmt: skip
    assert code == 0
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values["minutes"] == "120"
    assert values["run"] == "true"
    assert values["deadline"] == "2026-10-02T05:30:00+02:00"
    assert "run=true" in capsys.readouterr().out


def test_cli_rejects_a_malformed_night(capsys):
    code = dl.main(
        [
            "--night", "2026-13-02", "--deadline", "05:30", "--tz", "Europe/Prague", "--cap-minutes", "120",
            "--reserve-minutes", "15", "--min-minutes", "10", "--max-lead-hours", "12",
            "--now", "2026-10-02T02:00:00+02:00",
        ]
    )  # fmt: skip
    assert code == dl.EXIT_USAGE
    assert "not a YYYY-MM-DD date" in capsys.readouterr().err


def test_cli_rejects_unknown_time_zone(capsys):
    code = dl.main(
        [
            "--night", "2026-10-02", "--deadline", "05:30", "--tz", "Mars/Olympus",
            "--cap-minutes", "120", "--reserve-minutes", "15", "--min-minutes", "10", "--max-lead-hours", "12",
        ]
    )  # fmt: skip
    assert code == dl.EXIT_USAGE
    assert "unknown time zone" in capsys.readouterr().err
