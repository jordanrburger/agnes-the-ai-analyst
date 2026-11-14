from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0568_directory_identity_sync"
_THIS = "0569_directory_source_kinds"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _count(engine, query: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(query)).scalar()


def test_hr_and_scim_sources_leave_on_a_downgrade_and_people_held_elsewhere_stay(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind, rank) "
                "VALUES ('hr-import', now(), 1, 0, 1, 'import', 1)"
            )
        )
        for pid, email in (("p-both", "ada@x.example"), ("p-hr-only", "bob@x.example")):
            conn.execute(
                sa.text("INSERT INTO directory_people (id, primary_email) VALUES (:p, :e)"), {"p": pid, "e": email}
            )
            conn.execute(
                sa.text("INSERT INTO directory_identities (person_id, kind, value) VALUES (:p, 'email', :e)"),
                {"p": pid, "e": email},
            )
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields) "
                "VALUES ('hr-import', 'p-both', 'ada@x.example', CAST(:f AS jsonb), ARRAY['title'])"
            ),
            {"f": '{"title": "Engineer"}'},
        )

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        for source, kind in (("workday", "hris:workday"), ("okta-scim", "scim")):
            conn.execute(
                sa.text(
                    "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind, rank) "
                    "VALUES (:s, now(), 0, 0, 0, :k, 0)"
                ),
                {"s": source, "k": kind},
            )
        for pid, email in (("p-both", "ada@x.example"), ("p-hr-only", "bob@x.example")):
            conn.execute(
                sa.text(
                    "INSERT INTO directory_source_rows "
                    "(source, person_id, email, fields, present_fields, external_ids, employment_status, start_date) "
                    "VALUES ('workday', :p, :e, CAST(:f AS jsonb), ARRAY['title'], CAST(:x AS jsonb), 'active', '2024-01-01')"
                ),
                {"p": pid, "e": email, "f": '{"title": "Principal"}', "x": '{"wid": "w1"}'},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO directory_identities (person_id, kind, value, source) VALUES (:p, 'workday', :v, 'workday')"
                ),
                {"p": pid, "v": "LL-" + pid},
            )
        conn.execute(
            sa.text(
                "INSERT INTO directory_scim_resources (source, scim_id, person_id, user_name) "
                "VALUES ('okta-scim', gen_random_uuid(), 'p-both', 'ada@x.example')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_events (source, body_sha256, event_name, outcome) "
                "VALUES ('workday', 'abc', 'ping', 'accepted')"
            )
        )
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT kind FROM org_sources WHERE source = 'okta-scim'")).scalar() == "scim"

    command.downgrade(cfg, _PREV)
    assert _count(pg_engine, "SELECT count(*) FROM org_sources WHERE source IN ('workday', 'okta-scim')") == 0
    assert _count(pg_engine, "SELECT count(*) FROM directory_people WHERE id = 'p-both'") == 1
    assert _count(pg_engine, "SELECT count(*) FROM directory_people WHERE id = 'p-hr-only'") == 0
    assert (
        _count(pg_engine, "SELECT count(*) FROM directory_identities WHERE kind IN ('workday', 'personio', 'scim')")
        == 0
    )
    assert _count(pg_engine, "SELECT count(*) FROM directory_source_rows WHERE source = 'hr-import'") == 1
    assert (
        _count(
            pg_engine, "SELECT count(*) FROM user_org_attributes WHERE email = 'ada@x.example' AND title = 'Engineer'"
        )
        == 1
    )
    assert _count(pg_engine, "SELECT count(*) FROM user_org_attributes WHERE email = 'bob@x.example'") == 0
    for table in ("directory_scim_resources", "directory_source_events"):
        with pg_engine.connect() as conn:
            assert conn.execute(sa.text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None
    with pg_engine.connect() as conn:
        columns = {
            r[0]
            for r in conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'directory_source_rows'")
            )
        }
    assert not columns & {"external_ids", "employment_status", "start_date", "end_date"}

    command.upgrade(cfg, _THIS)
    assert _count(pg_engine, "SELECT count(*) FROM directory_source_rows WHERE source = 'hr-import'") == 1
