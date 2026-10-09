from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.wallet.limits import ReservationSettings
from src.wallet.refusals import Refusal, WalletRefused
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000
SETTINGS = ReservationSettings(duplicate_window_s=600, max_purchase_atomic=10 * USD, reserved_lease_s=60)
CANCEL_SQL = "UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = 'u1' WHERE id = :id"


@pytest.fixture
def env(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository
    from src.repositories.jobs_pg import JobsPgRepository
    from src.repositories.wallet_pg import WalletPgRepository

    class Env:
        engine = pg_engine
        wallet_repo = WalletPgRepository(pg_engine)
        runs = AgentRunsPgRepository(pg_engine)
        chats = ChatSessionPgRepository(pg_engine)
        protocol = AgentJobProtocolPgRepository(pg_engine)
        jobs = JobsPgRepository(pg_engine)

    e = Env()
    e.wallet = e.wallet_repo.create_wallet(ADDR, "base-sepolia", ASSET)
    e.merchant, _ = e.wallet_repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a1")
    e.wallet_repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    return e


def _mandate(env, session_id=None):
    return env.wallet_repo.create_mandate(
        wallet_id=env.wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id=session_id,
        task="research",
        amount_atomic=10 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=NOW + timedelta(days=90),
    )


def _session(env, session_id, delegated_from=None):
    from app.chat.types import Surface

    env.chats.create_session(
        user_email="u1@example.com",
        surface=Surface.API,
        session_id=session_id,
        delegated_from=delegated_from,
        delegation_depth=1 if delegated_from else 0,
    )
    return session_id


def _run(env, run_id, session_id, *, trigger_kind="api", status="running"):
    env.runs.open_run(
        id=run_id,
        agent_id="a1",
        owner_user_id="u1",
        trigger_kind=trigger_kind,
        prompt="p",
        status=status,
        session_id=session_id,
    )
    return run_id


def _fields(session_id, key=None):
    return {
        "method": "GET",
        "url": "https://m.example/data",
        "request_sha256": key or uuid.uuid4().hex,
        "purpose": "test",
        "agent_id": "a1",
        "session_id": session_id,
        "turn_id": "turn_1" if session_id else None,
    }


def _reserve_args(env, mandate, session_id, key=None):
    key = key or uuid.uuid4().hex
    return {
        "wallet_id": env.wallet["id"],
        "mandate_id": mandate["id"],
        "merchant_id": env.merchant["id"],
        "funding_user_id": "u1",
        "idempotency_key": key,
        "amount": USD,
        "fields": _fields(session_id, key),
        "now": NOW,
        "settings": SETTINGS,
        "expected_mandate_revision": None,
    }


def _reserve(env, mandate, session_id):
    row, _ = env.wallet_repo.reserve_purchase(**_reserve_args(env, mandate, session_id))
    return row


def _sign(env, purchase):
    return env.wallet_repo.mark_signed(
        purchase["id"], ADDR, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, NOW + timedelta(minutes=5), now=NOW
    )


def _state(env, purchase_id):
    with env.engine.connect() as conn:
        return tuple(
            conn.execute(sa.text("SELECT state, refusal FROM wallet_purchases WHERE id = :i"), {"i": purchase_id}).one()
        )


def _cancelled_at(env, run_id):
    with env.engine.connect() as conn:
        return conn.execute(sa.text("SELECT cancel_requested_at FROM agent_runs WHERE id = :i"), {"i": run_id}).scalar()


def _wait_for_lock_waiter(engine, count: int = 1) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
                    " WHERE l.locktype IN ('transactionid', 'tuple') AND NOT l.granted"
                    " AND a.datname = current_database()"
                )
            ).scalar_one()
        if waiting >= count:
            return
        time.sleep(0.02)
    raise AssertionError("nothing ever waited on the row lock")


def _in_thread(call):
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["result"] = call()
        except WalletRefused as exc:
            out["result"] = exc.code
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def _cancel_is_blocked(env, run_id) -> bool:
    with env.engine.connect() as conn:
        tx = conn.begin()
        conn.execute(sa.text("SET LOCAL lock_timeout = '300ms'"))
        try:
            conn.execute(sa.text(CANCEL_SQL), {"id": run_id})
        except sa.exc.OperationalError:
            tx.rollback()
            return True
        tx.rollback()
        return False


def _hold_purchase_row(conn, purchase_id) -> None:
    conn.execute(sa.text("SELECT 1 FROM wallet_purchases WHERE id = :i FOR UPDATE"), {"i": purchase_id})


