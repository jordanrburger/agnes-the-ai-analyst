from __future__ import annotations

import threading
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.models.nav_pins import NAV_PIN_LIMIT
from src.repositories.nav_pins_pg import NavPinLimitReached, NavPinsPgRepository
from src.repositories.users_pg import UsersPgRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0631_data_app_agent_access"
_THIS = "0632_nav_pins"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _has_table(engine) -> bool:
    return "nav_pins" in sa.inspect(engine).get_table_names()


def _user(engine, user_id: str = "u1") -> None:
    UsersPgRepository(engine).create(id=user_id, email=f"{user_id}@test.local", name=user_id)


def test_migration_upgrades_and_downgrades(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert not _has_table(pg_engine)
    command.upgrade(cfg, _THIS)
    assert _has_table(pg_engine)
    command.downgrade(cfg, _PREV)
    assert not _has_table(pg_engine)


def test_pinning_twice_is_idempotent(pg_engine_at_head):
    _user(pg_engine_at_head)
    repo = NavPinsPgRepository(pg_engine_at_head)
    first, created = repo.add("u1", "app", "demo", None, limit=NAV_PIN_LIMIT)
    again, created_again = repo.add("u1", "app", "demo", None, limit=NAV_PIN_LIMIT)
    tab, tab_created = repo.add("u1", "app_tab", "demo", "spend", limit=NAV_PIN_LIMIT)
    assert (created, created_again, tab_created) == (True, False, True)
    assert again["id"] == first["id"] and tab["id"] != first["id"]
    assert [p["id"] for p in repo.list_for_user("u1")] == [first["id"], tab["id"]]


def test_the_limit_holds_under_two_threads(pg_engine_at_head):
    _user(pg_engine_at_head)
    repo = NavPinsPgRepository(pg_engine_at_head)
    barrier = threading.Barrier(2)
    refused: list[int] = []

    def pin_many(worker: int) -> None:
        barrier.wait()
        for n in range(NAV_PIN_LIMIT):
            try:
                repo.add("u1", "app_tab", "demo", f"w{worker}-{n}", limit=NAV_PIN_LIMIT)
            except NavPinLimitReached:
                refused.append(worker)

    threads = [threading.Thread(target=pin_many, args=(w,)) for w in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(repo.list_for_user("u1")) == NAV_PIN_LIMIT
    assert len(refused) == NAV_PIN_LIMIT


def test_a_kind_and_tab_mismatch_is_refused_by_the_table(pg_engine_at_head):
    _user(pg_engine_at_head)
    with pytest.raises(sa.exc.IntegrityError), pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO nav_pins (id, user_id, kind, app_slug, tab_id, position) "
                "VALUES ('x', 'u1', 'app', 'demo', 't', 0)"
            )
        )


def test_pins_go_with_their_user_and_with_their_app(pg_engine_at_head):
    _user(pg_engine_at_head, "u1")
    _user(pg_engine_at_head, "u2")
    repo = NavPinsPgRepository(pg_engine_at_head)
    repo.add("u1", "app", "demo", None, limit=NAV_PIN_LIMIT)
    repo.add("u2", "app", "demo", None, limit=NAV_PIN_LIMIT)
    repo.add("u2", "app", "other", None, limit=NAV_PIN_LIMIT)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
    assert repo.list_for_user("u1") == []
    assert repo.delete_for_app("demo") == 1
    assert [p["app_slug"] for p in repo.list_for_user("u2")] == ["other"]
