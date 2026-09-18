"""The ``support-sync`` enqueue row exists only where it can actually work.

Three conditions, and each absent one is a row that would enqueue a job every
interval for the handler to refuse:

* no tracker URL — the feature is simply not configured;
* no intake secret — ``_post`` needs both and returns a silent no-result
  without the secret, so a URL-only instance would read up to 150 rows per
  tick, send nothing, and log nothing after the boot warning;
* a DuckDB app-state backend — ``issue_reports`` is Postgres-only (A3), so
  the handler can only skip, and a standing red job says nothing an operator
  can act on.

Same registration discipline as ``test_scheduler_next_action_mining_row.py``:
absent config means no scheduler row at all rather than a guessed cadence.
"""

from __future__ import annotations

import pytest

_ROW = "support-sync"
_URL = "https://intake.example.com/x1"
_SECRET = "s" * 40


@pytest.fixture
def _pg(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)


def _schedule():
    from services.scheduler.__main__ import _support_sync_schedule

    return _support_sync_schedule()


def _rows():
    from services.scheduler.__main__ import build_jobs

    return {j[0] for j in build_jobs()}


def test_row_present_when_configured_on_postgres(monkeypatch, _pg):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    assert _schedule() is not None
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[2] == "/api/jobs" and row[3] == "POST" and row[5] == _ENQUEUE_BODIES[_ROW]
    assert _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_with_no_tracker(monkeypatch, _pg):
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_URL", raising=False)
    monkeypatch.setattr("app.support_config.intake_url", lambda: "")

    assert _schedule() is None
    assert _ROW not in _rows()


def test_row_absent_when_the_secret_is_missing(monkeypatch, _pg):
    """URL-set + secret-missing cannot send anything, so it is not
    configured — registering it would be a job every interval doing nothing,
    silently."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_SECRET", raising=False)

    assert _schedule() is None
    assert _ROW not in _rows()


def test_row_absent_when_the_secret_is_too_short(monkeypatch, _pg):
    """`support_config` treats a sub-32-character secret as unset, so the
    scheduler must agree rather than register a row that cannot send."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "tooshort")

    assert _schedule() is None
    assert _ROW not in _rows()


def test_row_absent_on_duckdb(monkeypatch):
    """`issue_reports` is Postgres-only, so the handler could only skip —
    and a job that fails or skips every interval is a standing red mark an
    operator cannot act on."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    assert _schedule() is None
    assert _ROW not in _rows()


def test_the_cadence_follows_the_configured_retry_interval(monkeypatch, _pg):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_RETRY_INTERVAL", "3600")

    assert _schedule() == "every 1h"
