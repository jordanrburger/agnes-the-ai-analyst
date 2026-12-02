from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
KIND = "agent_run"


@pytest.fixture
def env(pg_engine_at_head):
    from src.repositories.agent_job_protocol_pg import AgentJobProtocolPgRepository
    from src.repositories.agent_runs_pg import AgentRunsPgRepository
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository
    from src.repositories.jobs_pg import JobsPgRepository

    class Env:
        engine = pg_engine_at_head
        repo = AgentJobProtocolPgRepository(pg_engine_at_head)
        jobs = JobsPgRepository(pg_engine_at_head)
        runs = AgentRunsPgRepository(pg_engine_at_head)
        chats = ChatSessionPgRepository(pg_engine_at_head)

    return Env


def _chat(env, chat_id="chat_1"):
    from app.chat.types import Surface

    env.chats.create_session(user_email="owner@example.com", surface=Surface.WEB, session_id=chat_id)
    return chat_id


def _run_spec(run_id="run_1"):
    return {
        "id": run_id,
        "agent_id": "ag_1",
        "owner_user_id": "u_owner",
        "trigger_kind": "schedule",
        "prompt": "Summarize the week.",
        "trigger_ref": "sch_1",
    }


def _binding(env, job_id):
    with env.engine.connect() as conn:
        row = (
            conn.execute(sa.text("SELECT * FROM agent_job_bindings WHERE job_id = :j"), {"j": job_id})
            .mappings()
            .first()
        )
    return dict(row) if row else None


def _outcome(env, chat_id, turn_id):
    with env.engine.connect() as conn:
        row = (
            conn.execute(
                sa.text("SELECT * FROM agent_turn_outcomes WHERE chat_id = :c AND turn_id = :t"),
                {"c": chat_id, "t": turn_id},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


def _count(env, table, where="TRUE", params=None):
    with env.engine.connect() as conn:
        return conn.execute(sa.text(f"SELECT COUNT(*) FROM {table} WHERE {where}"), params or {}).scalar_one()


def _created(env, *, run_id="run_1", key=None):
    return env.repo.create(KIND, {"agent_id": "ag_1"}, run=_run_spec(run_id), idempotency_key=key)


def _claimed(env, **kw):
    created = _created(env, **kw)
    claimed = env.jobs.claim_next(kinds=[KIND], worker_id="w1")
    assert claimed["id"] == created["id"]
    return claimed


def _dispatching(env, chat_id="chat_1", turn_id="turn_1", owner="gw1", **kw):
    _chat(env, chat_id)
    claimed = _claimed(env, **kw)
    generation = env.repo.begin_dispatch(claimed["id"], claimed["lease_token"], chat_id, turn_id, owner)
    assert generation == 1
    return claimed, generation


def _running(env, chat_id="chat_1", turn_id="turn_1", owner="gw1", **kw):
    claimed, generation = _dispatching(env, chat_id, turn_id, owner, **kw)
    token = env.repo.hand_off(claimed["id"], claimed["lease_token"], generation, owner, 120)
    assert token is not None
    return claimed["id"], generation, token


def _expire_binding(env, job_id):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_bindings SET owner_lease_expires_at = :t WHERE job_id = :j"),
            {"t": datetime.now(UTC) - timedelta(seconds=5), "j": job_id},
        )


def test_create_inserts_the_job_its_binding_and_its_run_together(env):
    created = _created(env)
    assert created["deduped"] is False
    assert created["kind"] == KIND
    assert created["status"] == "queued"
    assert created["run_id"] == "run_1"
    binding = _binding(env, created["id"])
    assert binding["state"] == "not_started"
    assert binding["generation"] == 0
    assert binding["run_id"] == "run_1"
    run = env.runs.get("run_1")
    assert run["job_id"] == created["id"]
    assert run["status"] == "queued"


def _background_parent(env, thread="topic"):
    from src.repositories.copilot_background_runs_pg import CopilotBackgroundRunsPgRepository

    root = _chat(env, "chat_background_root")
    with env.engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users(id,email) VALUES ('u_owner','owner@example.com')"))
        conn.execute(
            sa.text("INSERT INTO agents(id,owner_user_id,name,slug) VALUES ('ag_1','u_owner','Analyst','analyst')")
        )
        conn.execute(
            sa.text(
                "UPDATE chat_sessions SET agent_id='ag_1',agent_thread=:thread,relay_protocol_version=4,sandbox_id='sb1',runner_pid=11 WHERE id=:c"
            ),
            {"c": root, "thread": thread},
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_owner(chat_id,owner_gateway,generation,lease_expires_at) VALUES (:c,'gw1',1,now()+interval '5 minutes')"
            ),
            {"c": root},
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns(chat_id,turn_id,seq,generation,sandbox_id,user_email,exec_state) VALUES (:c,'parent_turn',1,1,'sb1','owner@example.com','delivered')"
            ),
            {"c": root},
        )
    repo = CopilotBackgroundRunsPgRepository(env.engine)
    authority = {
        "parent_session_id": root,
        "parent_turn_id": "parent_turn",
        "actor_user_id": "u_owner",
        "agent_id": "ag_1",
        "owner_gateway": "gw1",
        "owner_generation": 1,
        "sandbox_id": "sb1",
        "runner_pid": 11,
    }
    limits = {
        "budget_usd": 0.17,
        "root_budget_usd": None,
        "deadline_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        "model": "claude-opus-5-5",
        "reasoning_effort": "high",
    }
    return repo, authority, limits


