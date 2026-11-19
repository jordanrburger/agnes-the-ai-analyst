from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0586_session_analysis_snapshots"
_BEFORE = "0593_directory_names"
_THIS = "0606_directory_source_rows"

_SOURCE = (
    "INSERT INTO org_sources (source, generated_at, imported_at, imported_by, row_count, matched_count, "
    "unmatched_count, kind) VALUES (:source, now(), now() - make_interval(hours => :age), :by, 1, 1, 0, :kind)"
)
_ATTRIBUTE = (
    "INSERT INTO user_org_attributes (email, source, unit, title, manager_email, name, filled_from) "
    "VALUES (:email, :source, :unit, :title, :manager, :name, CAST(:filled AS jsonb))"
)


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(engine) -> None:
    with engine.begin() as conn:
        for source, kind, age, by in (
            ("hr", "import", 48, "importer"),
            ("lms", "import", 1, "importer"),
            ("admin", "admin", 0, "adm1"),
            ("sync:okta", "sync", 0, None),
        ):
            conn.execute(sa.text(_SOURCE), {"source": source, "kind": kind, "age": age, "by": by})
        rows = (
            ("alice@example.com", "lms", "Sales", "Lms Title", "boss@example.com", "Alice", '{"manager_email": "sync:okta"}'),
            ("bob@example.com", "admin", "Ops", "Lead", None, None, None),
            ("carol@example.com", "hr", "Legal", "Pinned", None, "Carol", '{"title": "admin"}'),
            ("dave@example.com", "sync:okta", "Ops", "Sync Title", None, "Dave", None),
        )
        for email, source, unit, title, manager, name, filled in rows:
            conn.execute(
                sa.text(_ATTRIBUTE),
                {"email": email, "source": source, "unit": unit, "title": title, "manager": manager, "name": name, "filled": filled},
            )
        conn.execute(
            sa.text(
                "INSERT INTO directory_sync_rows (source, email, title) VALUES ('sync:okta', 'dave@example.com', 'Sync Title')"
            )
        )


def _migration():
    import importlib.util

    path = REPO_ROOT / "migrations" / "versions" / f"{_THIS}.py"
    spec = importlib.util.spec_from_file_location("migration_0567_directory_source_rows", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scalar(engine, sql: str):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql)).all()


