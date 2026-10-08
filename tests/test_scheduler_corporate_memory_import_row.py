from __future__ import annotations

_ROW = "corporate-memory-import"


def test_row_present_when_memory_is_on_and_on_postgres(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True})
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _corporate_memory_import_schedule, build_jobs

    assert _corporate_memory_import_schedule() == "every 1h"
    row = next(j for j in build_jobs() if j[0] == _ROW)
    assert row[5] == _ENQUEUE_BODIES[_ROW] == {"kind": _ROW, "idempotency_key": _ROW}


def test_row_absent_when_memory_is_off(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: None)
    from services.scheduler.__main__ import _corporate_memory_import_schedule

    assert _corporate_memory_import_schedule() is None


def test_row_absent_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True})
    from services.scheduler.__main__ import _corporate_memory_import_schedule

    assert _corporate_memory_import_schedule() is None


def test_the_improve_row_follows_the_same_gate(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: {"enabled": True})
    from services.scheduler.__main__ import _ENQUEUE_BODIES, build_jobs

    row = next(j for j in build_jobs() if j[0] == "corporate-memory-improve")
    assert row[1] == "every 1h"
    assert row[5] == _ENQUEUE_BODIES["corporate-memory-improve"] == {
        "kind": "corporate-memory-improve",
        "idempotency_key": "corporate-memory-improve",
    }
