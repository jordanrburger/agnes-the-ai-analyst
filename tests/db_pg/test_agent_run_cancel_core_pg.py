from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY = "agent_response"
DURABLE = "agent_run"
WEBHOOK = {"destination_type": "webhook", "destination_id": "wh_a", "payload": {"event": "job.failed"}}


@pytest.fixture
def env(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository
    from src.repositories.jobs_pg import JobsPgRepository

    yield SimpleNamespace(
        engine=pg_engine,
        runs=AgentRunsPgRepository(pg_engine),
        protocol=AgentJobProtocolPgRepository(pg_engine),
        jobs=JobsPgRepository(pg_engine),
        chats=ChatSessionPgRepository(pg_engine),
    )
    db_pg.dispose()


def _spec(run_id="run_1", **extra):
    return {"id": run_id, "agent_id": "ag_1", "owner_user_id": "u_owner", "trigger_kind": "api", "prompt": "p", **extra}


def _chat(env, chat_id="chat_1"):
    from app.chat.types import Surface

    env.chats.create_session(user_email="owner@example.com", surface=Surface.API, session_id=chat_id)
    return chat_id


def _deliveries(sent):
    def deliveries_for(job, status):
        sent.append((job["id"], status))
        return [WEBHOOK]

    return deliveries_for


def _no_destinations(job, status):
    return []


def _legacy_job(env, run_id="run_1", *, mode="fresh", max_attempts=1, **payload):
    job = env.protocol.create(
        LEGACY, {"mode": mode, "agent_id": "ag_1", **payload}, run=_spec(run_id), bind=False, max_attempts=max_attempts
    )
    return job


def _claim(env, kind=LEGACY, lease_seconds=120):
    claimed = env.jobs.claim_next(kinds=[kind], worker_id="w1", lease_seconds=lease_seconds)
    assert claimed is not None
    return claimed


def _dispatched_legacy(env, run_id="run_1", chat_id="chat_1", turn_id="turn_1", **kw):
    job = _legacy_job(env, run_id, **kw)
    claimed = _claim(env)
    _chat(env, chat_id)
    assert env.runs.bind_dispatch(run_id, chat_id, turn_id, job_id=job["id"]) == "bound"
    assert env.runs.mark_running_by_job_id(job["id"])
    return claimed


def _assistant(env, chat_id, turn_id, content):
    from src.repositories.chat_messages_pg import ChatMessagePgRepository

    ChatMessagePgRepository(env.engine).append_message(
        session_id=chat_id, role="assistant", content=content, turn_id=turn_id
    )


def _row(env, table, key, value):
    with env.engine.connect() as conn:
        row = conn.execute(sa.text(f"SELECT * FROM {table} WHERE {key} = :v"), {"v": value}).mappings().first()
    return dict(row) if row else None


def _outbox(env, job_id):
    with env.engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text(
                    "SELECT destination_type, destination_id, event_id FROM agent_job_deliveries WHERE job_id = :j"
                ),
                {"j": job_id},
            ).mappings()
        ]


def _error_body(error):
    code, _, body = error.partition(": ")
    return code, json.loads(body)


def _flag(env, run_id, by="u_owner"):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = :b WHERE id = :i"),
            {"i": run_id, "b": by},
        )


def _durable_running(env, run_id="run_1", chat_id="chat_1", turn_id="turn_1"):
    _chat(env, chat_id)
    created = env.protocol.create(DURABLE, {"agent_id": "ag_1"}, run=_spec(run_id))
    claimed = _claim(env, DURABLE)
    assert claimed["id"] == created["id"]
    generation = env.protocol.begin_dispatch(claimed["id"], claimed["lease_token"], chat_id, turn_id, "gw1")
    assert generation == 1
    assert env.protocol.hand_off(claimed["id"], claimed["lease_token"], generation, "gw1", 120) is not None
    return claimed["id"], generation


def _wait_for_lock_waiter(engine) -> None:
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
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("nothing ever waited on the row lock")


def _in_thread(call):
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["result"] = call()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, out


