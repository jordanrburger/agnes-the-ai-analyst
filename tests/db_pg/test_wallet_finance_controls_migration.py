from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
REVISION = "0193_wallet_finance_controls"
PREVIOUS = "0192_agent_artifacts_turn_id"

NEW_COLUMNS = {
    "wallets": {"status_changed_by", "status_changed_at", "status_reason", "scan_checked_at"},
    "wallet_allowances": {"frozen_by", "frozen_at", "frozen_reason"},
    "spending_mandates": {"revoked_at", "revoke_reason"},
    "merchants": {"status_changed_by", "status_changed_at"},
    "wallet_purchases": {"signed_at", "first_sent_at", "last_sent_at"},
    "wallet_chain_events": {"block_time"},
    "wallet_notices": {
        "acknowledged_by",
        "acknowledged_at",
        "resolved_by",
        "resolved_at",
        "resolution_note",
    },
}

NEW_INDEXES = {
    "wallet_purchases": {
        ("reserved_at", "id"),
        ("amount_atomic", "id"),
    },
    "wallet_journal": {("account", "occurred_at", "id")},
}


def _config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _columns(engine, table: str) -> dict[str, dict]:
    return {c["name"]: c for c in sa.inspect(engine).get_columns(table)}


def _index_columns(engine, table: str) -> set[tuple[str, ...]]:
    return {tuple(ix["column_names"]) for ix in sa.inspect(engine).get_indexes(table)}


def _insert_journal_row(conn, row_id: str, occurred_at: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, kind, occurred_at) "
            "VALUES (:id, 'g1', 'wallet:cash', 100, 'topup', :occurred_at)"
        ),
        {"id": row_id, "occurred_at": occurred_at},
    )


def test_upgrade_from_0187_adds_columns(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, PREVIOUS)
    command.upgrade(cfg, REVISION)

    for table, names in NEW_COLUMNS.items():
        columns = _columns(pg_engine, table)
        assert names <= set(columns), (table, names - set(columns))
        assert all(columns[name]["nullable"] for name in names), table
    for table, names in NEW_COLUMNS.items():
        assert not [
            fk
            for fk in sa.inspect(pg_engine).get_foreign_keys(table)
            if fk["constrained_columns"][0] in names
        ]

    journal = _columns(pg_engine, "wallet_journal")
    assert journal["recorded_at"]["nullable"] is False
    assert journal["time_basis"]["nullable"] is False

    settings = _columns(pg_engine, "wallet_notice_settings")
    assert set(settings) == {"user_id", "email_mode", "updated_at"}
    assert sa.inspect(pg_engine).get_pk_constraint("wallet_notice_settings")["constrained_columns"] == ["user_id"]

    for table, expected in NEW_INDEXES.items():
        assert expected <= _index_columns(pg_engine, table), table


def test_existing_journal_rows_backfilled_as_recorded(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, PREVIOUS)
    with pg_engine.begin() as conn:
        _insert_journal_row(conn, "j-old", "2026-01-02T03:04:05+00:00")

    command.upgrade(cfg, REVISION)

    with pg_engine.begin() as conn:
        row = conn.execute(
            sa.text("SELECT occurred_at, recorded_at, time_basis FROM wallet_journal WHERE id = 'j-old'")
        ).one()
        assert row.recorded_at == row.occurred_at
        assert row.time_basis == "recorded"

        conn.execute(
            sa.text(
                "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, kind, occurred_at) "
                "VALUES ('j-new', 'g2', 'wallet:cash', 5, 'topup', now())"
            )
        )
        fresh = conn.execute(sa.text("SELECT recorded_at, time_basis FROM wallet_journal WHERE id = 'j-new'")).one()
        assert fresh.recorded_at is not None
        assert fresh.time_basis == "recorded"

    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_journal SET time_basis = 'guessed' WHERE id = 'j-old'"))


def test_notice_settings_mode_check(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, REVISION)

    with pg_engine.begin() as conn:
        for user, mode in (("u-all", "all"), ("u-urgent", "urgent"), ("u-none", "none")):
            conn.execute(
                sa.text("INSERT INTO wallet_notice_settings (user_id, email_mode) VALUES (:u, :m)"),
                {"u": user, "m": mode},
            )
        stamped = conn.execute(
            sa.text("SELECT count(*) FROM wallet_notice_settings WHERE updated_at IS NOT NULL")
        ).scalar_one()
        assert stamped == 3

    with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO wallet_notice_settings (user_id, email_mode) VALUES ('u-x', 'daily')"))


def test_downgrade_round_trip(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, REVISION)
    command.downgrade(cfg, PREVIOUS)

    for table, names in NEW_COLUMNS.items():
        assert not names & set(_columns(pg_engine, table)), table
    assert not {"recorded_at", "time_basis"} & set(_columns(pg_engine, "wallet_journal"))
    assert "wallet_notice_settings" not in sa.inspect(pg_engine).get_table_names()
    assert ("account", "occurred_at", "id") not in _index_columns(pg_engine, "wallet_journal")

    command.upgrade(cfg, REVISION)
    assert NEW_COLUMNS["wallets"] <= set(_columns(pg_engine, "wallets"))


def test_revision_follows_its_predecessor():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_revision(REVISION).down_revision == PREVIOUS


def test_muted_kinds_migration_adds_empty_default_and_downgrades(pg_engine):
    from alembic import command

    cfg = _config(str(pg_engine.url))
    command.upgrade(cfg, "0200_client_sessions_identity_ix")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO wallet_notice_settings (user_id, email_mode) VALUES ('u1', 'all')"))
    command.upgrade(cfg, "0201_wallet_notice_muted_kinds")
    column = _columns(pg_engine, "wallet_notice_settings")["muted_kinds"]
    assert column["nullable"] is False
    with pg_engine.begin() as conn:
        assert conn.execute(sa.text("SELECT muted_kinds FROM wallet_notice_settings")).scalar() == []
    command.downgrade(cfg, "0200_client_sessions_identity_ix")
    assert "muted_kinds" not in _columns(pg_engine, "wallet_notice_settings")
