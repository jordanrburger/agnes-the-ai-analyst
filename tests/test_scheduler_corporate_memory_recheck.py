from __future__ import annotations

_ROW = "corporate-memory-recheck"


def test_row_present_hourly_on_postgres_even_with_memory_off(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: None)
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert (row[1], row[2], row[3]) == ("every 1h", "/api/jobs", "POST")
    assert row[5] == _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from services.scheduler.__main__ import build_jobs

    assert all(j[0] != _ROW for j in build_jobs())