def test_backfill_builds_source_rows_edits_and_ranks_and_a_round_trip_keeps_them(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _BEFORE)
    _seed(pg_engine)
    command.upgrade(cfg, _THIS)

    rows = {
        (r[0], r[1]): (r[2], r[3])
        for r in _scalar(
            pg_engine,
            "SELECT r.source, p.primary_email, r.present_fields, r.fields FROM directory_source_rows r "
            "JOIN directory_people p ON p.id = r.person_id",
        )
    }
    assert set(rows) == {("lms", "alice@example.com"), ("hr", "carol@example.com")}
    assert sorted(rows[("lms", "alice@example.com")][0]) == ["name", "title", "unit"]
    assert sorted(rows[("hr", "carol@example.com")][0]) == ["name", "unit"]
    edits = {
        (r[0], r[1]): r[2]
        for r in _scalar(
            pg_engine,
            "SELECT p.primary_email, e.field, e.value FROM directory_admin_edits e "
            "JOIN directory_people p ON p.id = e.person_id",
        )
    }
    assert set(edits) == {
        ("bob@example.com", "unit"),
        ("bob@example.com", "title"),
        ("carol@example.com", "title"),
    }
    assert edits[("carol@example.com", "title")] == "Pinned"
    assert dict(_scalar(pg_engine, "SELECT source, rank FROM org_sources WHERE kind = 'import'")) == {"lms": 1, "hr": 2}
    assert _scalar(pg_engine, "SELECT count(*) FROM directory_sync_rows WHERE person_id IS NULL") == [(0,)]

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE directory_admin_edits SET set_by = 'adm9', reason = 'moved' "
                "WHERE field = 'title' AND person_id = (SELECT id FROM directory_people WHERE primary_email = 'bob@example.com')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields) "
                "SELECT 'hr', id, primary_email, '{\"title\": \"Hr Title\"}'::jsonb, ARRAY['title'] "
                "FROM directory_people WHERE primary_email = 'alice@example.com'"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_people (id, primary_email) VALUES ('p-erin', 'erin@example.com');"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_admin_edits (person_id, field, value, set_by) "
                "VALUES ('p-erin', 'hidden', 'true'::jsonb, 'adm1')"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE directory_source_rows SET fields = fields || '{\"title\": \"Hr Title\", \"manager_email\": null}'::jsonb, "
                "present_fields = present_fields || ARRAY['title', 'manager_email'] "
                "WHERE source = 'hr' AND person_id = (SELECT id FROM directory_people WHERE primary_email = 'carol@example.com')"
            )
        )
        conn.execute(sa.text("UPDATE org_sources SET rank = 1 WHERE source = 'hr'"))
        conn.execute(sa.text("UPDATE org_sources SET rank = 2 WHERE source = 'lms'"))
        conn.execute(sa.text("UPDATE org_sources SET mass_removal_threshold = 7 WHERE source = 'hr'"))

    with pg_engine.begin() as conn:
        _migration()._rederive(
            conn, [r[0] for r in conn.execute(sa.text("SELECT lower(primary_email) FROM directory_people")).all()]
        )
    before = _scalar(pg_engine, "SELECT email, source, unit, title, filled_from FROM user_org_attributes ORDER BY email")
    person_ids = dict(_scalar(pg_engine, "SELECT primary_email, id FROM directory_people"))
    command.downgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE user_org_attributes SET title = 'Changed while rolled back' "
                "WHERE email IN ('alice@example.com', 'carol@example.com', 'bob@example.com')"
            )
        )
    command.upgrade(cfg, _THIS)

    assert _scalar(pg_engine, "SELECT email, source, unit, title, filled_from FROM user_org_attributes ORDER BY email") == [
        row for row in before if row[1] != "sync:okta"
    ]
    assert _scalar(pg_engine, "SELECT title FROM user_org_attributes WHERE email = 'alice@example.com'") == [("Hr Title",)]
    counts = {
        r[0]: tuple(r[1:])
        for r in _scalar(
            pg_engine,
            "SELECT o.source, o.row_count, o.matched_count, o.unmatched_count, "
            "(SELECT count(*) FROM directory_source_rows r WHERE r.source = o.source) "
            "FROM org_sources o WHERE o.kind = 'import'",
        )
    }
    assert counts == {"hr": (2, 0, 2, 2), "lms": (1, 0, 1, 1)}
    assert _scalar(
        pg_engine,
        "SELECT set_by, reason FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id "
        "WHERE p.primary_email = 'bob@example.com' AND e.field = 'title'",
    ) == [("adm9", "moved")]
    assert _scalar(
        pg_engine,
        "SELECT e.value FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id "
        "WHERE p.primary_email = 'erin@example.com' AND e.field = 'hidden'",
    ) == [(True,)]
    assert _scalar(
        pg_engine,
        "SELECT r.source FROM directory_source_rows r JOIN directory_people p ON p.id = r.person_id "
        "WHERE p.primary_email = 'alice@example.com' ORDER BY r.source",
    ) == [("hr",), ("lms",)]
    assert dict(_scalar(pg_engine, "SELECT source, rank FROM org_sources WHERE kind = 'import'")) == {"hr": 1, "lms": 2}
    assert _scalar(pg_engine, "SELECT mass_removal_threshold FROM org_sources WHERE source = 'hr'") == [(7,)]
    assert _scalar(pg_engine, "SELECT to_regclass('directory_downgrade_stash')") == [(None,)]
    assert dict(_scalar(pg_engine, "SELECT primary_email, id FROM directory_people")) == person_ids
    carol_row = _scalar(
        pg_engine,
        "SELECT r.fields ->> 'title', r.present_fields FROM directory_source_rows r "
        "JOIN directory_people p ON p.id = r.person_id WHERE p.primary_email = 'carol@example.com' AND r.source = 'hr'",
    )
    assert carol_row[0][0] == "Hr Title"
    assert sorted(carol_row[0][1]) == ["manager_email", "name", "title", "unit"]
    assert _scalar(
        pg_engine,
        "SELECT e.value FROM directory_admin_edits e JOIN directory_people p ON p.id = e.person_id "
        "WHERE p.primary_email = 'carol@example.com' AND e.field = 'title'",
    ) == [("Pinned",)]
