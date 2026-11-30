from __future__ import annotations

import pytest

_ROW = "brain-pages-sync"


def _env(monkeypatch, *, pg=True, memory=True, switch=True):
    monkeypatch.setattr("src.repositories.use_pg", lambda: pg)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True} if memory else None)
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: switch if name == "brain_pages" else real(name))


def test_row_present_when_switch_memory_and_postgres_are_on(monkeypatch):
    _env(monkeypatch)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _brain_pages_sync_schedule, build_jobs

    assert _brain_pages_sync_schedule() == "every 5m"
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[1] == "every 5m"
    assert row[5] == _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


@pytest.mark.parametrize("off", ["pg", "memory", "switch"])
def test_row_absent_when_a_condition_is_off(monkeypatch, off):
    _env(monkeypatch, **{off: False})
    from services.scheduler.__main__ import _brain_pages_sync_schedule, build_jobs

    assert _brain_pages_sync_schedule() is None
    assert all(j[0] != _ROW for j in build_jobs())


def test_settle_row_every_two_minutes_with_the_same_gating(monkeypatch):
    _env(monkeypatch)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _brain_pages_settle_schedule, build_jobs

    assert _brain_pages_settle_schedule() == "every 2m"
    row = next(j for j in build_jobs() if j[0] == "brain-pages-settle")
    assert row[1] == "every 2m"
    assert (
        row[5]
        == _ENQUEUE_BODIES["brain-pages-settle"]
        == {
            "kind": "brain-pages-settle",
            "idempotency_key": "brain-pages-settle",
        }
    )


@pytest.mark.parametrize("off", ["pg", "memory", "switch"])
def test_settle_row_absent_when_a_condition_is_off(monkeypatch, off):
    _env(monkeypatch, **{off: False})
    from services.scheduler.__main__ import _brain_pages_settle_schedule, build_jobs

    assert _brain_pages_settle_schedule() is None
    assert all(j[0] != "brain-pages-settle" for j in build_jobs())


def test_audit_not_scheduled(monkeypatch):
    _env(monkeypatch)
    from services.scheduler import __main__ as scheduler

    assert not hasattr(scheduler, "_brain_pages_audit_schedule")
    assert "brain-pages-audit" not in scheduler._ENQUEUE_BODIES
    assert all(j[0] != "brain-pages-audit" for j in scheduler.build_jobs())
