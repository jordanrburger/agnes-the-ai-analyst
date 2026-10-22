from __future__ import annotations

import pytest
import sqlalchemy as sa


@pytest.fixture(params=["duckdb", "pg"])
def notif(request, tmp_path):
    if request.param == "duckdb":
        from src.db import _ensure_schema
        from src.duckdb_conn import _open_duckdb
        from src.repositories.notifications import PendingCodeRepository, TelegramRepository

        conn = _open_duckdb(str(tmp_path / "duck.duckdb"))
        _ensure_schema(conn)

        def add_user(user_id: str, active: bool = True) -> None:
            conn.execute(
                "INSERT INTO users (id, email, name, active) VALUES (?, ?, ?, ?)",
                [user_id, f"{user_id}@example.com", user_id, active],
            )

        yield TelegramRepository(conn), PendingCodeRepository(conn), add_user
        conn.close()
    else:
        engine = request.getfixturevalue("pg_engine_at_head")
        from src.repositories.notifications_pg import PendingCodePgRepository, TelegramPgRepository

        def add_user(user_id: str, active: bool = True) -> None:
            with engine.begin() as c:
                c.execute(
                    sa.text("INSERT INTO users (id, email, name, active) VALUES (:i, :e, :n, :a)"),
                    {"i": user_id, "e": f"{user_id}@example.com", "n": user_id, "a": active},
                )

        yield TelegramPgRepository(engine), PendingCodePgRepository(engine), add_user


def test_a_code_links_once_and_replaces_the_chats_previous_code(notif):
    links, codes, add_user = notif
    add_user("u1")
    assert codes.create_code("111111", 555, 600) is True
    assert codes.create_code("222222", 555, 600) is True
    assert codes.create_code("222222", 556, 600) is False

    assert links.link_with_code("u1", "111111", 600) == ("invalid", None)
    assert links.link_with_code("u1", "222222", 600) == ("linked", 555)
    assert links.link_with_code("u1", "222222", 600) == ("invalid", None)
    assert links.get_by_chat_id(555)["user_id"] == "u1"
    assert links.get_link("u1")["chat_id"] == 555


def test_an_expired_code_does_not_link(notif):
    links, codes, add_user = notif
    add_user("u1")
    codes.create_code("333333", 777, 600)
    assert links.link_with_code("u1", "333333", -1) == ("invalid", None)
    assert links.get_link("u1") is None


def test_a_chat_held_by_an_active_account_is_not_taken_over(notif):
    links, codes, add_user = notif
    add_user("owner")
    add_user("other")
    codes.create_code("444444", 888, 600)
    assert links.link_with_code("owner", "444444", 600) == ("linked", 888)

    codes.create_code("555555", 888, 600)
    assert links.link_with_code("other", "555555", 600) == ("taken", 888)
    assert links.get_by_chat_id(888)["user_id"] == "owner"
    assert links.get_link("other") is None

    links.unlink_user("owner")
    assert links.link_with_code("other", "555555", 600) == ("invalid", None)
    codes.create_code("565656", 888, 600)
    assert links.link_with_code("other", "565656", 600) == ("linked", 888)
    assert links.get_by_chat_id(888)["user_id"] == "other"


def test_a_deactivated_owner_does_not_keep_the_chat(notif):
    links, codes, add_user = notif
    add_user("gone", active=False)
    add_user("new")
    links.link_user("gone", 999)
    codes.create_code("666666", 999, 600)
    assert links.link_with_code("new", "666666", 600) == ("linked", 999)
    assert links.get_link("gone") is None


def test_link_user_keeps_one_account_per_chat(notif):
    links, _codes, _add_user = notif
    links.link_user("u1", 555)
    links.link_user("u2", 555)
    assert links.get_link("u1") is None
    assert links.get_by_chat_id(555)["user_id"] == "u2"