def test_the_migration_adds_a_nullable_completion_column_the_repo_reads(env):
    from src.models.agents import AgentRun
    from src.repositories.agent_runs_pg import _COLS

    with env.engine.connect() as conn:
        nullable = conn.execute(
            sa.text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = 'agent_runs' AND column_name = 'completion_verified_at'"
            )
        ).scalar_one()
    assert nullable == "YES"
    assert "completion_verified_at" in _COLS
    assert "completion_verified_at" in AgentRun.__table__.columns
    env.runs.open_run(**_spec())
    assert env.runs.get("run_1")["completion_verified_at"] is None


def test_only_a_close_that_holds_verified_completion_records_it(env):
    env.runs.open_run(**_spec("run_v", status="running"))
    env.runs.open_run(**_spec("run_u", status="running"))
    assert env.runs.close_run("run_v", "succeeded", completion_verified=True)
    assert env.runs.close_run("run_u", "succeeded")
    assert env.runs.get("run_v")["completion_verified_at"] is not None
    assert env.runs.get("run_u")["completion_verified_at"] is None


def test_a_flagged_run_closed_on_verified_completion_is_confirmed_too(env):
    env.runs.open_run(**_spec(status="running"))
    _flag(env, "run_1")
    env.runs.close_run("run_1", "succeeded", completion_verified=True)
    row = env.runs.get("run_1")
    assert row["status"] == "cancelled"
    assert row["cancel_confirmed_at"] is not None


def test_a_missing_run_is_missing(env):
    assert env.runs.request_cancel("run_nope", "u_owner")["state"] == "missing"


def test_a_queued_undispatched_legacy_job_stops_at_once_and_notifies_in_the_same_transaction(env):
    sent: list = []
    job = _legacy_job(env)
    decision = env.runs.request_cancel("run_1", "u_owner", deliveries_for=_deliveries(sent))
    assert decision["state"] == "stopped"
    assert decision["dispatched"] is False and decision["confirmed"] is True
    job_row = env.jobs.get(job["id"])
    assert job_row["status"] == "failed"
    code, body = _error_body(job_row["error"])
    assert code == "run_cancelled" and body["code"] == "run_cancelled"
    assert body["partial_answer"] is None
    assert job_row["payload_json"]["result"] == {"partial_answer": None, "partial": True}
    run = env.runs.get("run_1")
    assert (run["status"], run["error_code"]) == ("cancelled", "cancelled_by_user")
    assert sent == [(job["id"], "failed")]
    assert [(r["destination_type"], r["destination_id"]) for r in _outbox(env, job["id"])] == [("webhook", "wh_a")]
    assert env.runs.bind_dispatch("run_1", "chat_x", "turn_x") == "cancelled"


def test_a_continue_job_is_only_requested(env):
    job = _legacy_job(env, mode="continue")
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    assert env.jobs.get(job["id"])["status"] == "queued"
    assert env.runs.get("run_1")["cancel_requested_at"] is not None


def test_a_claimed_and_dispatched_legacy_run_is_requested_and_never_confirmed(env):
    claimed = _dispatched_legacy(env)
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    assert (decision["session_id"], decision["turn_id"], decision["dispatched"]) == ("chat_1", "turn_1", True)
    assert decision["confirmed"] is False
    assert env.jobs.get(claimed["id"])["status"] == "running"


def test_a_job_that_finished_under_an_open_run_is_flagged_not_reported_finished(env):
    job = _legacy_job(env)
    env.jobs.cancel(job["id"], error="older replica")
    assert env.runs.get("run_1")["status"] == "queued"
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    assert env.runs.get("run_1")["cancel_requested_at"] is not None


def test_a_dispatched_waiting_run_closes_cancelled_but_stays_requested_even_with_a_terminal_job(env):
    claimed = _dispatched_legacy(env)
    env.jobs.complete(claimed["id"], "w1", claimed["lease_token"], {"answer": "?"})
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_runs SET status = 'needs_input' WHERE id = 'run_1'"))
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    run = env.runs.get("run_1")
    assert run["status"] == "cancelled"
    assert run["cancel_confirmed_at"] is None


def test_an_undispatched_waiting_run_stops_and_is_confirmed(env):
    env.runs.open_run(**_spec(status="needs_input"))
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "stopped"
    run = env.runs.get("run_1")
    assert run["status"] == "cancelled"
    assert run["cancel_confirmed_at"] is not None


