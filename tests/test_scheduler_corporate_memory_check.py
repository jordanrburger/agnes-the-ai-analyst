from __future__ import annotations

_ROW = "corporate-memory-check"


def test_row_present_every_ten_minutes_on_postgres_even_with_memory_off(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: None)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _corporate_memory_check_schedule, build_jobs

    assert _corporate_memory_check_schedule() == "every 10m"
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert (row[1], row[2], row[3]) == ("every 10m", "/api/jobs", "POST")
    assert row[5] == _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import _corporate_memory_check_schedule, build_jobs

    assert _corporate_memory_check_schedule() is None
    assert all(j[0] != _ROW for j in build_jobs())


def test_row_absent_when_the_backend_cannot_be_told(monkeypatch):
    def broken():
        raise RuntimeError("backend unreadable")

    monkeypatch.setattr("src.repositories.use_pg", broken)
    from services.scheduler.__main__ import _corporate_memory_check_schedule

    assert _corporate_memory_check_schedule() is None
