from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0588_agent_units_capabilities"
_THIS = "0589_directory_sync"

_SOURCE = (
    "INSERT INTO org_sources (source, generated_at, imported_at, imported_by, row_count, matched_count, "
    "unmatched_count{kind_column}) VALUES (:source, now(), now(), :by, 1, 1, 0{kind_value})"
)
_ATTRIBUTE = "INSERT INTO user_org_attributes (email, source, unit, title) VALUES (:email, :source, 'Finance', 'T')"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _sources(engine) -> dict[str, tuple[str, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT source, kind, imported_by FROM org_sources")).all()
    return {r[0]: (r[1], r[2]) for r in rows}


def _source_names(engine) -> set[str]:
    with engine.connect() as conn:
        return {r[0] for r in conn.execute(sa.text("SELECT source FROM org_sources")).all()}


def _attribute_sources(engine) -> dict[str, str]:
    with engine.connect() as conn:
        return dict(conn.execute(sa.text("SELECT email, source FROM user_org_attributes")).all())


def test_downgrade_then_upgrade_moves_admin_edits_back_and_leaves_a_real_import_alone(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_SOURCE.format(kind_column="", kind_value="")), {"source": "admin-edits", "by": "an-hr-export"}
        )
        conn.execute(sa.text(_ATTRIBUTE), {"email": "hr@example.com", "source": "admin-edits"})

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_SOURCE.format(kind_column=", kind", kind_value=", 'admin'")), {"source": "admin", "by": "adm1"}
        )
        conn.execute(sa.text(_ATTRIBUTE), {"email": "edit@example.com", "source": "admin"})

    command.downgrade(cfg, _PREV)
    assert "admin" not in _source_names(pg_engine)
    assert _attribute_sources(pg_engine)["edit@example.com"] == "admin-edits-2"

    command.upgrade(cfg, _THIS)
    sources = _sources(pg_engine)
    assert sources["admin"][0] == "admin"
    assert "admin-edits-2" not in sources
    assert sources["admin-edits"] == ("import", "an-hr-export")
    assert _attribute_sources(pg_engine) == {"hr@example.com": "admin-edits", "edit@example.com": "admin"}
    assert {name for name, (kind, _by) in sources.items() if kind == "import"} == {"admin-edits"}


def test_admin_edits_saved_under_an_earlier_revision_id_return_to_admin(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_SOURCE.format(kind_column="", kind_value="")),
            {"source": "admin-edits", "by": "migration:0577_directory_sync:downgrade"},
        )
        conn.execute(sa.text(_ATTRIBUTE), {"email": "edit@example.com", "source": "admin-edits"})

    command.upgrade(cfg, _THIS)
    assert set(_sources(pg_engine)) == {"admin"}
    assert _attribute_sources(pg_engine) == {"edit@example.com": "admin"}


def test_a_lone_downgrade_leaves_no_leftover_after_the_round_trip(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_SOURCE.format(kind_column=", kind", kind_value=", 'admin'")), {"source": "admin", "by": "adm1"}
        )
        conn.execute(sa.text(_ATTRIBUTE), {"email": "edit@example.com", "source": "admin"})
    command.downgrade(cfg, _PREV)
    command.upgrade(cfg, _THIS)
    assert set(_sources(pg_engine)) == {"admin"}
    assert _attribute_sources(pg_engine) == {"edit@example.com": "admin"}


def test_a_round_trip_keeps_pins_names_and_renamed_sources_and_drops_the_stash(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, "0593_directory_names")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(_SOURCE.format(kind_column=", kind", kind_value=", 'admin'")), {"source": "admin", "by": "adm1"}
        )
        conn.execute(
            sa.text(_SOURCE.format(kind_column=", kind", kind_value=", 'import'")),
            {"source": "import-admin", "by": "an-export"},
        )
        conn.execute(sa.text("UPDATE org_sources SET renamed_from = 'admin' WHERE source = 'import-admin'"))
        conn.execute(sa.text(_ATTRIBUTE), {"email": "edit@example.com", "source": "admin"})
        conn.execute(
            sa.text(
                "UPDATE user_org_attributes SET name = 'Edit Person', "
                'filled_from = \'{"title": "admin", "name": "admin"}\'::jsonb WHERE email = \'edit@example.com\''
            )
        )
        conn.execute(sa.text(_ATTRIBUTE), {"email": "hr@example.com", "source": "import-admin"})
        conn.execute(sa.text("UPDATE user_org_attributes SET name = 'Hr Person' WHERE email = 'hr@example.com'"))

    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is not None

    command.upgrade(cfg, "0593_directory_names")
    with pg_engine.connect() as conn:
        rows = {
            r[0]: (r[1], r[2])
            for r in conn.execute(sa.text("SELECT email, name, filled_from FROM user_org_attributes")).all()
        }
        renamed = conn.execute(sa.text("SELECT renamed_from FROM org_sources WHERE renamed_from IS NOT NULL")).all()
        stash = conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar()
    assert rows["edit@example.com"] == ("Edit Person", {"title": "admin", "name": "admin"})
    assert rows["hr@example.com"][0] == "Hr Person"
    assert renamed == [("admin",)]
    assert stash is None