def test_signing_first_holds_the_uncancelled_run_until_it_commits(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    with env.engine.connect() as holder:
        tx = holder.begin()
        _hold_purchase_row(holder, purchase["id"])
        thread, out = _in_thread(lambda: _sign(env, purchase))
        _wait_for_lock_waiter(env.engine)
        assert _cancel_is_blocked(env, run)
        tx.commit()
    thread.join(30)
    assert out == {"result": True}
    assert _state(env, purchase["id"]) == ("signed", None)
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": run})
    assert _cancelled_at(env, run) is not None
    assert _state(env, purchase["id"]) == ("signed", None)


def test_cancel_first_makes_the_waiting_signature_release(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text(CANCEL_SQL), {"id": run})
        thread, out = _in_thread(lambda: _sign(env, purchase))
        _wait_for_lock_waiter(env.engine)
        tx.commit()
    thread.join(30)
    assert out == {"result": False}
    assert _state(env, purchase["id"]) == ("released", Refusal.run_cancelled.value)


def test_reserving_first_holds_the_uncancelled_run_until_it_commits(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    mandate = _mandate(env)
    inside, release = threading.Event(), threading.Event()
    real_checks = env.wallet_repo._limit_checks

    def paused_checks(*args, **kwargs):
        inside.set()
        assert release.wait(20)
        return real_checks(*args, **kwargs)

    env.wallet_repo._limit_checks = paused_checks
    thread, out = _in_thread(lambda: _reserve(env, mandate, session))
    assert inside.wait(20)
    assert _cancel_is_blocked(env, run)
    release.set()
    thread.join(30)
    assert out["result"]["state"] == "reserved"
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": run})
    assert _cancelled_at(env, run) is not None


def test_cancel_first_refuses_the_waiting_reservation(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    mandate = _mandate(env)
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text(CANCEL_SQL), {"id": run})
        thread, out = _in_thread(lambda: _reserve(env, mandate, session))
        _wait_for_lock_waiter(env.engine)
        tx.commit()
    thread.join(30)
    assert out == {"result": Refusal.run_cancelled}
    with env.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM wallet_purchases")).scalar_one() == 0


def test_a_shared_standing_mandate_fences_only_the_cancelled_run(env):
    mandate = _mandate(env)
    _run(env, "run_a", _session(env, "chat_a"))
    _run(env, "run_b", _session(env, "chat_b"))
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": "run_a"})
    with pytest.raises(WalletRefused) as refused:
        _reserve(env, mandate, "chat_a")
    assert refused.value.code is Refusal.run_cancelled
    other = _reserve(env, mandate, "chat_b")
    assert _sign(env, other) is True
    outside = _reserve(env, mandate, None)
    assert _sign(env, outside) is True


def test_a_cancelled_chat_run_in_the_same_session_is_ignored(env):
    session = _session(env, "chat_a")
    _run(env, "run_chat", session, trigger_kind="chat")
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": "run_chat"})
    purchase = _reserve(env, _mandate(env), session)
    assert _sign(env, purchase) is True


def test_a_delegate_inherits_its_parent_runs_fence(env):
    parent = _session(env, "chat_parent")
    child = _session(env, "chat_child", delegated_from=parent)
    _run(env, "run_parent", parent)
    _run(env, "run_child", child, trigger_kind="delegation")
    mandate = _mandate(env)
    purchase = _reserve(env, mandate, child)
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": "run_parent"})
    assert _sign(env, purchase) is False
    assert _state(env, purchase["id"]) == ("released", Refusal.run_cancelled.value)
    with pytest.raises(WalletRefused) as refused:
        _reserve(env, mandate, child)
    assert refused.value.code is Refusal.run_cancelled


def test_purging_a_live_runs_session_keeps_the_fence_and_stops_spending(env):
    session = _session(env, "chat_a")
    _run(env, "run_live", session)
    _run(env, "run_done", _session(env, "chat_done"), status="succeeded")
    purchase = _reserve(env, _mandate(env), session)
    env.runs.scrub_sessions(["chat_a", "chat_done"])
    live = env.runs.get("run_live")
    assert live["session_id"] == "chat_a"
    assert live["cancel_requested_at"] is not None
    assert live["cancel_requested_by"] == "system:session_purge"
    assert live["prompt"] == ""
    done = env.runs.get("run_done")
    assert done["session_id"] is None
    assert done["cancel_requested_at"] is None
    assert _sign(env, purchase) is False
    assert _state(env, purchase["id"]) == ("released", Refusal.run_cancelled.value)
    assert env.runs.close_run("run_live", "succeeded") is True
    closed = env.runs.get("run_live")
    assert (closed["status"], closed["error_code"]) == ("cancelled", "session_purged")


def _durable_run_on_session(env, session):
    job = env.protocol.create("agent_run", {"agent_id": "a1"}, run={**_run_spec("run_d")})
    claimed = env.jobs.claim_next(kinds=["agent_run"], worker_id="w1")
    assert claimed["id"] == job["id"]
    assert env.protocol.begin_dispatch(claimed["id"], claimed["lease_token"], session, "turn_d", "gw1") == 1
    return claimed


def _run_spec(run_id):
    return {"id": run_id, "agent_id": "a1", "owner_user_id": "u1", "trigger_kind": "api", "prompt": "p"}


def test_signing_and_a_durable_finalize_never_deadlock_signature_first(env):
    session = _session(env, "chat_a")
    claimed = _durable_run_on_session(env, session)
    purchase = _reserve(env, _mandate(env), session)
    with env.engine.connect() as holder:
        tx = holder.begin()
        _hold_purchase_row(holder, purchase["id"])
        sign_thread, sign_out = _in_thread(lambda: _sign(env, purchase))
        _wait_for_lock_waiter(env.engine)
        fin_thread, fin_out = _in_thread(lambda: env.protocol.finalize(claimed["id"], 1, "done"))
        _wait_for_lock_waiter(env.engine, 2)
        tx.commit()
    sign_thread.join(30)
    fin_thread.join(30)
    assert sign_out == {"result": True}
    assert fin_out == {"result": True}
    assert env.runs.get("run_d")["status"] == "succeeded"


def test_signing_and_a_cancel_holding_job_then_run_never_deadlock(env):
    session = _session(env, "chat_a")
    claimed = _durable_run_on_session(env, session)
    purchase = _reserve(env, _mandate(env), session)
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"agent-chat:{session}"})
        holder.execute(sa.text("SELECT 1 FROM jobs WHERE id = :j FOR UPDATE"), {"j": claimed["id"]})
        holder.execute(sa.text("SELECT 1 FROM agent_job_bindings WHERE job_id = :j FOR UPDATE"), {"j": claimed["id"]})
        holder.execute(sa.text(CANCEL_SQL), {"id": "run_d"})
        thread, out = _in_thread(lambda: _sign(env, purchase))
        _wait_for_lock_waiter(env.engine)
        tx.commit()
    thread.join(30)
    assert out == {"result": False}
    assert _state(env, purchase["id"]) == ("released", Refusal.run_cancelled.value)