def test_a_run_that_finished_on_verified_completion_refuses_the_cancel(env):
    env.runs.open_run(**_spec(status="running"))
    env.runs.close_run("run_1", "succeeded", completion_verified=True)
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "finished"
    assert decision["completion_verified"] is True
    assert env.runs.get("run_1")["cancel_requested_at"] is None


def test_a_run_recorded_finished_without_verified_completion_accepts_the_cancel_and_keeps_its_record(env):
    claimed = _dispatched_legacy(env)
    env.jobs.complete(claimed["id"], "w1", claimed["lease_token"], {"answer": "a"})
    env.runs.close_by_job_id(claimed["id"], "succeeded", summary="a")
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    assert decision["completion_verified"] is False
    run = env.runs.get("run_1")
    assert (run["status"], run["summary"]) == ("succeeded", "a")
    assert run["cancel_requested_at"] is not None
    assert env.jobs.get(claimed["id"])["status"] == "done"


def test_a_retry_before_confirmation_stays_requested_and_after_it_is_already_cancelled(env):
    claimed = _dispatched_legacy(env)
    env.jobs.complete(claimed["id"], "w1", claimed["lease_token"], {"answer": "a"})
    env.runs.close_by_job_id(claimed["id"], "succeeded")
    assert env.runs.request_cancel("run_1", "u_owner")["state"] == "requested"
    assert env.runs.request_cancel("run_1", "u_owner")["state"] == "requested"
    assert env.runs.confirm_cancel("run_1") is True
    again = env.runs.request_cancel("run_1", "u_owner")
    assert again["state"] == "already_cancelled"
    assert again["confirmed"] is True


def test_a_sync_run_with_no_job_before_its_bind_stops_and_its_bind_refuses(env):
    env.runs.open_run(**_spec())
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "stopped"
    assert env.runs.get("run_1")["status"] == "cancelled"
    assert env.runs.bind_dispatch("run_1", "chat_1", "turn_1") == "cancelled"


def test_a_sync_run_after_its_bind_is_only_requested(env):
    env.runs.open_run(**_spec(status="running"))
    _chat(env)
    assert env.runs.bind_dispatch("run_1", "chat_1", "turn_1") == "bound"
    decision = env.runs.request_cancel("run_1", "u_owner")
    assert decision["state"] == "requested"
    assert env.runs.get("run_1")["status"] == "running"


def test_a_sync_close_without_verified_completion_still_accepts_a_later_cancel(env):
    env.runs.open_run(**_spec(status="running"))
    env.runs.close_run("run_1", "succeeded", completion_verified=False)
    assert env.runs.request_cancel("run_1", "u_owner")["state"] == "requested"


def test_a_legacy_finalize_on_a_stale_lease_touches_nothing(env):
    claimed = _dispatched_legacy(env)
    outcome = env.runs.finalize_legacy_agent_job(claimed["id"], "not-the-lease", "done", result={"answer": "a"})
    assert outcome == {"outcome": "stale_lease"}
    assert env.jobs.get(claimed["id"])["status"] == "running"
    assert env.runs.get("run_1")["status"] == "running"


def test_a_legacy_failure_with_retries_left_requeues_and_leaves_the_run_open(env):
    claimed = _dispatched_legacy(env, max_attempts=3)
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"], claimed["lease_token"], "failed", error="boom", retry_in_seconds=30
    )
    assert outcome == {"outcome": "requeued"}
    assert env.jobs.get(claimed["id"])["status"] == "queued"
    assert env.runs.get("run_1")["status"] == "running"


def test_a_flagged_legacy_run_is_never_requeued(env):
    sent: list = []
    claimed = _dispatched_legacy(env, max_attempts=3)
    _flag(env, "run_1")
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"],
        claimed["lease_token"],
        "failed",
        error="boom",
        retry_in_seconds=30,
        deliveries_for=_deliveries(sent),
    )
    assert outcome["outcome"] == "finalized_cancelled"
    assert env.jobs.get(claimed["id"])["status"] == "failed"


