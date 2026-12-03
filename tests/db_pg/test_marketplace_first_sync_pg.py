from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa


def _plugins(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT name, created_at, version_changed_at FROM marketplace_plugins ORDER BY name")
        ).all()
    return {r[0]: (r[1], r[2]) for r in rows}


def test_first_sync_is_set_once_and_later_plugins_and_version_changes_land_after_it(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()
    from src.repositories import marketplace_plugins_repo, marketplace_registry_repo

    registry = marketplace_registry_repo()
    plugins = marketplace_plugins_repo()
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


@pytest.fixture
def history_repos(pg_engine_with_schema, monkeypatch):
    from app import switches
    from src import db_pg
    from src.repositories import marketplace_contributions_repo, marketplace_plugins_repo, marketplace_registry_repo

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "true")
    real_switch_value = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "activity_skills" else real_switch_value(name)
    )
    db_pg.dispose()
    registry = marketplace_registry_repo()
    registry.register(id="history", name="Team Market", url="https://example.invalid/history.git")
    clock = [datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=28)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    monkeypatch.setattr("src.repositories.marketplace_plugins_pg.datetime", Clock)
    yield registry, marketplace_plugins_repo(), marketplace_contributions_repo(), clock
    db_pg.dispose()


def test_removal_readd_and_repeat_sync_preserve_weekly_history(history_repos):
    from app.services.activity_summary import build_activity_skills

    registry, plugins, history, clock = history_repos
    first = clock[0]
    imported = {"name": "imported", "version": "1"}
    added = {"name": "added", "version": "1", "author": {"name": "Ann"}}
    plugins.replace_for_marketplace("history", [imported])
    assert history.list_since(first) == []
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [imported, added])
    facts = history.list_since(first)
    assert [(f["name"], f["kind"], f["occurred_at"]) for f in facts] == [("added", "new", clock[0])]
    plugins.replace_for_marketplace("history", [])
    assert plugins.list_for_marketplace("history") == []
    assert history.list_since(first) == facts
    clock[0] += timedelta(days=1)
    for _ in range(2):
        plugins.replace_for_marketplace("history", [imported, added])
        assert history.list_since(first) == facts
    clock[0] += timedelta(days=6)
    plugins.replace_for_marketplace("history", [imported, {**added, "version": "2"}])
    plugins.replace_for_marketplace("history", [imported, {**added, "version": "2"}])
    clock[0] += timedelta(days=7)
    for version in ("3", "4", "4"):
        plugins.replace_for_marketplace("history", [imported, {**added, "version": version}])
    plugins.clear_for_marketplace("history")
    result = build_activity_skills(90)
    assert result["state"] == "ready"

    def week(moment):
        return (moment.date() - timedelta(days=moment.weekday())).isoformat()

    assert [(w["week_start"], w["new"], w["updates"]) for w in result["weeks"] if w["new"] or w["updates"]] == [
        (week(first + timedelta(days=7)), 1, 0),
        (week(first + timedelta(days=14)), 0, 1),
        (week(first + timedelta(days=21)), 0, 2),
    ]
    assert result["contributors"] == [{"author": "Ann", "new": 1, "updates": 3}]
    assert registry.get("history")["first_synced_at"] == first
    assert registry.get("history")["contribution_history_started_at"] == first
    assert len(history.list_since(first + timedelta(days=21))) == 2


def test_existing_first_sync_gets_no_fabricated_history_and_builtin_is_excluded(history_repos, pg_engine_with_schema):
    registry, plugins, history, clock = history_repos
    first = clock[0]
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE marketplace_registry SET first_synced_at = :first WHERE id = 'history'"),
            {"first": first - timedelta(days=20)},
        )
    plugins.replace_for_marketplace("history", [{"name": "a", "version": "1"}, {"name": "no-version"}])
    assert registry.get("history")["first_synced_at"] == first - timedelta(days=20)
    assert history.list_since(first - timedelta(days=30)) == []
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [{"name": "a", "version": "2"}, {"name": "no-version", "version": "1"}])
    plugins.replace_for_marketplace("history", [])
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [{"name": "a", "version": "2"}])
    facts = history.list_since(first)
    assert [(f["name"], f["kind"], f["occurred_at"], f["marketplace_name"]) for f in facts] == [
        ("a", "updates", first + timedelta(days=7), "Team Market")
    ]
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE marketplace_registry SET is_builtin = TRUE WHERE id = 'history'"))
    assert history.list_since(first) == []