def _background_admitted(env, thread="topic"):
    repo, authority, limits = _background_parent(env, thread)
    first = env.repo.create(
        KIND,
        {"agent_id": "ag_1"},
        run=_run_spec("run_background"),
        lock_key=repo.root_key(authority["parent_session_id"]),
        in_txn=lambda conn, job: repo.bind_on(conn, job, authority, "invoke1", "a" * 64, limits),
    )
    return repo, authority, first


@pytest.mark.parametrize("conflict", [False, True], ids=["replay", "changed-goal"])
@pytest.mark.parametrize("thread", [None, "main", "topic"], ids=["ordinary", "main", "topic"])
def test_background_admission_receipt_survives_terminal_job_and_refuses_changed_goal(
    env, conflict, thread, monkeypatch
):
    from src.repositories.agent_conversations_pg import AgentConversationPgRepository
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

    monkeypatch.setattr("src.repositories.agent_conversation_repo", lambda: AgentConversationPgRepository(env.engine))
    repo, authority, first = _background_admitted(env, thread)
    root = authority["parent_session_id"]
    update = repo.add_update(authority, "update_1", "Use only completed sales in US; exclude CZ.")
    assert (update["state"], update["phase"]) == ("requested", "queued")
    assert (
        repo.add_update(authority, "update_1", "Use only completed sales in US; exclude CZ.")["update_id"] == "update_1"
    )
    from app.chat.types import Surface

    child = env.chats.create_session(user_email="owner@example.com", surface=Surface.API, agent_id="ag_1")
    env.jobs.claim_next(kinds=[KIND], worker_id="worker1")
    repo.bind_session(first["id"], child.id)
    prompt = repo.dispatch_prompt(first["id"], child.id, "worker_turn", "Analyze regional sales.")
    assert prompt.endswith("Use only completed sales in US; exclude CZ.")
    assert repo.get_for_job(first["id"])["updates"][0]["state"] == "requested"
    repo.settle_initial_updates(first["id"], child.id, "worker_turn", "delivered")
    assert repo.get_for_job(first["id"])["updates"][0]["state"] == "delivered"
    repo.add_update(authority, "update_after_snapshot", "Exclude incomplete sales from the final answer.")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET status='done',payload_json=:p WHERE id=:j"),
            {
                "j": first["id"],
                "p": json.dumps(
                    {"result": {"answer": "US completed sales: 200 USD; CZ excluded. Owner: ops@sales.example."}}
                ),
            },
        )
        conn.execute(sa.text("UPDATE agent_runs SET status='succeeded' WHERE id='run_background'"))
        conn.execute(
            sa.text("UPDATE agent_job_bindings SET state='terminal',outcome='done' WHERE job_id=:j"), {"j": first["id"]}
        )
    repo.reconcile_updates(first["id"])
    settled = repo.get_for_job(first["id"])["updates"]
    assert [(u["state"], u.get("reason")) for u in settled] == [("delivered", None), ("rejected", "too_late")]
    if conflict:
        with pytest.raises(BackgroundRunRefused, match="background_invocation_conflict"):
            repo.receipt(root, "parent_turn", "invoke1", "b" * 64)
    else:
        receipt = repo.receipt(root, "parent_turn", "invoke1", "a" * 64)
        assert (receipt["job_id"], receipt["run_id"], receipt["limits"]["budget_usd"]) == (
            first["id"],
            "run_background",
            0.17,
        )
    from src.repositories.chat_outside_content_pg import ChatOutsideContentPgRepository

    outside = ChatOutsideContentPgRepository(env.engine)
    monkeypatch.setattr("src.repositories.chat_outside_content_repo", lambda: outside)
    monkeypatch.setattr("app.chat.outside_observer.outside_content_checks_on", lambda: True)
    posted = repo.append_bound_result(first["id"])
    replay = repo.append_bound_result(first["id"])
    assert (posted["created"], replay["created"], posted["message_id"] == replay["message_id"]) == (True, False, True)
    assert [(m["source_kind"], m["source_label"]) for m in outside.uncleared(root)] == [
        ("background_run", "run_background")
    ]
    from app.chat.outside_values import Value, value_hash

    email = value_hash(Value("email", "ops@sales.example"))
    hit = outside.value_hits(root, [email])[email]
    assert (hit["source_kind"], hit["source_label"]) == ("background_run", "run_background")
    with env.engine.connect() as conn:
        row = (
            conn.execute(
                sa.text("SELECT content,parts,tokens_in,tokens_out FROM chat_messages WHERE id=:m"),
                {"m": posted["message_id"]},
            )
            .mappings()
            .one()
        )
    assert row["content"] == "US completed sales: 200 USD; CZ excluded. Owner: ops@sales.example."
    assert row["parts"][0]["background_run_result"] == {"v": 1, "run_id": "run_background"}
    assert (row["tokens_in"], row["tokens_out"]) == (None, None)


def test_a_background_child_of_a_repository_session_keeps_the_repository_mark(env):
    from app.chat.types import Surface

    repo, authority, first = _background_admitted(env)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET private_since=now(),knowledge_repository_touched_at=now() WHERE id=:c"),
            {"c": authority["parent_session_id"]},
        )
    child = env.chats.create_session(user_email="owner@example.com", surface=Surface.API, agent_id="ag_1")
    env.jobs.claim_next(kinds=[KIND], worker_id="worker1")
    repo.bind_session(first["id"], child.id)
    bound = env.chats.get_session(child.id)
    assert bound.private_since is not None
    assert bound.knowledge_repository_touched_at is not None


