from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def env(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories.agent_runs_pg import AgentRunsPgRepository

    yield SimpleNamespace(engine=pg_engine_at_head, runs=AgentRunsPgRepository(pg_engine_at_head))
    db_pg.dispose()


def _open(env, run_id="run_1", *, session_id="chat_1", turn_id=None, status="running"):
    env.runs.open_run(
        id=run_id,
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind="chat",
        prompt="a secret prompt",
        status=status,
        session_id=session_id,
    )
    if turn_id is not None:
        with env.engine.begin() as conn:
            conn.execute(sa.text("UPDATE agent_runs SET turn_id = :t WHERE id = :i"), {"t": turn_id, "i": run_id})
    return run_id


def _detail(turn_id="t1", seq=1, final=False, **extra):
    return {"v": 1, "engine": "claude-code", "turn_id": turn_id, "seq": seq, "final": final, **extra}


def _write(env, run_id="run_1", *, turn_id="t1", seq=1, final=False, compactions=None, session_id="chat_1", bound=True):
    return env.runs.record_end_facts(
        session_id=session_id,
        turn_id=turn_id,
        run_id=run_id if bound else None,
        compactions=compactions,
        end_detail=_detail(turn_id, seq, final),
    )


def test_migration_adds_the_columns_and_the_read_returns_them(env):
    _open(env)
    row = env.runs.get("run_1")
    assert row["compactions"] is None
    assert row["end_detail"] is None
    assert _write(env, compactions=2) == "written"
    row = env.runs.get("run_1")
    assert row["compactions"] == 2
    assert row["end_detail"]["turn_id"] == "t1"


def test_a_final_zero_is_stored_as_zero_not_unknown(env):
    _open(env)
    assert _write(env, seq=1, final=True, compactions=0) == "written"
    assert env.runs.get("run_1")["compactions"] == 0


def test_copilot_runner_diagnostics_survive_the_turn_end_recorder(env):
    from app.chat.agent_run_chat import record_turn_end_frame

    _open(env, turn_id="t1")
    assert (
        record_turn_end_frame(
            "chat_1",
            "run_1",
            {
                "type": "run_end",
                "engine": "copilot",
                "turn_id": "t1",
                "seq": 1,
                "facts": {
                    "terminal_observed": True,
                    "copilot_diagnostics": {
                        "runner_origin_ns": 123456789,
                        "runner_pid": 42,
                        "sdk_start_ms": 17.25,
                        "mcp_agnes_tools_count": 12,
                        "context": "PRIVATE_CONTEXT",
                    },
                },
            },
        )
        == "written"
    )
    assert env.runs.end_detail_for_turn("chat_1", "t1")["copilot_diagnostics"] == {
        "runner_origin_ns": 123456789,
        "runner_pid": 42,
        "sdk_start_ms": 17.25,
        "mcp_agnes_tools_count": 12,
    }


def test_a_missing_progress_write_is_repaired_by_the_final_count(env):
    _open(env)
    assert _write(env, seq=1, compactions=1) == "written"
    assert _write(env, seq=3, final=True, compactions=3) == "written"
    row = env.runs.get("run_1")
    assert row["compactions"] == 3
    assert row["end_detail"]["final"] is True


def test_a_final_without_a_count_leaves_the_progress_count(env):
    _open(env)
    assert _write(env, seq=1, compactions=2) == "written"
    assert _write(env, seq=2, final=True, compactions=None) == "written"
    assert env.runs.get("run_1")["compactions"] == 2


def test_compactions_never_decrease(env):
    _open(env)
    assert _write(env, seq=2, compactions=3) == "written"
    assert _write(env, seq=1, compactions=1) == "stale"
    assert env.runs.get("run_1")["compactions"] == 3
    assert _write(env, seq=3, final=True, compactions=1) == "written"
    assert env.runs.get("run_1")["compactions"] == 3


def test_replays_and_a_second_final_are_rejected(env):
    _open(env)
    assert _write(env, seq=1, compactions=1) == "written"
    assert _write(env, seq=1, compactions=1) == "stale"
    assert _write(env, seq=2, final=True, compactions=1) == "written"
    assert _write(env, seq=3, final=True, compactions=9) == "already_final"
    assert env.runs.get("run_1")["compactions"] == 1


def test_a_frame_for_another_turn_is_rejected(env):
    _open(env)
    assert _write(env, turn_id="t1", seq=1, compactions=1) == "written"
    assert _write(env, turn_id="t2", seq=2, compactions=5) == "mismatch"
    assert env.runs.get("run_1")["compactions"] == 1


def test_a_bound_run_only_accepts_its_own_session(env):
    _open(env)
    assert _write(env, session_id="chat_other", compactions=1) == "unbound"
    assert env.runs.get("run_1")["end_detail"] is None


def test_without_a_binding_the_session_and_turn_pair_resolves_one_row(env):
    _open(env, "run_api", session_id="chat_api", turn_id="t_api")
    assert _write(env, turn_id="t_api", session_id="chat_api", bound=False, compactions=1) == "written"
    assert env.runs.get("run_api")["compactions"] == 1
    assert _write(env, turn_id="t_missing", session_id="chat_api", bound=False) == "unbound"


def test_two_rows_with_the_same_session_and_turn_are_ambiguous(env):
    _open(env, "run_a", session_id="chat_x", turn_id="t_x")
    _open(env, "run_b", session_id="chat_x", turn_id="t_x")
    assert _write(env, turn_id="t_x", session_id="chat_x", bound=False, compactions=1) == "ambiguous"
    assert env.runs.get("run_a")["end_detail"] is None
    assert env.runs.get("run_b")["end_detail"] is None


def test_a_closed_run_still_accepts_its_late_end_and_closing_keeps_the_facts(env):
    _open(env)
    assert _write(env, seq=1, compactions=1) == "written"
    env.runs.close_run("run_1", "succeeded", summary="done")
    row = env.runs.get("run_1")
    assert row["compactions"] == 1
    assert row["end_detail"]["turn_id"] == "t1"
    assert _write(env, seq=2, final=True, compactions=2) == "written"
    row = env.runs.get("run_1")
    assert row["status"] == "succeeded"
    assert row["compactions"] == 2


def test_scrubbing_clears_the_detail_and_keeps_the_count(env):
    _open(env)
    assert _write(env, seq=1, final=True, compactions=4) == "written"
    env.runs.close_run("run_1", "succeeded")
    assert env.runs.scrub_sessions(["chat_1"]) == 1
    row = env.runs.get("run_1")
    assert row["end_detail"] is None
    assert row["compactions"] == 4
    assert row["prompt"] == ""


def test_a_write_after_the_scrub_cannot_resurrect_the_detail(env):
    _open(env)
    assert env.runs.scrub_sessions(["chat_1"]) == 1
    assert _write(env, seq=1, compactions=2) == "purged"
    assert _write(env, seq=2, final=True, compactions=2) == "purged"
    row = env.runs.get("run_1")
    assert row["end_detail"] is None
    assert row["compactions"] is None


def test_a_write_after_the_scrub_of_a_user_cancelled_run_is_refused(env):
    _open(env)
    env.runs.fence_sessions(["chat_1"])
    assert env.runs.scrub_sessions(["chat_1"]) == 1
    assert _write(env, seq=1, final=True, compactions=1) == "purged"
    assert env.runs.get("run_1")["end_detail"] is None


def test_a_scrub_after_the_write_clears_it(env):
    _open(env)
    assert _write(env, seq=1, final=True, compactions=1) == "written"
    assert env.runs.scrub_sessions(["chat_1"]) == 1
    assert env.runs.get("run_1")["end_detail"] is None


def test_a_user_purge_scrubs_the_runs_they_triggered(env):
    env.runs.open_run(
        id="run_t",
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind="chat",
        prompt="p",
        triggered_by_user_id="u_gone",
        session_id="chat_t",
    )
    assert _write(env, "run_t", session_id="chat_t", seq=1, final=True, compactions=2) == "written"
    env.runs.purge_user("u_gone")
    row = env.runs.get("run_t")
    assert row["end_detail"] is None
    assert row["compactions"] == 2
    assert _write(env, "run_t", session_id="chat_t", seq=2, compactions=3) == "unbound"


def test_the_purge_and_a_concurrent_final_write_never_leave_detail_behind(env):
    _open(env)
    barrier = threading.Barrier(2)
    results: dict[str, object] = {}

    def _scrub():
        barrier.wait()
        results["scrub"] = env.runs.scrub_sessions(["chat_1"])

    def _record():
        barrier.wait()
        results["write"] = _write(env, seq=1, final=True, compactions=1)

    threads = [threading.Thread(target=_scrub), threading.Thread(target=_record)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert results["write"] in ("written", "purged")
    assert env.runs.get("run_1")["end_detail"] is None
