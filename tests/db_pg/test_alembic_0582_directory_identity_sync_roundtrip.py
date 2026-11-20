from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0607_directory_imports"
_THIS = "0608_directory_identity_sync"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _identities(engine):
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT person_id, kind, value FROM directory_identities WHERE kind <> 'email' ORDER BY kind, value"
            )
        ).all()


def test_existing_sync_rows_become_identities_and_a_downgrade_keeps_what_the_previous_wave_serves(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        for source in ("sync:entra", "sync:okta", "sync:google"):
            conn.execute(
                sa.text(
                    "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind) "
                    "VALUES (:s, now(), 1, 0, 1, 'sync')"
                ),
                {"s": source},
            )
        conn.execute(sa.text("INSERT INTO directory_people (id, primary_email) VALUES ('p1', 'ada@x.example')"))
        conn.execute(
            sa.text("INSERT INTO directory_identities (person_id, kind, value) VALUES ('p1', 'email', 'ada@x.example')")
        )
        for source, external in (
            ("sync:entra", "0f1e-oid"),
            ("sync:okta", "00uAda"),
            ("sync:google", "ada@x.example"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO directory_sync_rows (source, email, external_id, title, person_id) "
                    "VALUES (:s, 'ada@x.example', :e, 'Engineer', 'p1')"
                ),
                {"s": source, "e": external},
            )

    command.upgrade(cfg, _THIS)
    assert [(r[1], r[2]) for r in _identities(pg_engine)] == [("entra", "0f1e-oid"), ("okta", "00uAda")]
    with pg_engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT account_status, aliases FROM directory_sync_rows WHERE source = 'sync:entra'")
        ).one()
        assert (row[0], row[1]) == ("active", [])
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO directory_unmatched (id, source, external_id, email, reason) "
                "VALUES ('u1', 'sync:entra', 'oid2', 'ada@x.example', 'duplicate_email')"
            )
        )

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE directory_unmatched SET person_id = 'p1' WHERE id = 'u1'"))
        conn.execute(
            sa.text(
                "INSERT INTO directory_identities (person_id, kind, value, source) "
                "VALUES ('p1', 'alias', 'ada.old@x.example', 'admin'), ('p1', 'alias', 'ada.sync@x.example', 'sync:entra')"
            )
        )

    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_unmatched')")).scalar() is None
        assert conn.execute(sa.text("SELECT to_regclass('directory_photos')")).scalar() is None
        assert conn.execute(sa.text("SELECT key FROM directory_downgrade_stash WHERE field = 'unmatched'")).all() == [
            ("u1",)
        ]
        columns = {
            r[0]
            for r in conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'directory_sync_rows'")
            )
        }
        assert not columns & {"aliases", "account_status", "manager_external_id", "photo_etag"}
        assert conn.execute(sa.text("SELECT count(*) FROM directory_sync_rows")).scalar() == 3
    assert len(_identities(pg_engine)) == 4

    command.upgrade(cfg, _THIS)
    assert len(_identities(pg_engine)) == 4
    with pg_engine.connect() as conn:
        restored = conn.execute(
            sa.text("SELECT source, external_id, person_id, reason FROM directory_unmatched WHERE id = 'u1'")
        ).one()
        assert tuple(restored) == ("sync:entra", "oid2", "p1", "duplicate_email")
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
        assert conn.execute(sa.text("SELECT to_regclass('directory_photos')")).scalar() is not None


def test_a_rollback_below_the_directory_tables_keeps_the_aliases_an_admin_added(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO directory_people (id, primary_email) VALUES ('p1', 'ada@x.example')"))
        conn.execute(
            sa.text(
                "INSERT INTO directory_identities (person_id, kind, value, source) VALUES "
                "('p1', 'email', 'ada@x.example', NULL), ('p1', 'alias', 'ada.old@x.example', 'admin'), "
                "('p1', 'alias', 'ada.sync@x.example', 'sync:entra')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind) "
                "VALUES ('import', now(), 1, 1, 0, 'import')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO user_org_attributes (email, source, unit, manager_email, title) "
                "VALUES ('ada@x.example', 'import', 'Platform', NULL, 'Engineer')"
            )
        )

    command.downgrade(cfg, "0593_directory_names")
    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        person = conn.execute(sa.text("SELECT id FROM directory_people WHERE primary_email = 'ada@x.example'")).scalar()
        aliases = conn.execute(
            sa.text("SELECT value, source FROM directory_identities WHERE person_id = :p AND kind = 'alias'"),
            {"p": person},
        ).all()
        assert [tuple(a) for a in aliases] == [("ada.old@x.example", "admin")]
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