def test_background_parent_stop_waits_for_original_child_and_does_not_touch_successor(env):
    from src.repositories.chat_turns_pg import ChatTurnsPgRepository

    repo, authority, job = _background_admitted(env)
    turns = ChatTurnsPgRepository(env.engine)
    root = authority["parent_session_id"]
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns(chat_id,turn_id,seq,generation,sandbox_id,user_email,exec_state) VALUES (:c,'successor',2,1,'sb1','owner@example.com','delivered')"
            ),
            {"c": root},
        )
    assert turns.request_stop(root, "parent_turn", "u_owner").state == "requested"
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_turns SET exec_state='ended',outcome='stopped',evidence='verified',stop_confirmed_at=now() WHERE chat_id=:c AND turn_id='parent_turn'"
            ),
            {"c": root},
        )
    assert turns.get_turn(root, "parent_turn")["stop_confirmed_at"] is None
    assert turns.stop_state(root, "parent_turn") == "requested"
    assert env.repo.request_run_cancel(job["id"], "run_background", "u_owner")["state"] == "stopped"
    assert turns.get_turn(root, "parent_turn")["stop_confirmed_at"] is not None
    assert turns.get_turn(root, "successor")["stop_requested_at"] is None
    assert repo.get_for_job(job["id"])["stop_requested_at"] is not None


def test_background_admission_rolls_back_job_when_parent_stopped_and_keeps_decoy(env):
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

    repo, authority, limits = _background_parent(env)
    root = authority["parent_session_id"]
    _created(env, run_id="run_decoy")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_requested_at=now() WHERE chat_id=:c AND turn_id='parent_turn'"),
            {"c": root},
        )
    with pytest.raises(BackgroundRunRefused, match="background_parent_inactive"):
        env.repo.create(
            KIND,
            {},
            run=_run_spec("run_refused"),
            lock_key=repo.root_key(root),
            in_txn=lambda conn, job: repo.bind_on(conn, job, authority, "invoke1", "a" * 64, limits),
        )
    assert (_count(env, "jobs"), _count(env, "agent_runs"), _count(env, "copilot_background_runs")) == (1, 1, 0)
    assert env.runs.get("run_decoy")["status"] == "queued"
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_turns SET stop_requested_at=NULL WHERE chat_id=:c AND turn_id='parent_turn'"),
            {"c": root},
        )
    accepted = env.repo.create(
        KIND,
        {},
        run=_run_spec("run_accepted"),
        lock_key=repo.root_key(root),
        in_txn=lambda conn, job: repo.bind_on(conn, job, authority, "invoke1", "a" * 64, limits),
    )
    assert repo.get_for_job(accepted["id"])["parent_turn_id"] == "parent_turn"
    assert (_count(env, "jobs"), _count(env, "agent_runs"), _count(env, "copilot_background_runs")) == (2, 2, 1)


def test_create_dedup_returns_the_existing_job_unchanged_without_a_second_binding_or_run(env):
    first = _created(env, run_id="run_1", key="k1")
    second = _created(env, run_id="run_2", key="k1")
    assert second["deduped"] is True
    assert second["id"] == first["id"]
    assert second["run_id"] == "run_1"
    assert _count(env, "agent_job_bindings") == 1
    assert env.runs.get("run_2") is None


def test_create_dedup_against_a_legacy_job_creates_no_binding(env):
    legacy = env.jobs.enqueue("agent_response", {"mode": "fresh"}, idempotency_key="shared")
    out = _created(env, key="shared")
    assert out["deduped"] is True
    assert out["id"] == legacy["id"]
    assert out["kind"] == "agent_response"
    assert _binding(env, legacy["id"]) is None
    assert env.runs.get("run_1") is None


def test_create_can_attach_an_existing_run(env):
    env.runs.open_run(id="run_x", agent_id="ag_1", owner_user_id="u", trigger_kind="api", prompt="p")
    created = env.repo.create(KIND, {}, run_id="run_x")
    assert created["run_id"] == "run_x"
    assert env.runs.get("run_x")["job_id"] == created["id"]
    assert _binding(env, created["id"])["run_id"] == "run_x"


def test_begin_dispatch_is_fenced_on_the_claim_and_the_not_started_state(env):
    _chat(env)
    claimed = _claimed(env)
    assert env.repo.begin_dispatch(claimed["id"], "not-the-token", "chat_1", "turn_1", "gw1") is None
    assert env.repo.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw1") == 1
    assert env.repo.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw1") is None
    binding = _binding(env, claimed["id"])
    assert (binding["state"], binding["chat_id"], binding["turn_id"], binding["owner_gateway"]) == (
        "dispatching",
        "chat_1",
        "turn_1",
        "gw1",
    )


def test_begin_dispatch_refuses_a_queued_job(env):
    _chat(env)
    created = _created(env)
    assert env.repo.begin_dispatch(created["id"], "any", "chat_1", "turn_1", "gw1") is None


def test_begin_dispatch_refuses_a_turn_already_bound(env):
    _dispatching(env)
    second = env.repo.create(KIND, {}, run=_run_spec("run_second"))
    claimed = env.jobs.claim_next(kinds=[KIND], worker_id="w2")
    assert claimed["id"] == second["id"]
    assert env.repo.begin_dispatch(claimed["id"], claimed["lease_token"], "chat_1", "turn_1", "gw1") is None
    assert _binding(env, second["id"])["state"] == "not_started"


