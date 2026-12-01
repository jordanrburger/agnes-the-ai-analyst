import importlib
from types import SimpleNamespace

import pytest

MIGRATIONS = [
    importlib.import_module("migrations.versions.0657_claims_file_corpus_index"),
    importlib.import_module("migrations.versions.0702_chunks_missing_embed_index"),
]


@pytest.mark.parametrize("migration", MIGRATIONS, ids=lambda m: m.INDEX_NAME)
@pytest.mark.parametrize("large", [False, True])
def test_the_index_is_built_at_startup_only_on_a_small_table(monkeypatch, caplog, large, migration):
    built: list[str] = []
    bind = SimpleNamespace(execute=lambda *_a, **_k: SimpleNamespace(scalar=lambda: large))
    monkeypatch.setattr(
        migration,
        "op",
        SimpleNamespace(
            get_bind=lambda: bind,
            get_context=lambda: SimpleNamespace(as_sql=False),
            create_index=lambda name, *_a, **_k: built.append(name),
        ),
    )
    with caplog.at_level("WARNING"):
        migration.upgrade()
    assert migration.deferred_indexes(bind) == ({migration.INDEX_NAME} if large else set())
    assert built == ([] if large else [migration.INDEX_NAME])
    assert (migration._CONCURRENT_BUILD_SQL in caplog.text) is large
