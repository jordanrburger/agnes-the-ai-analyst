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

The row and the handler's own re-check read ONE predicate,
``support_config.outbound_can_reach_tracker()``, so they cannot restate the
condition differently and drift (#2669).

**An absent cutover is deliberately NOT one of the three.** It switches off
the report phase, not the tick: the comment phase never consults a cutover,
so an instance that lost its cutover still has deliverable reporter
follow-ups on reports that already filed, and dropping this row would leave
a transiently-failed one unretried for ever.

Same registration discipline as ``test_scheduler_next_action_mining_row.py``:
absent config means no scheduler row at all rather than a guessed cadence.
"""

from __future__ import annotations

import pytest

_ROW = "support-sync"
_URL = "https://intake.example.com/x1"
_SECRET = "s" * 40
_CUTOVER = "2026-01-01"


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
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", _CUTOVER)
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
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", _CUTOVER)
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_SECRET", raising=False)

    assert _schedule() is None
    assert _ROW not in _rows()


def test_row_absent_when_the_secret_is_too_short(monkeypatch, _pg):
    """`support_config` treats a sub-32-character secret as unset, so the
    scheduler must agree rather than register a row that cannot send."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", _CUTOVER)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "tooshort")

    assert _schedule() is None
    assert _ROW not in _rows()


def test_row_absent_on_duckdb(monkeypatch):
    """`issue_reports` is Postgres-only, so the handler could only skip —
    and a job that fails or skips every interval is a standing red mark an
    operator cannot act on."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", _CUTOVER)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    assert _schedule() is None
    assert _ROW not in _rows()


def test_the_cadence_follows_the_configured_retry_interval(monkeypatch, _pg):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", _CUTOVER)
    monkeypatch.setenv("AGNES_SUPPORT_RETRY_INTERVAL", "3600")

    assert _schedule() == "every 1h"


def test_the_row_survives_a_missing_cutover_so_comments_still_retry(monkeypatch, _pg):
    """#2669 asked for the row to go when only the cutover is missing. It
    must not.

    `list_pending_comments` takes no cutover and `_deliver_comment` never
    consults one, so an instance that mirrored for months and then lost its
    cutover still has deliverable reporter follow-ups on reports that
    already filed. Dropping the row would leave a transiently-failed comment
    unretried for ever - a silent loss, which is the exact failure class
    this whole change is about. The report phase gates on the cutover
    instead, inside the handler, where it belongs.
    """
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.delenv("AGNES_SUPPORT_CUTOVER_AT", raising=False)

    assert _schedule() is not None
    assert _ROW in _rows()


def test_an_unparseable_cutover_does_not_drop_the_row_either(monkeypatch, _pg):
    """A typo resolves to None, and None must not cost comment retry."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", _URL)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", _SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "last tuesday")

    assert _schedule() is not None
    assert _ROW in _rows()