def test_hand_off_moves_job_ownership_to_the_gateway(env):
    claimed, generation = _dispatching(env)
    assert env.repo.hand_off(claimed["id"], "stale", generation, "gw1", 120) is None
    assert env.repo.hand_off(claimed["id"], claimed["lease_token"], generation + 1, "gw1", 120) is None
    assert env.repo.hand_off(claimed["id"], claimed["lease_token"], generation, "gw2", 120) is None
    token = env.repo.hand_off(claimed["id"], claimed["lease_token"], generation, "gw1", 120)
    assert token and token != claimed["lease_token"]
    job = env.jobs.get(claimed["id"])
    assert job["status"] == "running"
    assert job["lease_token"] == token
    assert job["leased_by"] == "gateway:gw1"
    assert job["lease_expires_at"] is None
    binding = _binding(env, claimed["id"])
    assert binding["state"] == "running"
    assert binding["lease_token"] == token
    assert binding["owner_lease_expires_at"] > datetime.now(UTC)
    assert env.repo.hand_off(claimed["id"], claimed["lease_token"], generation, "gw1", 120) is None
    assert env.jobs.heartbeat(claimed["id"], "w1", claimed["lease_token"]) is False


def test_renew_is_fenced_on_generation_and_owner(env):
    job_id, generation, _ = _running(env)
    _expire_binding(env, job_id)
    assert env.repo.renew(job_id, generation + 1, "gw1", 300) is False
    assert env.repo.renew(job_id, generation, "gw2", 300) is False
    assert env.repo.renew(job_id, generation, "gw1", 300) is True
    assert _binding(env, job_id)["owner_lease_expires_at"] > datetime.now(UTC) + timedelta(seconds=200)


def test_rebind_chat_moves_every_open_binding_and_interrupts_their_turns(env):
    job_a, gen_a, _ = _running(env, turn_id="turn_a", run_id="run_a")
    second = env.repo.create(KIND, {}, run=_run_spec("run_second"))
    claimed = env.jobs.claim_next(kinds=[KIND], worker_id="w2")
    gen_b = env.repo.begin_dispatch(second["id"], claimed["lease_token"], "chat_1", "turn_b", "gw1")
    assert env.repo.hand_off(second["id"], claimed["lease_token"], gen_b, "gw1", 120)
    moved = env.repo.rebind_chat("chat_1", "gw2", 120)
    assert sorted(m["job_id"] for m in moved) == sorted([job_a, second["id"]])
    for m in moved:
        binding = _binding(env, m["job_id"])
        assert binding["owner_gateway"] == "gw2"
        assert binding["generation"] == m["generation"] == 2
        assert env.jobs.get(m["job_id"])["leased_by"] == "gateway:gw2"
        assert env.jobs.get(m["job_id"])["lease_token"] == binding["lease_token"] == m["lease_token"]
    assert _outcome(env, "chat_1", "turn_a")["kind"] == "interrupted"
    assert _outcome(env, "chat_1", "turn_b")["kind"] == "interrupted"
    assert env.repo.renew(job_a, gen_a, "gw1", 120) is False


def test_rebind_chat_refuses_while_a_dispatch_is_in_flight(env):
    _running(env, turn_id="turn_a")
    second = env.repo.create(KIND, {}, run=_run_spec("run_second"))
    claimed = env.jobs.claim_next(kinds=[KIND], worker_id="w2")
    env.repo.begin_dispatch(second["id"], claimed["lease_token"], "chat_1", "turn_b", "gw1")
    assert env.repo.rebind_chat("chat_1", "gw2", 120) is None
    assert _binding(env, second["id"])["owner_gateway"] == "gw1"
    assert _outcome(env, "chat_1", "turn_a") is None


def test_record_outcome_first_final_wins_and_duplicates_are_noops(env):
    job_id, generation, _ = _running(env)
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="first") is True
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="second") is False
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "error", error_kind="x") is False
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "interrupted") is False
    assert _outcome(env, "chat_1", "turn_1")["answer"] == "first"


def test_record_outcome_rejects_a_stale_generation_and_a_foreign_turn(env):
    job_id, generation, _ = _running(env)
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation - 1, "final", answer="a") is False
    assert env.repo.record_outcome("chat_1", "turn_other", job_id, generation, "final", answer="a") is False
    assert _outcome(env, "chat_1", "turn_1") is None


def test_an_interrupted_outcome_is_upgraded_by_the_same_generation_final(env):
    job_id, generation, _ = _running(env)
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "interrupted") is True
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="late") is True
    assert _outcome(env, "chat_1", "turn_1")["kind"] == "final"


def test_record_outcome_after_terminal_is_rejected(env):
    job_id, generation, _ = _running(env)
    assert env.repo.finalize(job_id, generation, "failed", error="x")
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="a") is False


def test_record_outcome_keeps_denial_metadata(env):
    job_id, generation, _ = _running(env)
    env.repo.record_outcome(
        "chat_1",
        "turn_1",
        job_id,
        generation,
        "final",
        answer="a",
        unattended_denials=2,
        unattended_denied_tool="Bash",
    )
    row = _outcome(env, "chat_1", "turn_1")
    assert (row["unattended_denials"], row["unattended_denied_tool"], row["generation"]) == (2, "Bash", generation)


def test_record_final_answer_persists_the_message_and_the_outcome_together(env):
    job_id, generation, _ = _running(env)
    message_id = env.repo.record_final_answer(
        "chat_1", "turn_1", job_id, generation, content="The answer.", tokens_in=10, tokens_out=5, model="m"
    )
    assert message_id
    with env.engine.connect() as conn:
        msg = conn.execute(sa.text("SELECT * FROM chat_messages WHERE id = :i"), {"i": message_id}).mappings().one()
        count = conn.execute(sa.text("SELECT message_count FROM chat_sessions WHERE id = 'chat_1'")).scalar_one()
    assert (msg["role"], msg["content"], msg["turn_id"], msg["tokens_in"]) == ("assistant", "The answer.", "turn_1", 10)
    assert count == 1
    assert _outcome(env, "chat_1", "turn_1")["answer"] == "The answer."
    assert env.repo.record_final_answer("chat_1", "turn_1", job_id, generation, content="Again.") is None
    assert _count(env, "chat_messages", "session_id = 'chat_1'") == 1


