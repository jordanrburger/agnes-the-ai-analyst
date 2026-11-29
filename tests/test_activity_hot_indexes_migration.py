import importlib
from types import SimpleNamespace

import pytest

from src.models.audit import AuditLog

migration = importlib.import_module("migrations.versions.0698_activity_hot_indexes")


@pytest.mark.parametrize("large", [False, True])
def test_the_index_is_built_at_startup_only_on_a_small_audit_table(monkeypatch, caplog, large):
    executed: list[str] = []
    bind = SimpleNamespace(execute=lambda *_a, **_k: SimpleNamespace(scalar=lambda: large))
    monkeypatch.setattr(
        migration,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            get_context=lambda: SimpleNamespace(as_sql=False),
            execute=lambda stmt: executed.append(str(stmt)),
        ),
    )
    with caplog.at_level("WARNING"):
        migration.upgrade()
    assert migration.deferred_indexes(bind) == ({migration.INDEX_NAME} if large else set())
    built = f"CREATE INDEX IF NOT EXISTS {migration.INDEX_NAME} ON audit_log (user_id, timestamp DESC, id DESC);"
    assert executed == ([] if large else [built])
    assert (migration._CONCURRENT_BUILD_SQL in caplog.text) is large


def test_the_model_declares_the_migrated_index():
    index = next(i for i in AuditLog.__table__.indexes if i.name == migration.INDEX_NAME)
    assert [str(c) for c in index.expressions] == ["audit_log.user_id", "timestamp DESC", "id DESC"]
