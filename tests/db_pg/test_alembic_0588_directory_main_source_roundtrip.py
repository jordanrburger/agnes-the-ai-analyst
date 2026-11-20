from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0616_directory_changes"
_THIS = "0617_directory_main_source"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _scalar(engine, query: str):
    with engine.connect() as conn:
        return conn.execute(sa.text(query)).scalar()


def _columns(engine, table: str) -> set[str]:
    with engine.connect() as conn:
        return {
            r[0]
            for r in conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": table}
            )
        }


def _refused(engine, statement: str) -> bool:
    with engine.connect() as conn:
        try:
            conn.execute(sa.text(statement))
        except sa.exc.IntegrityError:
            return True
    return False


def test_main_source_held_fields_removed_rows_and_admin_holds_leave_on_a_downgrade_and_come_back_on_the_upgrade(
    pg_engine,
):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        for source, kind, rank in (
            ("hr", "import", 1),
            ("lms", "import", 2),
            ("sync:okta", "sync", None),
            ("sync:entra", "sync", None),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind, rank) "
                    "VALUES (:s, now(), 0, 0, 0, :k, :r)"
                ),
                {"s": source, "k": kind, "r": rank},
            )
        conn.execute(sa.text("INSERT INTO directory_people (id, primary_email) VALUES ('p1', 'ada@x.example')"))
        conn.execute(
            sa.text("INSERT INTO directory_identities (person_id, kind, value) VALUES ('p1', 'email', 'ada@x.example')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields) "
                "VALUES ('hr', 'p1', 'ada@x.example', CAST(:f AS jsonb), ARRAY['title'])"
            ),
            {"f": '{"title": "Engineer"}'},
        )

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields, removed_at) "
                "VALUES ('lms', 'p1', 'ada@x.example', '{}'::jsonb, ARRAY['title'], now())"
            )
        )
        conn.execute(sa.text("UPDATE org_sources SET removed_at = now(), rank = NULL WHERE source = 'lms'"))
    with pg_engine.connect() as conn:
        ranks = {r[0]: r[1] for r in conn.execute(sa.text("SELECT source, rank FROM org_sources WHERE kind = 'sync'"))}
    assert ranks == {"sync:entra": 1, "sync:okta": 2}

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE org_sources SET main = true, held_empty = '{title}' WHERE source = 'hr'"))
        conn.execute(sa.text("UPDATE directory_source_rows SET removed_at = now() WHERE person_id = 'p1'"))
        conn.execute(
            sa.text(
                "INSERT INTO directory_admin_edits (person_id, field, value) "
                "VALUES ('p1', 'included', CAST(:v AS jsonb))"
            ),
            {"v": '{"left_at": null}'},
        )
        conn.execute(sa.text("UPDATE org_sources SET rank = 1 WHERE source = 'sync:okta'"))
        conn.execute(sa.text("UPDATE org_sources SET rank = 2 WHERE source = 'sync:entra'"))

    assert _refused(pg_engine, "UPDATE org_sources SET main = true WHERE source = 'lms'")
    assert _refused(pg_engine, "UPDATE org_sources SET held_empty = '{salary}' WHERE source = 'lms'")
    assert _refused(pg_engine, "UPDATE org_sources SET main = true WHERE source = 'sync:okta'")

    command.downgrade(cfg, _PREV)
    assert "main" not in _columns(pg_engine, "org_sources")
    assert "held_empty" not in _columns(pg_engine, "org_sources")
    assert "removed_at" not in _columns(pg_engine, "directory_source_rows")
    assert _scalar(pg_engine, "SELECT count(*) FROM directory_admin_edits WHERE person_id = 'p1'") == 0
    assert _scalar(pg_engine, "SELECT count(*) FROM directory_source_rows WHERE person_id = 'p1'") == 0
    assert _scalar(pg_engine, "SELECT count(*) FROM org_sources WHERE kind = 'sync' AND rank IS NOT NULL") == 0

    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        hr = conn.execute(sa.text("SELECT main, held_empty FROM org_sources WHERE source = 'hr'")).one()
    assert hr.main is True
    assert list(hr.held_empty) == ["title"]
    assert (
        _scalar(
            pg_engine,
            "SELECT removed_at IS NOT NULL FROM directory_source_rows WHERE source = 'hr' AND person_id = 'p1'",
        )
        is True
    )
    with pg_engine.connect() as conn:
        value = conn.execute(
            sa.text("SELECT value FROM directory_admin_edits WHERE person_id = 'p1' AND field = 'included'")
        ).scalar()
    assert value == {"left_at": None}
    assert _scalar(pg_engine, "SELECT rank FROM org_sources WHERE source = 'sync:okta'") == 1
    assert _scalar(pg_engine, "SELECT removed_at IS NOT NULL FROM org_sources WHERE source = 'lms'") is True
    assert _scalar(pg_engine, "SELECT count(*) FROM directory_source_rows WHERE source = 'lms'") == 1
    assert _scalar(pg_engine, "SELECT to_regclass('directory_downgrade_stash')") is None
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO directory_admin_edits (person_id, field, value) VALUES ('p1', 'salary', '1')")
            )


def test_a_downgrade_on_an_empty_database_leaves_no_stash_table_behind(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    assert _scalar(pg_engine, "SELECT to_regclass('directory_downgrade_stash')") is None