def test_record_final_answer_after_a_message_less_final_outcome_still_writes_the_message(env):
    job_id, generation, _ = _running(env)
    assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="A") is True
    assert env.repo.record_final_answer("chat_1", "turn_1", job_id, generation, content="A") is not None
    assert _count(env, "chat_messages", "session_id = 'chat_1' AND role = 'assistant'") == 1
    assert env.repo.record_final_answer("chat_1", "turn_1", job_id, generation, content="A") is None
    assert _count(env, "chat_messages", "session_id = 'chat_1' AND role = 'assistant'") == 1
    assert _outcome(env, "chat_1", "turn_1")["answer"] == "A"


def test_record_final_answer_with_a_stale_generation_writes_nothing(env):
    job_id, generation, _ = _running(env)
    assert env.repo.record_final_answer("chat_1", "turn_1", job_id, generation + 1, content="x") is None
    assert _count(env, "chat_messages", "session_id = 'chat_1'") == 0
    assert _outcome(env, "chat_1", "turn_1") is None


def test_final_answer_then_interruption_still_resolves_done(env):
    job_id, generation, _ = _running(env)
    env.repo.record_final_answer("chat_1", "turn_1", job_id, generation, content="Kept.")
    moved = env.repo.rebind_chat("chat_1", "gw2", 120)
    assert moved and moved[0]["generation"] == generation + 1
    assert _outcome(env, "chat_1", "turn_1")["kind"] == "final"
    decision = env.repo.resolve(job_id)
    assert decision["status"] == "done"
    assert decision["outcome"] == "done"
    job = env.jobs.get(job_id)
    assert job["status"] == "done"
    assert job["payload_json"]["result"]["answer"] == "Kept."


def test_finalize_done_commits_job_binding_run_and_deliveries_together(env):
    job_id, generation, _ = _running(env)
    won = env.repo.finalize(
        job_id,
        generation,
        "done",
        result={"answer": "ok", "session_id": "chat_1"},
        run_fields={"summary": "ok", "tokens_input": 3},
        deliveries=[
            {"destination_type": "webhook", "destination_id": "wh_1", "payload": {"event": "job.completed"}},
            {"destination_type": "webhook", "destination_id": "wh_1", "payload": {"event": "job.completed"}},
            {"destination_type": "watch_relay", "destination_id": "ch_1", "payload": {"job_id": job_id}},
        ],
    )
    assert won is True
    job = env.jobs.get(job_id)
    assert job["status"] == "done"
    assert job["finished_at"] is not None
    assert job["lease_expires_at"] is None
    assert job["lease_token"] is None
    assert job["payload_json"]["result"] == {"answer": "ok", "session_id": "chat_1"}
    assert job["payload_json"]["agent_id"] == "ag_1"
    binding = _binding(env, job_id)
    assert (binding["state"], binding["outcome"], binding["owner_lease_expires_at"]) == ("terminal", "done", None)
    run = env.runs.get("run_1")
    assert (run["status"], run["summary"], run["tokens_input"]) == ("succeeded", "ok", 3)
    with env.engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM agent_job_deliveries ORDER BY destination_type")).mappings().all()
    assert [(r["destination_type"], r["destination_id"], r["status"]) for r in rows] == [
        ("watch_relay", "ch_1", "pending"),
        ("webhook", "wh_1", "pending"),
    ]
    event_ids = {r["event_id"] for r in rows}
    assert len(event_ids) == 1
    payload = json.loads(rows[1]["payload_json"])
    assert payload["event_id"] in event_ids
    assert payload["event"] == "job.completed"
    assert payload["ts"]


def test_finalize_is_won_once_and_fenced_on_generation(env):
    job_id, generation, _ = _running(env)
    assert env.repo.finalize(job_id, generation + 1, "done", result={"answer": "x"}) is False
    assert env.jobs.get(job_id)["status"] == "running"
    assert env.repo.finalize(job_id, generation, "failed", error="boom") is True
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"}) is False
    job = env.jobs.get(job_id)
    assert (job["status"], job["error"]) == ("failed", "boom")
    run = env.runs.get("run_1")
    assert run["status"] == "failed"