def test_an_unfenced_signer_is_why_cancel_surfaces_ship_after_the_fence(env, monkeypatch):
    from src.repositories import wallet_pg

    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": run})
    monkeypatch.setattr(wallet_pg, "_run_fence", lambda conn, session_id: None)
    assert _sign(env, purchase) is True
    monkeypatch.undo()
    other = _mandate(env, session_id=session)
    with pytest.raises(WalletRefused):
        _reserve(env, other, session)


def test_a_teardown_that_finalizes_the_run_first_still_leaves_it_fenced(env):
    parent = _session(env, "chat_a")
    child = _session(env, "chat_child", delegated_from=parent)
    _run(env, "run_a", parent)
    _run(env, "run_child", child, trigger_kind="delegation")
    mandate = _mandate(env)
    own = _reserve(env, mandate, parent)
    assert env.runs.fence_sessions([parent]) == 1
    assert env.runs.close_run("run_a", "succeeded", summary="done") is True
    env.runs.scrub_sessions([parent])
    run = env.runs.get("run_a")
    assert (run["session_id"], run["status"], run["error_code"]) == ("chat_a", "cancelled", "session_purged")
    assert _sign(env, own) is False
    assert _state(env, own["id"]) == ("released", Refusal.run_cancelled.value)
    with pytest.raises(WalletRefused) as refused:
        _reserve(env, mandate, child)
    assert refused.value.code is Refusal.run_cancelled


def test_without_the_pre_teardown_fence_a_finalized_run_loses_its_fence(env):
    session = _session(env, "chat_a")
    _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    env.runs.close_run("run_a", "succeeded")
    env.runs.scrub_sessions([session])
    assert env.runs.get("run_a")["session_id"] is None
    assert _sign(env, purchase) is True


def test_fencing_a_user_stops_every_live_run_they_own_or_started(env):
    owned = _session(env, "chat_owned")
    started = _session(env, "chat_started")
    other = _session(env, "chat_other")
    _run(env, "run_owned", owned)
    env.runs.open_run(
        id="run_started",
        agent_id="a2",
        owner_user_id="u9",
        trigger_kind="api",
        prompt="p",
        status="running",
        session_id=started,
        triggered_by_user_id="u1",
    )
    env.runs.open_run(
        id="run_other",
        agent_id="a2",
        owner_user_id="u9",
        trigger_kind="api",
        prompt="p",
        status="running",
        session_id=other,
    )
    _run(env, "run_done", _session(env, "chat_done"), status="succeeded")
    pending = _reserve(env, _mandate(env), owned)
    assert env.runs.fence_sessions([], user_id="u1") == 2
    assert _sign(env, pending) is False
    assert _state(env, pending["id"]) == ("released", Refusal.run_cancelled.value)
    assert env.runs.get("run_other")["cancel_requested_at"] is None
    assert env.runs.get("run_done")["cancel_requested_at"] is None
    assert env.runs.get("run_started")["cancel_requested_by"] == "system:session_purge"