def test_an_unflagged_legacy_finalize_closes_its_run_in_the_same_transaction(env):
    claimed = _dispatched_legacy(env)
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"],
        claimed["lease_token"],
        "done",
        result={"answer": "a"},
        run_terms=("succeeded", {"summary": "a", "session_id": "chat_1"}),
        completion_verified=True,
    )
    assert outcome == {"outcome": "finalized", "run_status": "succeeded"}
    job = env.jobs.get(claimed["id"])
    assert (job["status"], job["payload_json"]["result"]) == ("done", {"answer": "a"})
    run = env.runs.get("run_1")
    assert (run["status"], run["summary"]) == ("succeeded", "a")
    assert run["completion_verified_at"] is not None
    assert _outbox(env, claimed["id"]) == []
    assert env.runs.request_cancel("run_1", "u_owner")["state"] == "finished"


def test_an_unverified_legacy_finalize_lets_a_later_cancel_through(env):
    claimed = _dispatched_legacy(env)
    env.runs.finalize_legacy_agent_job(
        claimed["id"], claimed["lease_token"], "done", result={"answer": "a"}, run_terms=("succeeded", {})
    )
    assert env.runs.request_cancel("run_1", "u_owner")["state"] == "requested"


def test_a_non_cancelled_legacy_failure_stores_its_error_byte_for_byte(env):
    claimed = _dispatched_legacy(env)
    error = 'turn_failed: {"code": "engine_error", "message": "x", "session_id": "chat_1"}'
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"],
        claimed["lease_token"],
        "failed",
        error=error,
        run_terms=("failed", {"error_code": "engine_error"}),
    )
    assert outcome["outcome"] == "finalized"
    assert env.jobs.get(claimed["id"])["error"] == error
    assert env.runs.get("run_1")["status"] == "failed"


def test_cancellation_wins_a_legacy_finalize_with_the_partial_answer_and_the_previous_error(env):
    sent: list = []
    claimed = _dispatched_legacy(env)
    _flag(env, "run_1")
    previous = 'turn_failed: {"code": "engine_error", "message": "late"}'
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"],
        claimed["lease_token"],
        "failed",
        error=previous,
        answer="half an answer",
        run_terms=("failed", {"tokens_input": 7}),
        deliveries_for=_deliveries(sent),
    )
    assert outcome["outcome"] == "finalized_cancelled"
    job = env.jobs.get(claimed["id"])
    code, body = _error_body(job["error"])
    assert code == "run_cancelled"
    assert body["previous_error"] == previous
    assert body["partial_answer"] == "half an answer"
    assert job["payload_json"]["result"] == {"partial_answer": "half an answer", "partial": True}
    run = env.runs.get("run_1")
    assert (run["status"], run["tokens_input"]) == ("cancelled", 7)
    assert sent == [(claimed["id"], "failed")]
    assert len(_outbox(env, claimed["id"])) == 1


def test_a_cancelled_legacy_success_keeps_its_result_and_takes_the_answer_from_it(env):
    claimed = _dispatched_legacy(env)
    _flag(env, "run_1")
    env.runs.finalize_legacy_agent_job(
        claimed["id"], claimed["lease_token"], "done", result={"answer": "whole", "usage": {"input": 1}}
    )
    job = env.jobs.get(claimed["id"])
    assert job["status"] == "failed"
    assert job["payload_json"]["result"] == {
        "answer": "whole",
        "usage": {"input": 1},
        "partial_answer": "whole",
        "partial": True,
    }
    _, body = _error_body(job["error"])
    assert body["usage"] == {"input": 1}


def test_the_partial_answer_falls_back_to_the_turns_persisted_assistant_message(env):
    claimed = _dispatched_legacy(env)
    _assistant(env, "chat_1", "turn_1", "persisted so far")
    _flag(env, "run_1")
    env.runs.finalize_legacy_agent_job(claimed["id"], claimed["lease_token"], "failed", error="x")
    _, body = _error_body(env.jobs.get(claimed["id"])["error"])
    assert body["partial_answer"] == "persisted so far"


def test_a_cancelled_job_with_no_destinations_writes_no_outbox_rows(env):
    claimed = _dispatched_legacy(env)
    _flag(env, "run_1")
    outcome = env.runs.finalize_legacy_agent_job(
        claimed["id"], claimed["lease_token"], "failed", error="x", deliveries_for=_no_destinations
    )
    assert outcome["outcome"] == "finalized_cancelled"
    assert _outbox(env, claimed["id"]) == []