def test_finalize_closes_the_bound_run_not_the_newest_run_of_the_job(env):
    job_id, generation, _ = _running(env)
    env.runs.open_run(
        id="run_newer",
        agent_id="ag_1",
        owner_user_id="u",
        trigger_kind="api",
        prompt="p",
        job_id=job_id,
        started_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"})
    assert env.runs.get("run_1")["status"] == "succeeded"
    assert env.runs.get("run_newer")["status"] == "queued"


def test_finalize_keeps_the_run_close_semantics(env):
    job_id, generation, _ = _running(env)
    env.runs.merge_outcome("run_1", {"external_outcome": {"kind": "pr_merged"}})
    from src.repositories.agent_schedules_pg import AgentSchedulesPgRepository
    from src.repositories.agents_pg import AgentsPgRepository

    AgentsPgRepository(env.engine).create(id="ag_1", owner_user_id="u_owner", name="a", slug="a", status="ready")
    AgentSchedulesPgRepository(env.engine).create(
        id="sch_1", agent_id="ag_1", name="s", schedule="daily 06:00", prompt="p"
    )
    env.runs.open_run(
        id="run_old",
        agent_id="ag_1",
        owner_user_id="u_owner",
        trigger_kind="schedule",
        trigger_ref="sch_1",
        prompt="p",
        started_at=datetime.now(UTC) - timedelta(days=1),
    )
    env.runs.close_run("run_old", "failed", error_code="x")
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"}, run_fields={"outcome": {"v": 1}})
    run = env.runs.get("run_1")
    assert run["outcome_json"] == {"v": 1, "external_outcome": {"kind": "pr_merged"}}
    assert run["duration_ms"] is not None
    assert env.runs.get("run_old")["acknowledged_at"] is not None


def test_finalize_drops_an_unstorable_outcome_but_still_closes_the_run(env):
    job_id, generation, _ = _running(env)
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"}, run_fields={"outcome": "bad\u0000"})
    assert env.runs.get("run_1")["status"] == "succeeded"
    assert env.jobs.get(job_id)["status"] == "done"


def test_finalize_is_atomic_when_a_delivery_row_is_refused(env):
    job_id, generation, _ = _running(env)
    with pytest.raises(sa.exc.IntegrityError):
        env.repo.finalize(
            job_id,
            generation,
            "done",
            result={"answer": "x"},
            deliveries=[{"destination_type": "carrier_pigeon", "destination_id": "x", "payload": {}}],
        )
    assert env.jobs.get(job_id)["status"] == "running"
    assert _binding(env, job_id)["state"] == "running"
    assert env.runs.get("run_1")["status"] == "queued"
    assert _count(env, "agent_job_deliveries") == 0


def test_finalize_refuses_a_job_terminated_outside_the_protocol(env):
    job_id, generation, _ = _running(env)
    assert env.jobs.cancel(job_id) is True
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"}) is False
    assert _binding(env, job_id)["state"] == "running"


@pytest.mark.parametrize(
    ("kind", "fields", "status", "outcome"),
    [
        ("final", {"answer": "A"}, "done", "done"),
        ("error", {"error_kind": "budget", "error_message": "cap reached"}, "failed", "failed"),
        ("interrupted", {"answer": "partial"}, "failed", "unknown"),
        ("interrupted", {"error_kind": "server_shutdown"}, "failed", "unknown"),
        ("interrupted", {"error_kind": "runner_gone"}, "failed", "unknown"),
        ("interrupted", {"error_kind": "dispatch_failed"}, "failed", "unknown"),
        (None, {}, "failed", "unknown"),
    ],
)
def test_resolve_maps_the_recorded_outcome(env, kind, fields, status, outcome):
    job_id, generation, _ = _running(env)
    if kind is not None:
        assert env.repo.record_outcome("chat_1", "turn_1", job_id, generation, kind, **fields)
    decision = env.repo.resolve(job_id)
    assert (decision["status"], decision["outcome"]) == (status, outcome)
    job = env.jobs.get(job_id)
    assert job["status"] == status
    binding = _binding(env, job_id)
    assert (binding["state"], binding["outcome"]) == ("terminal", outcome)
    if status == "done":
        assert job["payload_json"]["result"]["answer"] == "A"
        assert env.runs.get("run_1")["status"] == "succeeded"
    else:
        assert job["error"]
        assert env.runs.get("run_1")["status"] == "failed"
    if kind == "error":
        assert "cap reached" in job["error"]
    if outcome == "unknown":
        from src.repositories.agent_job_protocol_pg import SERVER_RESTART_ERROR, UNKNOWN_OUTCOME_ERROR

        restarted = fields.get("error_kind") not in ("runner_gone", "dispatch_failed")
        assert job["error"] == (SERVER_RESTART_ERROR if restarted else UNKNOWN_OUTCOME_ERROR)
        assert env.runs.get("run_1")["error_code"] == "outcome_unknown"


def test_resolve_require_expired_leaves_a_live_owner_alone(env):
    job_id, generation, _ = _running(env)
    assert env.repo.resolve(job_id, require_expired=True) is None
    assert env.jobs.get(job_id)["status"] == "running"
    _expire_binding(env, job_id)
    assert env.repo.resolve(job_id, generation=generation + 1, require_expired=True) is None
    decision = env.repo.resolve(job_id, generation=generation, require_expired=True)
    assert decision["outcome"] == "unknown"
    assert env.repo.resolve(job_id) is None


def test_resolve_a_job_never_dispatched_fails_without_unknown(env):
    claimed = _claimed(env)
    decision = env.repo.resolve(claimed["id"])
    assert (decision["status"], decision["outcome"]) == ("failed", "failed")
    assert env.jobs.get(claimed["id"])["status"] == "failed"


def test_resolve_passes_deliveries_for_the_decided_status(env):
    job_id, generation, _ = _running(env)
    env.repo.record_outcome("chat_1", "turn_1", job_id, generation, "final", answer="A")
    env.repo.resolve(
        job_id,
        deliveries_for=lambda status: [
            {"destination_type": "webhook", "destination_id": "wh_1", "payload": {"status": status}}
        ],
    )
    with env.engine.connect() as conn:
        payload = conn.execute(sa.text("SELECT payload_json FROM agent_job_deliveries")).scalar_one()
    assert json.loads(payload)["status"] == "done"


def test_sweeper_listings(env):
    expired_id, _, _ = _running(env, chat_id="chat_1", turn_id="t1", run_id="r1")
    _expire_binding(env, expired_id)
    stuck_id, stuck_gen, _ = _running(env, chat_id="chat_2", turn_id="t2", run_id="r2")
    env.repo.record_outcome("chat_2", "t2", stuck_id, stuck_gen, "final", answer="A")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_turn_outcomes SET recorded_at = :t WHERE turn_id = 't2'"),
            {"t": datetime.now(UTC) - timedelta(minutes=10)},
        )
    cancelled_id, _, _ = _running(env, chat_id="chat_3", turn_id="t3", run_id="r3")
    env.jobs.cancel(cancelled_id)

    assert [r["job_id"] for r in env.repo.list_expired(10)] == [expired_id]
    assert [r["job_id"] for r in env.repo.list_stuck_with_outcome(timedelta(minutes=5), 10)] == [stuck_id]
    assert env.repo.list_stuck_with_outcome(timedelta(minutes=30), 10) == []
    assert [r["job_id"] for r in env.repo.list_terminal_jobs_with_open_bindings(10)] == [cancelled_id]
    assert env.repo.reconcile_terminal(cancelled_id) is True
    assert _binding(env, cancelled_id)["outcome"] == "failed"
    assert env.repo.list_terminal_jobs_with_open_bindings(10) == []
    assert env.repo.reconcile_terminal(cancelled_id) is False


