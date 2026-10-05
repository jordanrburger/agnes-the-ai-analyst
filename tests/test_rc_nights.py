from __future__ import annotations

import importlib
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

RC_DIR = Path(__file__).resolve().parent.parent / "scripts" / "rc"
if str(RC_DIR) not in sys.path:
    sys.path.insert(0, str(RC_DIR))

nights = importlib.import_module("nights")

PRAGUE = ZoneInfo("Europe/Prague")


@pytest.mark.parametrize(
    ("moment", "night"),
    [
        pytest.param("2026-10-01T18:59:00Z", date(2026, 10, 1), id="20:59 CEST"),
        pytest.param("2026-10-01T19:00:00Z", date(2026, 10, 2), id="21:00 CEST starts the next night"),
        pytest.param("2026-10-01T21:59:00Z", date(2026, 10, 2), id="23:59 CEST before midnight"),
        pytest.param("2026-10-01T22:33:00Z", date(2026, 10, 2), id="00:33 CEST after midnight is the same night"),
        pytest.param("2026-12-01T19:59:00Z", date(2026, 12, 1), id="20:59 CET"),
        pytest.param("2026-12-01T20:00:00Z", date(2026, 12, 2), id="21:00 CET starts the next night"),
        pytest.param("2026-10-25T00:30:00Z", date(2026, 10, 25), id="02:30 CEST before the clocks go back"),
        pytest.param("2026-10-25T01:30:00Z", date(2026, 10, 25), id="02:30 CET the second time round"),
        pytest.param("2027-03-28T00:53:00Z", date(2027, 3, 28), id="01:53 CET before the clocks spring forward"),
    ],
)
def test_night_at_is_the_prague_date_three_hours_later(moment, night):
    assert nights.night_at(nights.parse_time(moment), PRAGUE, 3) == night


def test_night_start_is_21_00_prague_the_evening_before():
    assert nights.night_start(date(2026, 10, 2), PRAGUE, 3) == datetime(2026, 10, 1, 19, 0, tzinfo=UTC)
    assert nights.night_start(date(2026, 12, 2), PRAGUE, 3) == datetime(2026, 12, 1, 20, 0, tzinfo=UTC)


def test_parse_time_refuses_a_time_without_offset():
    with pytest.raises(ValueError, match="no UTC offset"):
        nights.parse_time("2026-10-01T22:33:00")


def test_night_in_the_run_name_wins_over_the_clock():
    run = {"display_title": "RC freeze night=2026-10-02", "created_at": "2026-10-02T12:30:00Z"}
    assert nights.night_of_run(run, PRAGUE, 3) == date(2026, 10, 2)
    scheduled = {"display_title": "RC freeze (scheduled)", "created_at": "2026-10-01T22:33:00Z"}
    assert nights.night_of_run(scheduled, PRAGUE, 3) == date(2026, 10, 2)
    garbled = {"display_title": "night=2026-13-40", "created_at": "2026-10-01T22:33:00Z"}
    assert nights.night_of_run(garbled, PRAGUE, 3) == date(2026, 10, 2)


GATE = ("Clock gate",)
DONE = {"status": "completed", "conclusion": "success"}


@pytest.mark.parametrize(
    ("run", "jobs", "worked"),
    [
        (DONE, [{"name": "Clock gate", "conclusion": "success"}, {"name": "Freeze", "conclusion": "success"}], True),
        pytest.param(
            DONE,
            [{"name": "Clock gate", "conclusion": "success"}, {"name": "Freeze", "conclusion": "skipped"}],
            False,
            id="the gate let nothing through",
        ),
        ({"status": "completed", "conclusion": "failure"}, [{"name": "Freeze", "conclusion": "success"}], False),
        ({"status": "in_progress", "conclusion": None}, [{"name": "Freeze", "conclusion": "success"}], False),
        (DONE, [], False),
    ],
)
def test_did_work_needs_a_successful_run_and_a_successful_job_past_the_gate(run, jobs, worked):
    assert nights.did_work(run, jobs, GATE) is worked


def test_did_work_with_a_named_job_needs_that_job():
    jobs = [{"name": "Clock gate", "conclusion": "success"}, {"name": "Other", "conclusion": "success"}]
    assert nights.did_work(DONE, jobs, GATE, job="Semaphore") is False
    assert nights.did_work(DONE, [*jobs, {"name": "Semaphore", "conclusion": "success"}], GATE, job="Semaphore")


def test_did_work_with_a_named_job_ignores_how_the_run_ended_but_needs_it_finished():
    jobs = [{"name": "Promote", "conclusion": "success"}, {"name": "Announce", "conclusion": "failure"}]
    failed = {"status": "completed", "conclusion": "failure"}
    assert nights.did_work(failed, jobs, GATE, job="Promote") is True
    assert nights.did_work({"status": "in_progress", "conclusion": None}, jobs, GATE, job="Promote") is False
    assert nights.did_work(failed, jobs, GATE) is False


@pytest.mark.parametrize(
    ("steps", "worked"),
    [
        ([{"name": "Dispatch", "conclusion": "success"}, {"name": "Post", "conclusion": "failure"}], True),
        ([{"name": "Dispatch", "conclusion": "failure"}], False),
        ([{"name": "Other", "conclusion": "success"}], False),
        ([], False),
    ],
)
def test_did_work_with_a_named_step_needs_that_step_of_that_job(steps, worked):
    failed = {"status": "completed", "conclusion": "failure"}
    jobs = [{"name": "Freeze", "conclusion": "failure", "steps": steps}]
    assert nights.did_work(failed, jobs, GATE, job="Freeze", step="Dispatch") is worked
    assert nights.did_work(failed, jobs, GATE, job="Elsewhere", step="Dispatch") is False


def test_did_work_refuses_a_step_without_its_job():
    with pytest.raises(ValueError, match="named job"):
        nights.did_work(DONE, [], GATE, step="Dispatch")