def test_a_purge_flag_normalises_to_session_purged(env):
    from src.repositories.agent_runs_pg import SESSION_PURGE_CANCELLER

    claimed = _dispatched_legacy(env)
    assert env.runs.fence_sessions(["chat_1"]) == 1
    env.runs.finalize_legacy_agent_job(claimed["id"], claimed["lease_token"], "done", result={"answer": "a"})
    code, body = _error_body(env.jobs.get(claimed["id"])["error"])
    assert (code, body["code"]) == ("session_purged", "session_purged")
    assert env.runs.get("run_1")["cancel_requested_by"] == SESSION_PURGE_CANCELLER
    assert env.runs.get("run_1")["error_code"] == "session_purged"


def test_a_purge_after_the_legacy_finalize_skips_the_finished_run(env):
    claimed = _dispatched_legacy(env)
    env.runs.finalize_legacy_agent_job(
        claimed["id"], claimed["lease_token"], "done", result={"answer": "a"}, run_terms=("succeeded", {})
    )
    assert env.runs.fence_sessions(["chat_1"]) == 0
    assert env.jobs.get(claimed["id"])["status"] == "done"
    assert env.runs.get("run_1")["status"] == "succeeded"


def test_a_purge_committed_while_the_legacy_finalize_waits_wins(env):
    claimed = _dispatched_legacy(env)
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(
            sa.text(
                "UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = 'system:session_purge' "
                "WHERE id = 'run_1'"
            )
        )
        thread, out = _in_thread(
            lambda: env.runs.finalize_legacy_agent_job(
                claimed["id"], claimed["lease_token"], "done", result={"answer": "a"}, run_terms=("succeeded", {})
            )
        )
        _wait_for_lock_waiter(env.engine)
        tx.commit()
    thread.join(30)
    assert out["result"]["outcome"] == "finalized_cancelled"
    assert env.runs.get("run_1")["status"] == "cancelled"


def test_a_legacy_finalize_that_holds_the_run_first_makes_the_purge_skip_it(env):
    claimed = _dispatched_legacy(env)
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text("SELECT 1 FROM agent_runs WHERE id = 'run_1' FOR UPDATE"))
        thread, out = _in_thread(lambda: env.runs.fence_sessions(["chat_1"]))
        _wait_for_lock_waiter(env.engine)
        holder.execute(sa.text("UPDATE agent_runs SET status = 'succeeded', finished_at = now() WHERE id = 'run_1'"))
        tx.commit()
    thread.join(30)
    assert out["result"] == 0
    assert env.runs.get("run_1")["cancel_requested_at"] is None
    assert env.jobs.get(claimed["id"])["status"] == "running"


def _reap_one(env, *, flag_by=None, run_terms_for=None):
    sent: list = []
    job = _legacy_job(env)
    claimed = _claim(env, lease_seconds=-5)
    _chat(env)
    env.runs.bind_dispatch("run_1", "chat_1", "turn_1", job_id=job["id"])
    env.runs.mark_running_by_job_id(job["id"])
    if flag_by is not None:
        _flag(env, "run_1", flag_by)
    from src.repositories.agent_runs_pg import close_reaped_runs

    reaped = env.jobs.reap_exhausted(
        on_reaped=lambda conn, rows: close_reaped_runs(
            conn, rows, run_terms_for=run_terms_for, deliveries_for=_deliveries(sent)
        )
    )
    return claimed, reaped, sent


def test_a_reap_after_the_flag_normalises_in_its_own_transaction_and_skips_the_notify(env):
    claimed, reaped, sent = _reap_one(env, flag_by="u_owner")
    assert [r["id"] for r in reaped] == [claimed["id"]]
    assert reaped[0]["cancel_won"] is True
    job = env.jobs.get(claimed["id"])
    code, body = _error_body(job["error"])
    assert code == "run_cancelled"
    assert body["previous_error"] == "lease expired after max attempts"
    assert env.runs.get("run_1")["status"] == "cancelled"
    assert sent == [(claimed["id"], "failed")]
    assert len(_outbox(env, claimed["id"])) == 1