def test_list_expired_includes_an_exhausted_claim_that_never_dispatched(env):
    created = env.repo.create(KIND, {}, run=_run_spec(), max_attempts=1)
    env.jobs.claim_next(kinds=[KIND], worker_id="w1", lease_seconds=-5)
    assert [r["job_id"] for r in env.repo.list_expired(10)] == [created["id"]]
    decision = env.repo.resolve(created["id"], require_expired=True)
    assert decision["outcome"] == "failed"


def _seed_delivery(env, job_id="job_x", destination_id="wh_1"):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_job_deliveries (id, job_id, event_id, destination_type, destination_id, "
                "payload_json, next_attempt_at) VALUES (:id, :j, :e, 'webhook', :d, '{}', :n)"
            ),
            {
                "id": f"d_{destination_id}",
                "j": job_id,
                "e": f"evt_{job_id}",
                "d": destination_id,
                "n": datetime.now(UTC),
            },
        )


def test_delivery_lease_is_exclusive_and_recoverable(env):
    _seed_delivery(env)
    first = env.repo.lease_due_deliveries(10, 60)
    assert len(first) == 1 and first[0]["claim_token"] and first[0]["attempts"] == 1
    assert env.repo.lease_due_deliveries(10, 60) == []
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_job_deliveries SET lease_expires_at = :t"),
            {"t": datetime.now(UTC) - timedelta(seconds=1)},
        )
    second = env.repo.lease_due_deliveries(10, 60)
    assert len(second) == 1 and second[0]["claim_token"] != first[0]["claim_token"]
    assert second[0]["attempts"] == 2
    assert env.repo.mark_delivered(first[0]["id"], first[0]["claim_token"]) is False
    assert env.repo.mark_delivered(second[0]["id"], second[0]["claim_token"]) is True
    assert env.repo.mark_delivered(second[0]["id"], second[0]["claim_token"]) is False
    with env.engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM agent_job_deliveries")).mappings().one()
    assert row["status"] == "delivered" and row["delivered_at"] is not None and row["claim_token"] is None


@pytest.mark.parametrize("contention", ["privacy", "binding"])
def test_delivery_lease_continues_while_orphan_cleanup_is_contended(env, contention):
    from src.repositories.copilot_background_runs_pg import lock_privacy_on

    background, authority, orphan = _background_admitted(env)
    background.add_update(authority, "private_update", "Private background instructions")
    _seed_delivery(env)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("DELETE FROM chat_sessions WHERE id=:parent"),
            {"parent": authority["parent_session_id"]},
        )
    with env.engine.begin() as held:
        if contention == "privacy":
            lock_privacy_on(held)
        else:
            held.execute(
                sa.text("SELECT job_id FROM copilot_background_runs WHERE job_id=:job FOR UPDATE"),
                {"job": orphan["id"]},
            )
        leased = env.repo.lease_due_deliveries(10, 60)
        assert [(row["id"], row["attempts"]) for row in leased] == [("d_wh_1", 1)]
        assert leased[0]["claim_token"]
        retained = background.get_for_job(orphan["id"])
        assert retained["parent_session_id"] == authority["parent_session_id"]
        assert retained["updates"][0]["text"] == "Private background instructions"
    assert env.repo.lease_due_deliveries(10, 60) == []
    retained = background.get_for_job(orphan["id"])
    assert retained["parent_session_id"] == "deleted:" + orphan["id"]
    assert (retained["actor_user_id"], retained["agent_id"], retained["updates"], retained["limits"]) == (
        "",
        "",
        [],
        {},
    )
    with env.engine.connect() as conn:
        delivery = conn.execute(sa.text("SELECT * FROM agent_job_deliveries WHERE id='d_wh_1'")).mappings().one()
    assert (delivery["status"], delivery["attempts"], delivery["claim_token"]) == (
        "pending",
        1,
        leased[0]["claim_token"],
    )


def test_delivery_retry_and_dead_are_token_fenced(env):
    _seed_delivery(env)
    leased = env.repo.lease_due_deliveries(10, 60)[0]
    later = datetime.now(UTC) + timedelta(minutes=5)
    assert env.repo.mark_retry(leased["id"], "stale", later, "nope") is False
    assert env.repo.mark_retry(leased["id"], leased["claim_token"], later, "timeout") is True
    assert env.repo.lease_due_deliveries(10, 60) == []
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_job_deliveries SET next_attempt_at = :t"), {"t": datetime.now(UTC)})
    again = env.repo.lease_due_deliveries(10, 60)[0]
    assert env.repo.mark_dead(again["id"], leased["claim_token"], "x") is False
    assert env.repo.mark_dead(again["id"], again["claim_token"], "gone") is True
    with env.engine.connect() as conn:
        row = conn.execute(sa.text("SELECT * FROM agent_job_deliveries")).mappings().one()
    assert (row["status"], row["last_error"]) == ("dead", "gone")
    assert env.repo.lease_due_deliveries(10, 60) == []


