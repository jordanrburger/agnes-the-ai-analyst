"""The ``artifacts-usage-telemetry-flush`` and ``artifacts-usage-daily``
enqueue rows and worker kinds (spec 2026-09-26 §2 "Pipeline")."""

from __future__ import annotations

import pytest

_FLUSH = "artifacts-usage-telemetry-flush"
_DAILY = "artifacts-usage-daily"


@pytest.mark.parametrize(("row", "schedule"), [(_FLUSH, "every 1m"), (_DAILY, "daily 00:15")])
def test_rows_present_on_postgres(monkeypatch, row, schedule):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    job = next(j for j in build_jobs() if j[0] == row)
    assert job[1] == schedule
    assert job[2] == "/api/jobs" and job[3] == "POST" and job[5] == _ENQUEUE_BODIES[row]
    assert _ENQUEUE_BODIES[row] == {"kind": row, "idempotency_key": row}


def test_rows_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    names = {j[0] for j in build_jobs()}
    assert _FLUSH not in names and _DAILY not in names


@pytest.mark.parametrize("kind", [_FLUSH, _DAILY])
def test_kinds_registered_on_the_light_lane(kind):
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS, LIGHT_LANE

    register_all_kinds()
    assert JOB_KINDS[kind].lane == LIGHT_LANE


@pytest.mark.parametrize("kind", [_FLUSH, _DAILY])
def test_handlers_skip_while_disabled(monkeypatch, kind):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"usage_telemetry": {"enabled": False}})
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS

    register_all_kinds()
    assert JOB_KINDS[kind].handler({}) == {"status": "skipped", "reason": "disabled"}


@pytest.mark.parametrize("kind", [_FLUSH, _DAILY])
def test_handlers_skip_on_duckdb(monkeypatch, kind):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"usage_telemetry": {"enabled": True}})
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS

    register_all_kinds()
    assert JOB_KINDS[kind].handler({}) == {"status": "skipped", "reason": "requires_postgres_backend"}
