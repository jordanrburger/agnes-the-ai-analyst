from __future__ import annotations

_ROW = "corporate-memory-recheck"


def test_row_present_hourly_when_memory_is_on_and_on_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True})
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert (row[1], row[2], row[3]) == ("every 1h", "/api/jobs", "POST")
    assert row[5] == _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_when_memory_is_off_or_on_duckdb(monkeypatch):
    from services.scheduler.__main__ import build_jobs

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: None)
    assert all(j[0] != _ROW for j in build_jobs())
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True})
    assert all(j[0] != _ROW for j in build_jobs())
