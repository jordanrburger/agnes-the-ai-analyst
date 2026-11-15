from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0569_directory_identity_sync"
_THIS = "0570_directory_source_kinds"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _count(engine, query: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(query)).scalar()


def test_hr_and_scim_sources_leave_on_a_downgrade_and_come_back_whole_on_the_upgrade(pg_engine):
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
                "INSERT INTO directory_identities (person_id, kind, value, source) "
                "VALUES ('p-both', 'workday', 'LL-p-both', 'okta-scim')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_scim_resources (source, scim_id, person_id, user_name, external_id, meta_version) "
                "VALUES ('okta-scim', '6f1c2d3e-0000-4000-8000-000000000001', 'p-hr-only', 'bob@x.example', 'ext-9', 4)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_identities (person_id, kind, value, source) "
                "VALUES ('p-hr-only', 'scim', '6f1c2d3e-0000-4000-8000-000000000001', 'okta-scim'), "
                "('p-hr-only', 'employee_id', 'E-77', 'workday')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_unmatched (id, source, external_id, email, reason, person_id) "
                "VALUES ('um-1', 'workday', 'LL-ghost', 'ghost@x.example', 'no_email', 'p-hr-only')"
            )
        )
        conn.execute(
            sa.text("UPDATE org_sources SET webhook_id = 'wh-1', rank = 0, config_ref = 'cfg' WHERE source = 'workday'")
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
    with pg_engine.connect() as conn:
        sources = {
            r[0]: r[1:]
            for r in conn.execute(sa.text("SELECT source, kind, rank, webhook_id, config_ref FROM org_sources"))
        }
        assert sources["workday"] == ("hris:workday", 0, "wh-1", "cfg")
        assert sources["okta-scim"][0] == "scim"
        assert conn.execute(sa.text("SELECT primary_email FROM directory_people WHERE id = 'p-hr-only'")).scalar() == (
            "bob@x.example"
        )
        assert (
            conn.execute(
                sa.text("SELECT count(*) FROM directory_source_rows WHERE source = 'workday' AND person_id IS NOT NULL")
            ).scalar()
            == 2
        )
        scim = conn.execute(
            sa.text("SELECT scim_id::text, person_id, external_id, meta_version FROM directory_scim_resources")
        ).all()
        assert [tuple(r) for r in scim] == [("6f1c2d3e-0000-4000-8000-000000000001", "p-hr-only", "ext-9", 4)]
        identities = {
            (r[0], r[1], r[2], r[3])
            for r in conn.execute(
                sa.text("SELECT person_id, kind, value, source FROM directory_identities WHERE person_id = 'p-hr-only'")
            )
        }
        assert identities == {
            ("p-hr-only", "email", "bob@x.example", None),
            ("p-hr-only", "workday", "LL-p-hr-only", "workday"),
            ("p-hr-only", "scim", "6f1c2d3e-0000-4000-8000-000000000001", "okta-scim"),
            ("p-hr-only", "employee_id", "E-77", "workday"),
        }
        assert conn.execute(sa.text("SELECT person_id FROM directory_unmatched WHERE id = 'um-1'")).scalar() == (
            "p-hr-only"
        )
        assert (
            conn.execute(sa.text("SELECT count(*) FROM directory_source_events WHERE source = 'workday'")).scalar() == 1
        )
        assert conn.execute(
            sa.text("SELECT title FROM user_org_attributes WHERE email = 'ada@x.example'")
        ).scalar() == ("Principal")
        assert (
            conn.execute(sa.text("SELECT count(*) FROM user_org_attributes WHERE email = 'bob@x.example'")).scalar()
            == 1
        )
        both = conn.execute(
            sa.text(
                "SELECT source FROM directory_identities WHERE person_id = 'p-both' AND kind = 'workday' "
                "ORDER BY source"
            )
        ).all()
        assert [r[0] for r in both] == ["okta-scim", "workday"]
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None


def test_vendor_identities_are_unique_per_source_and_other_kinds_stay_global(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        for source in ("wd-a", "wd-b"):
            conn.execute(
                sa.text(
                    "INSERT INTO org_sources (source, generated_at, row_count, matched_count, unmatched_count, kind) "
                    "VALUES (:s, now(), 0, 0, 0, 'hris:workday')"
                ),
                {"s": source},
            )
        for pid in ("p1", "p2"):
            conn.execute(
                sa.text("INSERT INTO directory_people (id, primary_email) VALUES (:p, :e)"),
                {"p": pid, "e": pid + "@x.example"},
            )
        for pid, source in (("p1", "wd-a"), ("p2", "wd-b")):
            conn.execute(
                sa.text(
                    "INSERT INTO directory_identities (person_id, kind, value, source) "
                    "VALUES (:p, 'workday', '1001', :s)"
                ),
                {"p": pid, "s": source},
            )
        conn.execute(
            sa.text("INSERT INTO directory_identities (person_id, kind, value) VALUES ('p1', 'employee_id', 'E1')")
        )
    for person, kind, value, source in (
        ("p2", "workday", "1001", "wd-a"),
        ("p2", "employee_id", "E1", None),
        ("p2", "workday", "1002", None),
    ):
        with pg_engine.connect() as conn:
            try:
                conn.execute(
                    sa.text(
                        "INSERT INTO directory_identities (person_id, kind, value, source) VALUES (:p, :k, :v, :s)"
                    ),
                    {"p": person, "k": kind, "v": value, "s": source},
                )
            except sa.exc.IntegrityError:
                continue
        raise AssertionError((kind, value, source))
