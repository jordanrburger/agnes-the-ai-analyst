"""``marketplace_registry.first_synced_at`` and ``marketplace_plugins.version_changed_at``."""

from __future__ import annotations

import sqlalchemy as sa

from src.repositories.marketplace_plugins_pg import MarketplacePluginsPgRepository
from src.repositories.marketplace_registry_pg import MarketplaceRegistryPgRepository


def _plugins(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT name, created_at, version_changed_at FROM marketplace_plugins ORDER BY name")
        ).all()
    return {r[0]: (r[1], r[2]) for r in rows}


def test_first_sync_is_set_once_and_later_plugins_and_version_changes_land_after_it(pg_engine_with_schema):
    engine = pg_engine_with_schema
    registry = MarketplaceRegistryPgRepository(engine)
    plugins = MarketplacePluginsPgRepository(engine)
    registry.register(id="mk", name="Market", url="https://example.invalid/mk.git")
    assert registry.get("mk")["first_synced_at"] is None

    plugins.replace_for_marketplace("mk", [{"name": "a", "version": "1.0"}, {"name": "b"}])
    first = registry.get("mk")["first_synced_at"]
    assert first is not None
    assert {name: created for name, (created, _) in _plugins(engine).items()} == {"a": first, "b": first}

    plugins.replace_for_marketplace(
        "mk", [{"name": "a", "version": "1.1"}, {"name": "b", "version": "1.0"}, {"name": "c", "version": "1.0"}]
    )
    assert registry.get("mk")["first_synced_at"] == first
    rows = _plugins(engine)
    assert rows["c"][0] > first and rows["c"][1] is None
    assert rows["a"][1] > first
    assert rows["b"][1] is None
    changed = rows["a"][1]

    plugins.replace_for_marketplace(
        "mk", [{"name": "a", "version": "1.1"}, {"name": "b", "version": "1.0"}, {"name": "c", "version": "1.0"}]
    )
    rows = _plugins(engine)
    assert rows["a"][1] == changed
    assert rows["c"][1] is None