def test_a_reap_of_an_unflagged_run_closes_it_failed_in_the_same_transaction(env):
    _, reaped, sent = _reap_one(
        env, run_terms_for=lambda row: ("failed", {"error_code": "job_failed", "error_message": row["error"]})
    )
    assert "cancel_won" not in reaped[0]
    assert reaped[0]["run_status"] == "failed"
    assert env.runs.get("run_1")["status"] == "failed"
    assert sent == []
    assert env.runs.fence_sessions(["chat_1"]) == 0


def test_a_purge_before_the_reap_is_normalised_as_session_purged(env):
    from src.repositories.agent_runs_pg import SESSION_PURGE_CANCELLER

    claimed, _, _ = _reap_one(env, flag_by=SESSION_PURGE_CANCELLER)
    code, _ = _error_body(env.jobs.get(claimed["id"])["error"])
    assert code == "session_purged"
    assert env.runs.get("run_1")["error_code"] == "session_purged"


def test_a_reap_whose_run_close_fails_still_reaps_and_hands_the_run_back(env):
    def boom(row):
        raise RuntimeError("terms unavailable")

    claimed, reaped, _ = _reap_one(env, run_terms_for=boom)
    assert reaped[0]["run_close_failed"] is True
    assert env.jobs.get(claimed["id"])["status"] == "failed"
    assert env.runs.get("run_1")["status"] == "running"


def test_a_purge_committed_while_the_reap_waits_is_seen_by_the_reap(env):
    from src.repositories.agent_runs_pg import close_reaped_runs

    job = _legacy_job(env)
    claimed = _claim(env, lease_seconds=-5)
    _chat(env)
    env.runs.bind_dispatch("run_1", "chat_1", "turn_1", job_id=job["id"])
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(
            sa.text(
                "UPDATE agent_runs SET cancel_requested_at = now(), cancel_requested_by = 'system:session_purge' "
                "WHERE id = 'run_1'"
            )
        )
        thread, out = _in_thread(
            lambda: env.jobs.reap_exhausted(on_reaped=lambda conn, rows: close_reaped_runs(conn, rows))
        )
        _wait_for_lock_waiter(env.engine)
        tx.commit()
    thread.join(30)
    assert out["result"][0]["cancel_won"] is True
    assert env.runs.get("run_1")["error_code"] == "session_purged"
    assert env.jobs.get(claimed["id"])["error"].startswith("session_purged: ")


def test_a_not_started_durable_run_stops_and_its_job_fails_with_the_cancellation(env):
    sent: list = []
    created = env.protocol.create(DURABLE, {"agent_id": "ag_1"}, run=_spec())
    decision = env.protocol.request_run_cancel(
        created["id"], "run_1", "u_owner", deliveries_for=lambda status: sent.append(status) or [WEBHOOK]
    )
    assert decision["state"] == "stopped" and decision["confirmed"] is True
    job = env.jobs.get(created["id"])
    assert job["status"] == "failed"
    assert job["error"].startswith("run_cancelled: ")
    assert env.protocol.get_binding(created["id"])["state"] == "terminal"
    assert env.runs.get("run_1")["status"] == "cancelled"
    assert sent == ["failed"]


def test_a_dispatched_durable_run_is_only_requested(env):
    job_id, _ = _durable_running(env)
    decision = env.protocol.request_run_cancel(job_id, "run_1", "u_owner")
    assert decision["state"] == "requested"
    assert env.jobs.get(job_id)["status"] == "running"
    assert env.protocol.get_binding(job_id)["state"] == "running"


def test_a_durable_finalize_after_the_flag_normalises_and_resolve_returns_the_normalised_decision(env):
    sent: list = []
    job_id, generation = _durable_running(env)
    env.protocol.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="so far")
    assert env.protocol.request_run_cancel(job_id, "run_1", "u_owner")["state"] == "requested"
    decision = env.protocol.resolve(job_id, deliveries_for=lambda status: sent.append(status) or [])
    assert decision["status"] == "failed"
    assert decision["error"].startswith("run_cancelled: ")
    _, body = _error_body(decision["error"])
    assert body["partial_answer"] == "so far"
    assert sent == ["failed"]
    assert env.runs.get("run_1")["status"] == "cancelled"


