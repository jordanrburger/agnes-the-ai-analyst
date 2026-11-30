import importlib
from types import SimpleNamespace

import pytest

from src.models.telemetry import UsageEvent, UsageSessionSummary

migration = importlib.import_module("migrations.versions.0701_usage_session_user_idx")

_TABLES = {
    "idx_usage_session_user_started": "usage_session_summary",
    "idx_usage_events_user_time_tool": "usage_events",
}


def _bind(large_tables):
    def execute(stmt, *_a, **_k):
        return SimpleNamespace(scalar=lambda: any(t in str(stmt) for t in large_tables))

    return SimpleNamespace(execute=execute)


def _patch_op(monkeypatch, bind, executed, as_sql=False):
    monkeypatch.setattr(
        migration,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            get_context=lambda: SimpleNamespace(as_sql=as_sql),
            execute=lambda stmt: executed.append(str(stmt)),
            drop_index=lambda name, **kw: executed.append(f"DROP {name} {kw['table_name']}"),
        ),
    )


@pytest.mark.parametrize("large_tables", [[], ["usage_session_summary"], ["usage_events"], list(_TABLES.values())])
def test_only_the_indexes_on_small_tables_are_built_at_startup(monkeypatch, caplog, large_tables):
    executed: list[str] = []
    bind = _bind(large_tables)
    _patch_op(monkeypatch, bind, executed)
    with caplog.at_level("WARNING"):
        migration.upgrade()
    deferred = {name for name, table in _TABLES.items() if table in large_tables}
    assert migration.deferred_indexes(bind) == deferred
    assert executed == [migration._build_sql(n, False) for n in _TABLES if n not in deferred]
    for name in _TABLES:
        assert (migration._build_sql(name, True) in caplog.text) is (name in deferred)


def test_the_offline_sql_path_builds_every_index_plainly(monkeypatch):
    executed: list[str] = []
    _patch_op(monkeypatch, _bind(list(_TABLES.values())), executed, as_sql=True)
    migration.upgrade()
    assert executed == [migration._build_sql(n, False) for n in _TABLES]
    assert all("CONCURRENTLY" not in s for s in executed)


def test_downgrade_drops_both_indexes(monkeypatch):
    executed: list[str] = []
    _patch_op(monkeypatch, _bind([]), executed)
    migration.downgrade()
    assert sorted(executed) == sorted(f"DROP {n} {t}" for n, t in _TABLES.items())


def test_the_models_declare_the_migrated_indexes():
    models = {"usage_session_summary": UsageSessionSummary, "usage_events": UsageEvent}
    for name, table in _TABLES.items():
        assert name in {i.name for i in models[table].__table__.indexes}
        assert name in migration._build_sql(name, False)