def test_a_deleted_persons_wallet_authority_is_revoked_before_the_delete(env, monkeypatch):
    from app.api.users import _disarm_wallet
    from src import db_pg

    monkeypatch.setenv("DATABASE_URL", str(env.engine.url))
    db_pg.dispose()
    session = _session(env, "chat_a")
    standing = _mandate(env)
    scoped = _mandate(env, session_id=session)
    pending = _reserve(env, scoped, session)
    try:
        _disarm_wallet("u1", "admin1")
    finally:
        db_pg.dispose()
    assert {env.wallet_repo.get_mandate(m["id"])["status"] for m in (standing, scoped)} == {"revoked"}
    allowance = env.wallet_repo.get_allowance("u1")
    assert allowance["frozen"] is True and allowance["frozen_reason"] == "the person was deleted"
    assert _sign(env, pending) is False
    assert _state(env, pending["id"])[0] == "released"
    with env.engine.connect() as conn:
        actions = sorted(
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT action FROM audit_log WHERE action IN ('wallet.mandate.revoke', 'wallet.allowance.freeze')"
                )
            ).all()
        )
    assert actions == ["wallet.allowance.freeze", "wallet.mandate.revoke", "wallet.mandate.revoke"]


def test_a_delegate_of_a_deleted_conversation_cannot_pay(env):
    parent = _session(env, "chat_parent")
    child = _session(env, "chat_child", delegated_from=parent)
    _run(env, "run_chat", parent, trigger_kind="chat")
    mandate = _mandate(env)
    pending = _reserve(env, mandate, child)
    with env.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :i"), {"i": parent})
    assert _sign(env, pending) is False
    assert _state(env, pending["id"]) == ("released", Refusal.run_cancelled.value)
    with pytest.raises(WalletRefused) as refused:
        _reserve(env, mandate, child)
    assert refused.value.code is Refusal.run_cancelled


def test_a_run_recorded_finished_without_verified_completion_is_fenced_once_cancelled(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    env.runs.close_run(run, "succeeded")
    decision = env.runs.request_cancel(run, "u1")
    assert decision["state"] == "requested"
    assert env.runs.get(run)["status"] == "succeeded"
    assert _sign(env, purchase) is False
    assert _state(env, purchase["id"]) == ("released", Refusal.run_cancelled.value)


def test_a_run_finished_on_verified_completion_refuses_the_cancel_and_keeps_paying(env):
    session = _session(env, "chat_a")
    run = _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    env.runs.close_run(run, "succeeded", completion_verified=True)
    assert env.runs.request_cancel(run, "u1")["state"] == "finished"
    assert _sign(env, purchase) is True


def test_a_cancelled_run_stops_sending_its_signed_purchase(env):
    session = _session(env, "chat_a")
    _run(env, "run_a", session)
    purchase = _reserve(env, _mandate(env), session)
    assert _sign(env, purchase) is True
    assert env.wallet_repo.send_authority_refusal(purchase["id"], NOW) is None
    with env.engine.begin() as conn:
        conn.execute(sa.text(CANCEL_SQL), {"id": "run_a"})
    assert env.wallet_repo.send_authority_refusal(purchase["id"], NOW) is Refusal.run_cancelled
    assert _state(env, purchase["id"]) == ("signed", None)


def test_a_delegate_whose_conversation_is_gone_stops_sending(env):
    parent = _session(env, "chat_parent")
    child = _session(env, "chat_child", delegated_from=parent)
    _run(env, "run_chat", parent, trigger_kind="chat")
    purchase = _reserve(env, _mandate(env), child)
    assert _sign(env, purchase) is True
    with env.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :i"), {"i": parent})
    assert env.wallet_repo.send_authority_refusal(purchase["id"], NOW) is Refusal.run_cancelled
    assert _state(env, purchase["id"]) == ("signed", None)


def test_a_turns_exposure_is_grouped_by_state_and_funding_user(env):
    session = _session(env, "chat_a")
    _run(env, "run_a", session)
    mandate = _mandate(env)
    signed = _reserve(env, mandate, session)
    assert _sign(env, signed) is True
    held = _reserve(env, mandate, session)
    rows = env.wallet_repo.turn_exposure(session, "turn_1")
    by_state = {r["state"]: r for r in rows}
    assert set(by_state) == {"signed", "reserved"}
    assert by_state["signed"]["count"] == 1 and by_state["signed"]["amount_atomic"] == int(signed["amount_atomic"])
    assert by_state["reserved"]["count"] == 1 and by_state["reserved"]["amount_atomic"] == int(held["amount_atomic"])
    assert {r["funding_user_id"] for r in rows} == {"u1"}
    assert env.wallet_repo.turn_exposure(session, "turn_other") == []
