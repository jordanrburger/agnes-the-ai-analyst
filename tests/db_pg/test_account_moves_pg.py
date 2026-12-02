from __future__ import annotations

import sqlalchemy as sa

from src.accounts.moves import move_all, move_ref, remaining, scan_unhandled_json
from src.accounts.references import REFS, Ref


def _seed_users(conn, *ids):
    for user_id in ids:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES (:u, :e)"),
            {"u": user_id, "e": f"{user_id}@example.com"},
        )


def _seed_groups(conn, *ids):
    for group_id in ids:
        conn.execute(sa.text("INSERT INTO user_groups (id, name) VALUES (:g, :g)"), {"g": group_id})


def _member(conn, user_id, group_id):
    conn.execute(
        sa.text("INSERT INTO user_group_members (user_id, group_id, source) VALUES (:u, :g, 'admin')"),
        {"u": user_id, "g": group_id},
    )


def test_move_ref_bulk_moves_all_rows(pg_engine_at_head):
    ref = Ref("user_group_members", "user_id", "user_id", "move")
    with pg_engine_at_head.begin() as conn:
        _seed_users(conn, "old", "new")
        _seed_groups(conn, "g1", "g2")
        _member(conn, "old", "g1")
        _member(conn, "old", "g2")
        result = move_ref(conn, ref, "old", "new")
        assert (result.before, result.moved, result.kept_conflict) == (2, 2, 0)
        left = conn.execute(sa.text("SELECT count(*) FROM user_group_members WHERE user_id = 'old'")).scalar()
        assert left == 0


def test_move_ref_conflicting_row_stays_and_is_counted(pg_engine_at_head):
    ref = Ref("user_group_members", "user_id", "user_id", "move")
    with pg_engine_at_head.begin() as conn:
        _seed_users(conn, "old", "new")
        _seed_groups(conn, "g1", "g2", "g3")
        _member(conn, "old", "g1")
        _member(conn, "old", "g2")
        _member(conn, "old", "g3")
        _member(conn, "new", "g1")
        conn.execute(
            sa.text(
                "ALTER TABLE user_group_members ADD CONSTRAINT moves_probe CHECK (user_id <> 'new' OR group_id <> 'g3')"
            )
        )
        result = move_ref(conn, ref, "old", "new")
        assert (result.before, result.moved, result.kept_conflict, result.kept_invalid) == (3, 1, 1, 1)
        stays = conn.execute(
            sa.text("SELECT count(*) FROM user_group_members WHERE user_id = 'old' AND group_id = 'g1'")
        ).scalar()
        assert stays == 1


def test_principal_ref_moves_only_user_principals(pg_engine_at_head):
    ref = Ref(
        "data_app_collaborators",
        "principal_id",
        "principal",
        "move",
        principal_type_column="principal_type",
        principal_user_value="user",
    )
    with pg_engine_at_head.begin() as conn:
        for principal_type in ("user", "group"):
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_collaborators (app_id, principal_type, principal_id, granted_by) "
                    "VALUES ('a1', :t, 'old', 'admin')"
                ),
                {"t": principal_type},
            )
        assert remaining(conn, [ref], "old") == {"data_app_collaborators.principal_id": 1}
        result = move_ref(conn, ref, "old", "new")
        assert (result.before, result.moved, result.kept_conflict) == (1, 1, 0)
        rows = dict(conn.execute(sa.text("SELECT principal_type, principal_id FROM data_app_collaborators")).all())
        assert rows == {"user": "new", "group": "old"}
        assert remaining(conn, [ref], "old") == {"data_app_collaborators.principal_id": 0}


def test_move_all_runs_a_handler_shared_by_columns_once(pg_engine_at_head):
    refs = [ref for ref in REFS if ref.table == "wallet_notices" and ref.kind == "handler"]
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_notices (id, dedupe_key, kind, recipients, payload, delivered_to) VALUES "
                "('n1', 'k1', 'wallet.topup', CAST('{\"user_id\": \"old\"}' AS jsonb), '{}', '[\"old\"]')"
            )
        )
        results = move_all(conn, refs, "old", "new")
        row = conn.execute(sa.text("SELECT recipients, delivered_to FROM wallet_notices")).one()
    assert len(refs) == 3
    assert [(result.before, result.moved) for result in results.values()] == [(1, 1)]
    assert (row.recipients, row.delivered_to) == ({"user_id": "new"}, ["new"])


def test_scan_unhandled_json_matches_literally_in_any_case(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("CREATE TEMP TABLE scan_probe (payload jsonb)"))
        conn.execute(
            sa.text(
                """INSERT INTO scan_probe VALUES ('{"who": "A_B@Example.com"}'), ('{"who": "axb@example.com"}'), """
                """('{"who": "100%@example.com"}')"""
            )
        )
        cols = [("scan_probe", "payload")]
        assert scan_unhandled_json(conn, ["a_b@example.com"], cols, set()) == {"scan_probe.payload": 1}
        assert scan_unhandled_json(conn, ["%@EXAMPLE.COM"], cols, set()) == {"scan_probe.payload": 1}
        assert scan_unhandled_json(conn, ["a_b@example.com"], cols, {"scan_probe"}) == {}
        assert scan_unhandled_json(conn, ["a_b@example.com"], cols, {"scan_probe.payload"}) == {}