@pytest.mark.parametrize("duplicate", [False, True], ids=["unique", "duplicate-last-entry-wins"])
def test_concurrent_same_version_sync_records_one_update(history_repos, duplicate):
    _, plugins, history, clock = history_repos
    first = clock[0]
    plugins.replace_for_marketplace("history", [{"name": "a", "version": "1"}])
    clock[0] += timedelta(days=7)
    manifest = [{"name": "a", "version": "2"}]
    if duplicate:
        manifest.insert(0, {"name": " a ", "version": "0"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: plugins.replace_for_marketplace("history", manifest), range(2)))
    assert results == [len(manifest), len(manifest)]
    for _ in range(2):
        plugins.replace_for_marketplace("history", manifest)
    assert [(f["name"], f["kind"], f["occurred_at"]) for f in history.list_since(first)] == [("a", "updates", clock[0])]


def test_registry_deletion_ends_history_identity_but_plugin_removal_does_not(history_repos, pg_engine_with_schema):
    registry, plugins, history, clock = history_repos
    first = clock[0]
    plugins.replace_for_marketplace("history", [{"name": "imported", "version": "1"}])
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [{"name": "added", "version": "1"}])
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [{"name": "added", "version": "2"}])
    plugins.clear_for_marketplace("history")
    assert sorted(f["kind"] for f in history.list_since(first)) == ["new", "updates"]
    registry.unregister("history")
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM marketplace_plugin_history")).scalar_one() == 0
        assert conn.execute(sa.text("SELECT COUNT(*) FROM marketplace_plugin_version_events")).scalar_one() == 0
    registry.register(id="history", name="Replacement", url="https://example.invalid/replacement.git")
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [])
    clock[0] += timedelta(days=7)
    plugins.replace_for_marketplace("history", [{"name": "added", "version": "3"}])
    assert [(f["kind"], f["occurred_at"], f["marketplace_name"]) for f in history.list_since(first)] == [
        ("new", clock[0], "Replacement")
    ]


def test_history_owner_migration_preserves_dates_and_prunes_only_orphans(pg_engine):
    from alembic import command
    from tests.db_pg.test_alembic_roundtrip import _alembic_config

    engine = pg_engine
    cfg = _alembic_config(str(engine.url))
    command.upgrade(cfg, "0391_marketplace_history")
    observed = datetime(2026, 10, 1, tzinfo=UTC)
    with engine.begin() as conn:
        for mid in ("kept", "deleted"):
            conn.execute(
                sa.text(
                    "INSERT INTO marketplace_registry (id, name, url) VALUES (:mid, :mid, 'https://example.invalid/repo.git')"
                ),
                {"mid": mid},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO marketplace_plugin_history (marketplace_id, name, first_seen_at, version) VALUES (:mid, 'a', :observed, '1')"
                ),
                {"mid": mid, "observed": observed},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO marketplace_plugin_version_events (id, marketplace_id, name, occurred_at, version) VALUES (:mid, :mid, 'a', :observed, '2')"
                ),
                {"mid": mid, "observed": observed},
            )
        conn.execute(sa.text("DELETE FROM marketplace_registry WHERE id = 'deleted'"))
    command.upgrade(cfg, "heads")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT marketplace_id, first_seen_at FROM marketplace_plugin_history")).all() == [
            ("kept", observed)
        ]
        assert conn.execute(
            sa.text("SELECT marketplace_id, occurred_at FROM marketplace_plugin_version_events")
        ).all() == [("kept", observed)]
