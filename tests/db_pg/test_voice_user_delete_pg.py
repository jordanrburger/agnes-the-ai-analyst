from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def engine(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories._pg_engine", lambda: pg_engine)
    return pg_engine


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _add_user(engine, user_id):
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, active) VALUES (:id, :e, TRUE)"),
            {"id": user_id, "e": f"{user_id}@example.com"},
        )


def _add_phone_call(engine, call_id, user_id, number):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO voice_calls (id, agent_id, caller_user_id, channel, caller_number, state, "
                "config_snapshot, consumed_seconds) "
                "VALUES (:id, 'agent1', :u, 'phone', :n, 'ended', '{}'::jsonb, 90)"
            ),
            {"id": call_id, "u": user_id, "n": number},
        )
        conn.execute(
            sa.text(
                "INSERT INTO voice_call_transcript_chunks (call_id, seq, speaker, text) "
                "VALUES (:id, 1, 'caller', 'Hi, this is me calling')"
            ),
            {"id": call_id},
        )


def _chunks(engine, call_id):
    with engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM voice_call_transcript_chunks WHERE call_id = :c"), {"c": call_id}
        ).scalar()


def _count(engine, table, user_id):
    with engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT count(*) FROM {table} WHERE user_id = :u"), {"u": user_id}).scalar()


def test_deleting_user_purges_phone_data_and_anonymises_calls(engine):
    from src.repositories import user_phone_numbers_repo, users_repo

    _add_user(engine, "gone")
    _add_user(engine, "kept")
    phones = user_phone_numbers_repo()
    for user, number in (("gone", "+420600000101"), ("kept", "+420600000102")):
        challenge = phones.create_challenge(
            user_id=user, e164=number, code_hash=_hash("123456"), expires_at=NOW + timedelta(minutes=5)
        )
        assert phones.verify(challenge["id"], user, _hash, "123456", NOW).value == "verified"
        phones.create_challenge(user_id=user, e164=number, code_hash="x", expires_at=NOW + timedelta(minutes=5))
    _add_phone_call(engine, "call-gone", "gone", "+420600000101")
    _add_phone_call(engine, "call-kept", "kept", "+420600000102")

    users_repo().delete("gone")

    assert _count(engine, "user_phone_numbers", "gone") == 0
    assert _count(engine, "phone_enrolment_challenges", "gone") == 0
    assert _count(engine, "user_phone_numbers", "kept") == 1
    assert _count(engine, "phone_enrolment_challenges", "kept") == 2
    with engine.connect() as conn:
        rows = {
            r.id: r
            for r in conn.execute(
                sa.text("SELECT id, caller_user_id, caller_number, consumed_seconds, agent_id FROM voice_calls")
            )
        }
    assert rows["call-gone"].caller_user_id is None
    assert rows["call-gone"].caller_number is None
    assert rows["call-gone"].consumed_seconds == 90
    assert rows["call-gone"].agent_id == "agent1"
    assert rows["call-kept"].caller_user_id == "kept"
    assert rows["call-kept"].caller_number == "+420600000102"
    assert _chunks(engine, "call-gone") == 0
    assert _chunks(engine, "call-kept") == 1


def test_phone_rows_cascade_on_raw_user_delete(engine):
    from src.repositories import user_phone_numbers_repo

    _add_user(engine, "raw")
    user_phone_numbers_repo().create_challenge(
        user_id="raw", e164="+420600000103", code_hash="x", expires_at=NOW + timedelta(days=1)
    )
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'raw'"))
    assert _count(engine, "phone_enrolment_challenges", "raw") == 0
