from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0724_brief_document_subject"
_THIS = "0725_home_pin_app_numbers"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _exists(engine, table: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar())


def _insert_pin(conn, pin_id: str, kind: str):
    conn.execute(
        sa.text(
            "INSERT INTO home_pins (id, user_id, artifact_id, query_name, position, kind) "
            "VALUES (:id, 'u1', 'finance', :id, 0, :k)"
        ),
        {"id": pin_id, "k": kind},
    )


def test_an_app_pin_and_its_stored_value_exist_after_the_upgrade_and_go_with_the_downgrade(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert not _exists(pg_engine, "home_pin_values")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'u1@x.example')"))
        _insert_pin(conn, "kept", "metric")
    try:
        with pg_engine.begin() as conn:
            _insert_pin(conn, "refused", "app")
        refused = False
    except sa.exc.IntegrityError:
        refused = True
    assert refused

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _insert_pin(conn, "numbers", "app")
        conn.execute(
            sa.text(
                "INSERT INTO home_pin_values (pin_id, value, previous, period, unit, fetched_at, attempted_at) "
                "VALUES ('numbers', 5.5, 4.5, '202611', 'CZK', now(), now())"
            )
        )
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM home_pins WHERE id = 'numbers'"))
        assert conn.execute(sa.text("SELECT count(*) FROM home_pin_values")).scalar() == 0
        _insert_pin(conn, "again", "app")

    command.downgrade(cfg, _PREV)
    assert not _exists(pg_engine, "home_pin_values")
    with pg_engine.connect() as conn:
        kinds = {r[0] for r in conn.execute(sa.text("SELECT kind FROM home_pins"))}
    assert kinds == {"metric"}


def test_an_older_table_without_the_new_columns_gets_them_on_the_upgrade(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE home_pins DROP CONSTRAINT ck_home_pins_kind"))
        conn.execute(
            sa.text(
                "ALTER TABLE home_pins ADD CONSTRAINT ck_home_pins_kind "
                "CHECK (kind IN ('artifact', 'usage', 'metric', 'app'))"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TABLE home_pin_values (pin_id varchar PRIMARY KEY REFERENCES home_pins(id) ON DELETE CASCADE, "
                "value double precision, previous double precision, period varchar, target double precision, "
                "unit varchar, fetched_at timestamptz, attempted_at timestamptz NOT NULL, last_error varchar)"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        columns = {
            row[0]
            for row in conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'home_pin_values'")
            )
        }
    assert {"app_id", "source"} <= columns