def test_protocol_repo_is_postgres_only(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    from src.repositories import RequiresPostgresBackend, agent_job_protocol_repo

    with pytest.raises(RequiresPostgresBackend):
        agent_job_protocol_repo()


def test_concurrent_finalize_and_resolve_have_exactly_one_winner(env):
    import threading

    job_id, generation, _ = _running(env)
    _expire_binding(env, job_id)
    barrier = threading.Barrier(4)
    results: list[bool] = []

    def finalize():
        barrier.wait()
        results.append(env.repo.finalize(job_id, generation, "done", result={"answer": "x"}))

    def resolve():
        barrier.wait()
        results.append(env.repo.resolve(job_id, require_expired=True) is not None)

    threads = [threading.Thread(target=t) for t in (finalize, finalize, resolve, resolve)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, False, True]
    assert _binding(env, job_id)["state"] == "terminal"


def test_get_binding_for_turn_finds_the_binding_in_any_state(env):
    job_id, generation, _ = _running(env)
    found = env.repo.get_binding_for_turn("chat_1", "turn_1")
    assert (found["job_id"], found["generation"], found["owner_gateway"]) == (job_id, generation, "gw1")
    assert env.repo.get_binding_for_turn("chat_1", "turn_other") is None
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"})
    assert env.repo.get_binding_for_turn("chat_1", "turn_1")["state"] == "terminal"


def test_get_open_binding_for_chat_ignores_terminal_bindings(env):
    job_id, generation, _ = _running(env)
    assert env.repo.get_open_binding_for_chat("chat_1")["job_id"] == job_id
    assert env.repo.get_open_binding_for_chat("chat_other") is None
    assert env.repo.finalize(job_id, generation, "done", result={"answer": "x"})
    assert env.repo.get_open_binding_for_chat("chat_1") is None


@pytest.mark.parametrize(
    ("phase", "boundary"),
    [
        ("dispatching", "live"),
        ("running", "live"),
        ("dispatching", "cancelled"),
        ("running", "paused"),
        ("dispatching", "expired"),
        ("running", "expired"),
        ("running", "owner"),
        ("running", "generation"),
        ("running", "outcome"),
        ("running", "agent"),
        ("running", "run_identity"),
    ],
)
def test_routing_claim_requires_live_exact_job_authority(env, phase, boundary):
    claimed, generation = _dispatching(env)
    job_id = claimed["id"]
    if phase == "running":
        assert env.repo.hand_off(job_id, claimed["lease_token"], generation, "gw1", 120)
    if boundary == "paused":
        from src.repositories.agents_pg import AgentsPgRepository

        AgentsPgRepository(env.engine).create(id="ag_1", owner_user_id="u_owner", name="Agent", slug="agent")
    with env.engine.begin() as conn:
        params = {"job": job_id, "now": datetime.now(UTC) - timedelta(seconds=5)}
        if boundary == "cancelled":
            conn.execute(sa.text("UPDATE agent_runs SET cancel_requested_at = now() WHERE id = 'run_1'"))
        elif boundary == "paused":
            conn.execute(sa.text("INSERT INTO agent_pauses (agent_id, paused_at) VALUES ('ag_1', now())"))
        elif boundary == "expired":
            target = "jobs" if phase == "dispatching" else "agent_job_bindings"
            field = "lease_expires_at" if phase == "dispatching" else "owner_lease_expires_at"
            identity = "id" if phase == "dispatching" else "job_id"
            conn.execute(sa.text(f"UPDATE {target} SET {field} = :now WHERE {identity} = :job"), params)
        elif boundary == "outcome":
            conn.execute(
                sa.text(
                    "INSERT INTO agent_turn_outcomes (chat_id, turn_id, job_id, generation, kind, recorded_at) "
                    "VALUES ('chat_1', 'turn_1', :job, 1, 'interrupted', now())"
                ),
                params,
            )
        elif boundary == "run_identity":
            conn.execute(sa.text("UPDATE agent_runs SET turn_id = 'other-turn' WHERE id = 'run_1'"))
    claim = env.repo.hold_routing_turn(
        "chat_1",
        "turn_1",
        "other-agent" if boundary == "agent" else "ag_1",
        "other-owner" if boundary == "owner" else "gw1",
        expected_generation=2 if boundary == "generation" else generation,
    )
    if boundary != "live":
        assert claim is None
        return
    try:
        assert claim.snapshot == {
            "job_id": job_id,
            "run_id": "run_1",
            "chat_id": "chat_1",
            "turn_id": "turn_1",
            "generation": 1,
            "state": phase,
            "owner_gateway": "gw1",
            "agent_id": "ag_1",
        }
        with pytest.raises(sa.exc.OperationalError), env.engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = 250"))
            conn.execute(sa.text("UPDATE jobs SET attempts = attempts WHERE id = :job"), {"job": job_id})
    finally:
        claim.release()
    claim.release()
    with env.engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL lock_timeout = 250"))
        changed = conn.execute(sa.text("UPDATE jobs SET attempts = attempts WHERE id = :job"), {"job": job_id})
        assert changed.rowcount == 1