def test_a_durable_settlement_after_the_flag_keeps_the_result_as_partial(env):
    job_id, generation = _durable_running(env)
    _flag(env, "run_1")
    assert env.protocol.finalize(job_id, generation, "done", result={"answer": "x", "session_id": "chat_1"})
    job = env.jobs.get(job_id)
    assert job["status"] == "failed"
    assert job["payload_json"]["result"] == {
        "answer": "x",
        "session_id": "chat_1",
        "partial_answer": "x",
        "partial": True,
    }
    assert env.runs.get("run_1")["status"] == "cancelled"


def test_a_purge_after_the_durable_finalize_skips_the_finished_run(env):
    job_id, generation = _durable_running(env)
    assert env.protocol.finalize(job_id, generation, "done", result={"answer": "x"})
    assert env.runs.fence_sessions(["chat_1"]) == 0
    assert env.jobs.get(job_id)["status"] == "done"


def test_a_durable_settlement_from_an_answer_alone_leaves_completion_unverified(env):
    job_id, generation = _durable_running(env)
    env.protocol.record_final_answer("chat_1", "turn_1", job_id, generation, content="the answer")
    assert env.protocol.finalize(job_id, generation, "done", result={"answer": "the answer"})
    run = env.runs.get("run_1")
    assert (run["status"], run["completion_verified_at"]) == ("succeeded", None)
    decision = env.protocol.request_run_cancel(job_id, "run_1", "u_owner")
    assert decision["state"] == "requested"
    assert decision["completion_verified"] is False
    assert env.runs.get("run_1")["status"] == "succeeded"
    assert env.jobs.get(job_id)["status"] == "done"


def test_a_durable_settlement_on_the_runners_own_end_refuses_the_cancel(env):
    job_id, generation = _durable_running(env)
    assert env.protocol.finalize(
        job_id, generation, "done", result={"answer": "x"}, run_fields={"completion_verified": True}
    )
    assert env.protocol.request_run_cancel(job_id, "run_1", "u_owner")["state"] == "finished"


def test_the_sweep_claims_only_due_user_cancels_and_backs_off(env):
    from src.repositories.agent_runs_pg import SESSION_PURGE_CANCELLER

    _chat(env)
    for run_id, kind in (("run_user", "api"), ("run_purge", "api"), ("run_chat", "chat"), ("run_queued", "api")):
        env.runs.open_run(**_spec(run_id, trigger_kind=kind, status="running"))
    for run_id, turn in (("run_user", "t1"), ("run_purge", "t2"), ("run_chat", "t3")):
        env.runs.bind_dispatch(run_id, "chat_1", turn)
    _flag(env, "run_user")
    _flag(env, "run_purge", SESSION_PURGE_CANCELLER)
    _flag(env, "run_chat")
    _flag(env, "run_queued")
    now = datetime.now(UTC)
    first = env.runs.claim_unconfirmed_cancels(10, now=now)
    assert [(r["run_id"], r["attempts"]) for r in first] == [("run_user", 0)]
    assert env.runs.get("run_queued")["cancel_confirmed_at"] is not None
    assert env.runs.claim_unconfirmed_cancels(10, now=now + timedelta(seconds=10)) == []
    second = env.runs.claim_unconfirmed_cancels(10, now=now + timedelta(seconds=31))
    assert [(r["run_id"], r["attempts"]) for r in second] == [("run_user", 1)]
    assert env.runs.claim_unconfirmed_cancels(10, now=now + timedelta(seconds=31 + 59)) == []
    third = env.runs.claim_unconfirmed_cancels(10, now=now + timedelta(seconds=31 + 61))
    assert [(r["run_id"], r["attempts"]) for r in third] == [("run_user", 2)]


def test_the_sweep_skips_a_run_another_sweeper_holds(env):
    _chat(env)
    env.runs.open_run(**_spec(status="running"))
    env.runs.bind_dispatch("run_1", "chat_1", "turn_1")
    _flag(env, "run_1")
    with env.engine.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.text("SELECT 1 FROM agent_runs WHERE id = 'run_1' FOR UPDATE"))
        assert env.runs.claim_unconfirmed_cancels(10) == []
        tx.rollback()
    assert [r["run_id"] for r in env.runs.claim_unconfirmed_cancels(10)] == ["run_1"]


