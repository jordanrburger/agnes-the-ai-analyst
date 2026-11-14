from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_HEAD = "0566_directory_names"
_BASE = "0559_issue_connector_filing"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _seed(conn) -> None:
    for uid in ("u_lena", "u_greta", "u_gone"):
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :i)"), {"i": uid, "e": f"{uid}@t"})
    for aid in ("a_lead", "a_child", "a_gone_owner"):
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:i, 'u_greta', :i, :i)"), {"i": aid}
        )
    conn.execute(
        sa.text(
            "UPDATE agents SET parent_agent_id = 'a_lead', unit_path = '[\"Sales\", \"EMEA\"]'::jsonb "
            "WHERE id = 'a_child'"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO agent_contacts (agent_id, user_id, added_by_user_id, is_backup, added_as_contact) VALUES "
            "('a_lead', 'u_lena', 'u_greta', true, false), ('a_lead', 'u_greta', 'u_greta', false, true)"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO job_descriptions (user_id, text, responsibilities, help_counts_hidden) VALUES "
            "('u_lena', 'Runs renewals', '[\"renewals\"]'::jsonb, true), ('u_gone', 'Leaves', '[]'::jsonb, false)"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO session_taxonomy_nodes (id, level, parent_id, name, status, created_at, updated_at) "
            "VALUES ('t1', 1, NULL, 'Renewals', 'active', now(), now())"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO capabilities (id, holder_kind, holder_id, name, topic_id, state, created_by_user_id) VALUES "
            "('cap1', 'person', 'u_lena', 'Renewals', 't1', 'declared', 'u_greta'), "
            "('cap_gone', 'person', 'u_gone', 'Leaving', NULL, 'declared', NULL)"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO capability_evidence (id, evidence_key, capability_id, holder_kind, holder_id, kind, ref, "
            "receiver_user_id, receiver_confirmed_at, occurred_at) VALUES "
            "('ev1', 'k1', 'cap1', 'person', 'u_lena', 'help_recorded', 'r1', 'u_greta', now(), now()), "
            "('ev_gone', 'k2', 'cap1', 'person', 'u_lena', 'help_recorded', 'r2', 'u_gone', now(), now())"
        )
    )
    conn.execute(
        sa.text("INSERT INTO agent_units (id, lead_agent_id, name) VALUES ('unit1', 'a_lead', 'Renewal crew')")
    )
    conn.execute(
        sa.text(
            "INSERT INTO help_records (id, helper_user_id, helped_user_id, agent_id, what, capability_id) VALUES "
            "('h1', 'u_lena', 'u_greta', 'a_lead', 'Fixed a deck', 'cap1'), "
            "('h_gone', 'u_gone', 'u_greta', 'a_lead', 'Old help', NULL)"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO capability_evidence_asks (id, evidence_key, receiver_user_id, holder_kind, holder_id, kind, "
            "ref, occurred_at) VALUES ('ask1', 'ak1', 'u_greta', 'person', 'u_lena', 'help_recorded', 'r1', now()), "
            "('ask_gone', 'ak2', 'u_gone', 'person', 'u_lena', 'help_recorded', 'r3', now())"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO directory_corrections (id, reporter_user_id, about_email, field, proposed, state) VALUES "
            "('corr_name', 'u_lena', 'x@t', 'name', 'Xavier', 'applied'), "
            "('corr_unit', 'u_lena', 'x@t', 'unit', 'Sales', 'open'), "
            "('corr_gone', 'u_gone', 'x@t', 'title', 'CEO', 'open')"
        )
    )


def _snapshot(conn) -> dict[str, object]:
    def rows(sql: str):
        return [tuple(r) for r in conn.execute(sa.text(sql)).all()]

    return {
        "job_descriptions": rows(
            "SELECT user_id, text, responsibilities, help_counts_hidden FROM job_descriptions ORDER BY user_id"
        ),
        "help_records": rows(
            "SELECT id, helper_user_id, helped_user_id, agent_id, what, capability_id FROM help_records ORDER BY id"
        ),
        "corrections": rows(
            "SELECT id, reporter_user_id, field, proposed, state FROM directory_corrections ORDER BY id"
        ),
        "placement": rows("SELECT id, parent_agent_id, unit_path FROM agents ORDER BY id"),
        "contacts": rows(
            "SELECT agent_id, user_id, is_backup, added_as_contact FROM agent_contacts ORDER BY agent_id, user_id"
        ),
        "units": rows("SELECT id, lead_agent_id, name FROM agent_units ORDER BY id"),
        "capabilities": rows("SELECT id, holder_id, name, topic_id, created_by_user_id FROM capabilities ORDER BY id"),
        "evidence": rows("SELECT id, capability_id, receiver_user_id FROM capability_evidence ORDER BY id"),
        "asks": rows("SELECT id, receiver_user_id FROM capability_evidence_asks ORDER BY id"),
    }


def test_a_rollback_to_main_keeps_people_data_and_the_upgrade_restores_it_with_ids(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _HEAD)
    with pg_engine.begin() as conn:
        _seed(conn)
    with pg_engine.connect() as conn:
        before = _snapshot(conn)

    command.downgrade(cfg, _BASE)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('help_records')")).scalar() is None
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is not None

    command.upgrade(cfg, _HEAD)
    with pg_engine.connect() as conn:
        after = _snapshot(conn)
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
    assert after == before


def test_rows_of_users_deleted_while_rolled_back_are_skipped_and_the_upgrade_still_runs(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _HEAD)
    with pg_engine.begin() as conn:
        _seed(conn)
    command.downgrade(cfg, _BASE)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u_gone'"))
        conn.execute(sa.text("DELETE FROM agents WHERE id = 'a_child'"))

    command.upgrade(cfg, _HEAD)
    with pg_engine.connect() as conn:
        after = _snapshot(conn)
        assert conn.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar() is None
    assert [r[0] for r in after["job_descriptions"]] == ["u_lena"]
    assert [r[0] for r in after["help_records"]] == ["h1"]
    assert [r[0] for r in after["corrections"]] == ["corr_name", "corr_unit"]
    assert [r[0] for r in after["capabilities"]] == ["cap1"]
    assert [r[0] for r in after["evidence"]] == ["ev1"]
    assert [r[0] for r in after["asks"]] == ["ask1"]
    assert [r[0] for r in after["units"]] == ["unit1"]
    assert {r[0] for r in after["placement"]} == {"a_lead", "a_gone_owner"}
