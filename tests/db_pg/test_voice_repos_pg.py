from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)


def _limits(**overrides):
    from src.repositories.voice_calls_pg import AdmissionLimits

    values = {
        "instance_max": 20,
        "agent_max": 10,
        "max_call_seconds": 1200,
        "agent_monthly_seconds": 36000,
        "user_daily_seconds": 3600,
    }
    values.update(overrides)
    return AdmissionLimits(**values)


def _run_threads(n, fn):
    barrier = threading.Barrier(n, timeout=30)
    results = [None] * n
    errors = []

    def work(i):
        try:
            barrier.wait()
            results[i] = fn(i)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    return results


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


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


@pytest.fixture
def voice_repo(engine):
    from src.repositories import voice_calls_repo

    return voice_calls_repo()


@pytest.fixture
def phones_repo(engine):
    from src.repositories import user_phone_numbers_repo

    return user_phone_numbers_repo()


@pytest.fixture
def bindings_repo(engine):
    from src.repositories.agent_prompt_bindings_pg import AgentPromptBindingsPgRepository

    return AgentPromptBindingsPgRepository(engine)


def _admit(repo, call_id, user, limits, agent="a1"):
    return repo.admit(
        call_id=call_id,
        agent_id=agent,
        caller_user_id=user,
        channel="browser",
        limits=limits,
        now=NOW,
        artifact=None,
        config_snapshot={},
    )


def _add_user(engine, user_id, *, active=True):
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, active) VALUES (:id, :e, :a)"),
            {"id": user_id, "e": f"{user_id}@example.com", "a": active},
        )


def test_admission_never_exceeds_agent_cap_under_concurrency(voice_repo):
    limits = _limits()
    results = _run_threads(20, lambda i: _admit(voice_repo, f"c{i}", f"u{i}", limits))
    assert sum(r.admitted for r in results) == 10
    assert {r.reason for r in results if not r.admitted} == {"agent_busy"}


def test_allowance_counts_consumed_and_running(voice_repo):
    limits = _limits(agent_monthly_seconds=36000)
    seeded = _admit(voice_repo, "seed", "u0", _limits(agent_monthly_seconds=10**9, user_daily_seconds=10**9))
    voice_repo.mark_connected("seed", now=NOW - timedelta(seconds=35400))
    voice_repo.to_terminal(seeded.row["id"], state="ended", reason="hangup", now=NOW, chat_session_id="s")
    assert voice_repo.get("seed")["consumed_seconds"] == 35400

    first = _admit(voice_repo, "c1", "u1", limits)
    assert first.admitted and first.allowance_seconds == 600
    second = _admit(voice_repo, "c2", "u2", limits)
    assert (second.admitted, second.reason) == (False, "allowance_too_small")
    voice_repo.to_terminal(first.row["id"], state="ended", reason="hangup", now=NOW, chat_session_id="s")
    assert _admit(voice_repo, "c3", "u2", limits).admitted


def test_one_call_per_user(voice_repo):
    limits = _limits()
    assert _admit(voice_repo, "c1", "u1", limits).admitted
    second = _admit(voice_repo, "c2", "u1", limits, agent="a2")
    assert (second.admitted, second.reason) == (False, "caller_busy")


def test_to_terminal_is_idempotent(voice_repo):
    cid = _admit(voice_repo, "c1", "u1", _limits()).row["id"]
    voice_repo.append_chunk(cid, 1, "caller", "hello")
    ended = voice_repo.to_terminal(cid, state="ended", reason="hangup", now=NOW, chat_session_id="s")
    assert ended is not None and ended["chat_session_id"] == "s"
    assert voice_repo.to_terminal(cid, state="failed", reason="gateway_lost", now=NOW, chat_session_id="s") is None
    assert voice_repo.get(cid)["state"] == "ended"


def test_stale_lease_token_cannot_renew(voice_repo):
    cid = _admit(voice_repo, "c1", "u1", _limits()).row["id"]
    t1 = voice_repo.acquire_lease(cid, "p1", 30)
    t2 = voice_repo.acquire_lease(cid, "p2", 30)
    assert t2 > t1
    assert not voice_repo.renew_lease(cid, t1, 30, provider_usage={}, estimated_cost_usd=0)
    assert voice_repo.renew_lease(cid, t2, 30, provider_usage={"in": 1}, estimated_cost_usd=0.5)


def test_enrolment_race_one_winner(phones_repo, engine):
    _add_user(engine, "u1")
    _add_user(engine, "u2")
    expires = NOW + timedelta(minutes=10)
    c1 = phones_repo.create_challenge(user_id="u1", e164="+420600000001", code_hash=_hash("123456"), expires_at=expires)
    c2 = phones_repo.create_challenge(user_id="u2", e164="+420600000001", code_hash=_hash("123456"), expires_at=expires)
    pairs = [(c1["id"], "u1"), (c2["id"], "u2")]
    results = _run_threads(2, lambda i: phones_repo.verify(pairs[i][0], pairs[i][1], _hash, "123456", NOW))
    assert sorted(r.value for r in results) == ["taken", "verified"]


def test_five_wrong_codes_burn_and_expiry(phones_repo, engine):
    _add_user(engine, "u1")
    expires = NOW + timedelta(minutes=10)
    ch = phones_repo.create_challenge(user_id="u1", e164="+420600000002", code_hash=_hash("123456"), expires_at=expires)
    assert [phones_repo.verify(ch["id"], "u1", _hash, "000000", NOW).value for _ in range(5)] == ["wrong_code"] * 5
    assert phones_repo.verify(ch["id"], "u1", _hash, "123456", NOW).value == "burned"
    late = phones_repo.create_challenge(
        user_id="u1", e164="+420600000002", code_hash=_hash("123456"), expires_at=NOW - timedelta(seconds=1)
    )
    assert phones_repo.verify(late["id"], "u1", _hash, "123456", NOW).value == "expired"


def test_deactivated_user_number_does_not_resolve(phones_repo, engine):
    _add_user(engine, "u1")
    ch = phones_repo.create_challenge(
        user_id="u1", e164="+420600000003", code_hash=_hash("1"), expires_at=NOW + timedelta(minutes=5)
    )
    assert phones_repo.verify(ch["id"], "u1", _hash, "1", NOW).value == "verified"
    assert phones_repo.lookup_active_user("+420600000003") == "u1"
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = false WHERE id = 'u1'"))
    assert phones_repo.lookup_active_user("+420600000003") is None


def test_bind_artifact_roundtrip(bindings_repo):
    bindings_repo.bind_artifact("ag1", artifact_id="art1", updated_by="u1")
    assert bindings_repo.get("ag1")["source_mode"] == "artifact"
    assert bindings_repo.get("ag1")["artifact_id"] == "art1"
    bindings_repo.unbind("ag1", updated_by="u1")
    assert bindings_repo.get("ag1")["artifact_id"] is None