def test_the_session_and_turn_lookups_name_only_unconfirmed_agent_runs(env):
    _chat(env)
    env.runs.open_run(**_spec("run_a", status="running"))
    env.runs.open_run(**_spec("run_c", trigger_kind="chat", status="running"))
    env.runs.bind_dispatch("run_a", "chat_1", "turn_a")
    env.runs.bind_dispatch("run_c", "chat_1", "turn_c")
    assert env.runs.cancelled_run_for_session("chat_1") is None
    _flag(env, "run_c")
    assert env.runs.cancelled_run_for_session("chat_1") is None
    _flag(env, "run_a")
    assert env.runs.cancelled_run_for_session("chat_1") == "run_a"
    assert env.runs.cancelled_run_for_turn("chat_1", "turn_a") == "run_a"
    assert env.runs.cancelled_run_for_turn("chat_1", "turn_other") is None
    assert env.runs.cancel_requested("run_a") is True
    assert env.runs.confirm_cancels_for_session("chat_1") == 1
    assert env.runs.cancelled_run_for_session("chat_1") is None
    assert env.runs.get("run_c")["cancel_confirmed_at"] is None


def test_the_app_routes_a_cancel_by_the_runs_job_and_never_cancels_a_chat_turn(env, monkeypatch):
    from app.chat import agent_jobs, agent_run_cancel
    from app.chat.manager import set_current_chat_manager

    set_current_chat_manager(None)
    monkeypatch.setattr(agent_jobs, "deliveries_for", lambda job, status: [])
    released: list[str] = []
    monkeypatch.setattr(agent_jobs, "after_terminal", lambda job_id: released.append(job_id))
    created = env.protocol.create(DURABLE, {"agent_id": "ag_1"}, run=_spec("run_d"))
    assert agent_run_cancel.request_cancel("run_d", "u_owner")["state"] == "stopped"
    assert released == [created["id"]]
    _legacy_job(env, "run_l")
    assert agent_run_cancel.request_cancel("run_l", "u_owner")["state"] == "stopped"
    env.runs.open_run(**_spec("run_c", trigger_kind="chat", status="running"))
    assert agent_run_cancel.request_cancel("run_c", "u_owner")["state"] == "chat_run"
    assert env.runs.get("run_c")["cancel_requested_at"] is None
    assert agent_run_cancel.request_cancel("run_none", "u_owner")["state"] == "missing"
    job_id, _ = _durable_running(env, "run_r", "chat_r", "turn_r")
    decision = agent_run_cancel.request_cancel("run_r", "u_owner")
    assert decision["state"] == "requested"
    assert decision["signal"] == "not_running_here"
    assert env.jobs.get(job_id)["status"] == "running"


def test_a_held_unresolved_cancel_matches_only_its_identity_and_blocks_a_confirmation(env):
    _dispatched_legacy(env)
    env.runs.request_cancel("run_1", "u_owner")
    assert env.runs.hold_unresolved_cancel("run_1", "chat_1", "turn_other") is None
    assert env.runs.hold_unresolved_cancel("run_1", "chat_other", "turn_1") is None
    claim = env.runs.hold_unresolved_cancel("run_1", "chat_1", "turn_1")
    assert claim is not None
    confirmed: list[bool] = []
    worker = threading.Thread(target=lambda: confirmed.append(env.runs.confirm_cancel("run_1")))
    worker.start()
    time.sleep(0.3)
    assert confirmed == []
    claim.release()
    worker.join(timeout=10)
    assert confirmed == [True]
    assert env.runs.hold_unresolved_cancel("run_1", "chat_1", "turn_1") is None


def test_a_confirmation_that_cannot_get_the_row_in_time_fails_and_the_run_stays_requested(env, monkeypatch):
    from src.repositories import agent_runs_pg

    _dispatched_legacy(env)
    env.runs.request_cancel("run_1", "u_owner")
    claim = env.runs.hold_unresolved_cancel("run_1", "chat_1", "turn_1")
    assert claim is not None
    monkeypatch.setattr(agent_runs_pg, "cancel_lock_timeout_ms", lambda: 200)
    with pytest.raises(sa.exc.OperationalError):
        env.runs.confirm_cancel("run_1")
    claim.release()
    assert env.runs.get("run_1")["cancel_confirmed_at"] is None
    assert env.runs.confirm_cancel("run_1") is True
