from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.product_events import backfill, unfinished_turns
from src.product_events.active import ACTIVE_WEEK_SQL, active_people_by_week
from src.product_events.backfill import BackfillRefused
from src.product_events.emit import person_id_for

pytestmark = pytest.mark.pg_only

NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
SINCE = NOW - timedelta(days=10)
SESSION_FILE = "ana/abc.jsonl"
HUMAN = "ana@example.com"
SYSTEM_ACCOUNT = "scheduler@system.local"

_EXPECTED_BY_EVENT = {
    "user.created": 1,
    "chat.message_sent": 2,
    "chat.answer_ended": 2,
    "chat.answer_rated": 1,
    "artifact.created": 1,
    "artifact.edited": 1,
    "agent.created": 2,
    "agent.run_ended": 1,
    "session.ended": 1,
    "tool.called": 2,
}


def _seed(engine) -> None:
    def ago(**delta):
        return NOW - timedelta(**delta)

    with engine.begin() as conn:

        def run(sql, **params):
            return conn.execute(sa.text(sql), params)

        for uid, email, kind in (("u1", HUMAN, "human"), ("sys", SYSTEM_ACCOUNT, "system")):
            run(
                "INSERT INTO users (id, email, name, kind, created_at) VALUES (:id, :email, :id, :kind, :at)",
                id=uid,
                email=email,
                kind=kind,
                at=ago(days=6),
            )
        for sid, email, surface, turn, base in (
            ("s1", HUMAN, "web", "t1", ago(days=4)),
            ("s2", SYSTEM_ACCOUNT, "api", "t2", ago(days=4, hours=-1)),
        ):
            run(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at) VALUES (:id, :email, :surface, :at)",
                id=sid,
                email=email,
                surface=surface,
                at=base,
            )
            run(
                "INSERT INTO chat_messages (id, session_id, role, content, turn_id, created_at) "
                "VALUES (:id, :sid, 'user', 'a question', :turn, :at)",
                id=f"{sid}-user",
                sid=sid,
                turn=turn,
                at=base,
            )
            run(
                "INSERT INTO chat_messages (id, session_id, role, content, turn_id, model, tokens_in, tokens_out, "
                "created_at) VALUES (:id, :sid, 'assistant', 'an answer', :turn, 'model-1', 10, 20, :at)",
                id=f"{sid}-assistant",
                sid=sid,
                turn=turn,
                at=base + timedelta(seconds=20),
            )
        run(
            "INSERT INTO chat_message_feedback (id, session_id, turn_id, message_id, user_id, verdict, created_at, "
            "updated_at) VALUES ('f1', 's1', 't1', 's1-assistant', 'u1', 'up', :at, :at)",
            at=ago(days=4) + timedelta(minutes=1),
        )
        run(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
            "VALUES ('a1', 'share-1', 'u1', 'Plan', :at, :at)",
            at=ago(days=3),
        )
        for number, at in ((1, ago(days=3)), (2, ago(days=2))):
            run(
                "INSERT INTO artifact_versions (artifact_id, number, state, author_user_id, title, source_type, "
                "html_key, reserved_at, finalized_at) "
                "VALUES ('a1', :number, 'finalized', 'u1', 'Plan', 'markdown', :key, :at, :at)",
                number=number,
                key=f"k{number}",
                at=at,
            )
        run(
            "INSERT INTO agents (id, owner_user_id, name, slug, created_at) "
            "VALUES ('ag1', 'u1', 'Helper', 'helper', :at)",
            at=ago(days=5),
        )
        run(
            "INSERT INTO agents (id, owner_user_id, name, slug, created_at) "
            "VALUES ('ag2', 'sys', 'Moved', 'moved-now', :at)",
            at=ago(days=5),
        )
        run(
            "INSERT INTO audit_log (id, timestamp, user_id, action, resource, params) "
            "VALUES ('ac2', :at, 'u1', 'agent.create', 'agent:ag2', CAST(:params AS jsonb))",
            at=ago(days=5),
            params=json.dumps({"slug": "moved", "created_via": "builder"}),
        )
        run(
            "INSERT INTO agents (id, owner_user_id, name, slug, status, created_at) "
            "VALUES ('ag3', 'u1', 'Preview', 'template-preview', 'scratch', :at)",
            at=ago(days=5),
        )
        run(
            "INSERT INTO agents (id, owner_user_id, name, slug, created_at) "
            "VALUES ('ag4', 'u1', 'Chief of staff', 'chief-of-staff', :at)",
            at=ago(days=5),
        )
        run("INSERT INTO personal_agents (user_id, agent_id) VALUES ('u1', 'ag4')")
        run(
            "INSERT INTO agents (id, owner_user_id, name, slug, is_default, created_at) "
            "VALUES ('ag0', 'u1', 'Default', 'default', TRUE, :at)",
            at=ago(days=5),
        )
        run(
            "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, triggered_by_user_id, prompt, status, "
            "started_at, finished_at, duration_ms, tokens_input, tokens_output, cost_usd) "
            "VALUES ('r1', 'ag1', 'u1', 'manual', 'u1', 'p', 'succeeded', :start, :end, 30000, 100, 50, 0.5)",
            start=ago(days=2),
            end=ago(days=2) + timedelta(seconds=30),
        )
        for file, session_id in ((SESSION_FILE, "abc"), ("exports/chat-s1.jsonl", "s1")):
            run(
                "INSERT INTO usage_session_summary (session_file, session_id, username, user_id, started_at, "
                "ended_at, active_seconds, user_messages, tool_calls, tool_errors, mcp_calls, primary_model, "
                "processor_version, input_tokens, output_tokens) VALUES (:file, :session_id, :username, 'u1', "
                ":start, :end, 120, 3, 5, 1, 2, 'model-1', 1, 1000, 200)",
                file=file,
                session_id=session_id,
                username=HUMAN,
                start=ago(days=1, hours=1),
                end=ago(days=1),
            )
        for audit_id, result, at in (
            ("al1", "success", ago(days=1)),
            ("al2", None, ago(days=1, hours=-1)),
            ("al3", "success", NOW),
        ):
            run(
                "INSERT INTO audit_log (id, timestamp, user_id, action, resource, params, result, duration_ms) "
                "VALUES (:id, :at, 'u1', 'mcp.tool_call', 'mcp_tool:catalog', CAST(:params AS jsonb), :result, 5)",
                id=audit_id,
                at=at,
                params=json.dumps({"tool": "catalog", "args_hash": audit_id}),
                result=result,
            )


@pytest.fixture
def seeded(state_backend, pg_engine, monkeypatch):
    if state_backend != "pg":
        pytest.skip("product events are Postgres-only")
    monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)
    _seed(pg_engine)
    from src.repositories import product_events_repo

    product_events_repo().set_state(live_since=NOW)
    return pg_engine


def _exported():
    from src.repositories import product_events_repo

    return list(product_events_repo().export_rows(since=SINCE, until=NOW + timedelta(days=1)))


def test_backfill_builds_the_rows_once(seeded):
    out = backfill.run(SINCE, now=NOW + timedelta(days=5))
    assert out["until"] == NOW.isoformat()
    assert out["by_event"] == _EXPECTED_BY_EVENT
    assert out["written"] == sum(_EXPECTED_BY_EVENT.values()) and out["skipped"] == 0

    rows = _exported()
    by_event = {}
    for row in rows:
        by_event.setdefault(row["event"], []).append(row)

    system_answer = [r for r in by_event["chat.answer_ended"] if r["actor_kind"] == "system"]
    assert len(system_answer) == 1 and system_answer[0]["person_id"] is None
    person_answer = [r for r in by_event["chat.answer_ended"] if r["actor_kind"] == "person"]
    assert [r["person_id"] for r in person_answer] == [person_id_for(HUMAN)]
    assert person_answer[0]["ok"] is True and person_answer[0]["duration_ms"] == 20000
    assert person_answer[0]["client_kind"] == "web" and person_answer[0]["attrs"]["tokens_out"] == 20

    (created,) = by_event["user.created"]
    assert created["object_id"] == person_id_for(HUMAN) and "u1" not in json.dumps(created, default=str)

    created_agents = {r["object_id"]: r for r in by_event["agent.created"]}
    assert set(created_agents) == {"ag1", "ag2"}
    assert created_agents["ag1"]["agent_slug"] == "helper" and created_agents["ag1"]["attrs"].get("origin") is None
    moved = created_agents["ag2"]
    assert moved["agent_slug"] == "moved" and moved["attrs"]["origin"] == "builder"
    assert moved["actor_kind"] == "person" and moved["person_id"] == person_id_for(HUMAN)

    (run_row,) = by_event["agent.run_ended"]
    assert run_row["agent_slug"] == "helper" and run_row["trigger"] == "manual" and run_row["duration_ms"] == 30000

    (session,) = by_event["session.ended"]
    assert session["object_id"] == "abc" and session["client_name"] == "claude_code" and session["attrs"]["turns"] == 3
    assert session["duration_ms"] == 120000 and session["client_kind"] == "cli"

    unknown = [r for r in by_event["tool.called"] if r["ok"] is None]
    assert len(unknown) == 1 and all(r["tool_name"] == "catalog" for r in by_event["tool.called"])
    assert all(r["occurred_at"] < NOW for r in rows)

    with seeded.connect() as conn:
        in_sql = {
            (r.instance, r.iso_week): r.active_people
            for r in conn.execute(sa.text(ACTIVE_WEEK_SQL.format(table="product_events")))
        }
    assert in_sql and in_sql == active_people_by_week(rows)

    again = backfill.run(SINCE, now=NOW)
    assert again["written"] == 0 and again["skipped"] == out["written"]


def test_session_ended_rerecord_updates_in_place(seeded):
    from src.repositories import product_events_repo

    backfill.run(SINCE, now=NOW)
    product_events_repo().mark_sent([r["event_id"] for r in _exported()])
    assert product_events_repo().backlog()["count"] == 0

    with seeded.begin() as conn:
        conn.execute(
            sa.text("UPDATE usage_session_summary SET user_messages = 7 WHERE session_file = :file"),
            {"file": SESSION_FILE},
        )
    again = backfill.run(SINCE, now=NOW)

    assert again["written"] == 1 and again["by_event"] == {"session.ended": 1}
    (session,) = [r for r in _exported() if r["event"] == "session.ended"]
    assert session["attrs"]["turns"] == 7
    assert product_events_repo().backlog()["count"] == 1


def test_backfill_refuses_past_live_since(seeded):
    with pytest.raises(BackfillRefused) as late:
        backfill.run(SINCE, until=NOW + timedelta(days=2), now=NOW)
    assert late.value.code == "until_after_live_since"
    assert _exported() == []

    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE product_events_state SET live_since = NULL"))
    with pytest.raises(BackfillRefused) as early:
        backfill.run(SINCE, now=NOW)
    assert early.value.code == "not_live_yet"


def _ask(engine, session_id, turn_id, at, *, answered_after=None, interrupted=False):
    from src.product_events.emit import record

    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO chat_sessions (id, user_email, surface, started_at) VALUES (:id, :email, 'web', :at)"),
            {"id": session_id, "email": HUMAN, "at": at},
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_messages (id, session_id, role, content, turn_id, created_at) "
                "VALUES (:id, :sid, 'user', 'a question', :turn, :at)"
            ),
            {"id": f"{session_id}-user", "sid": session_id, "turn": turn_id, "at": at},
        )
        if answered_after is not None:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_messages (id, session_id, role, content, turn_id, tool_calls, created_at) "
                    "VALUES (:id, :sid, 'assistant', 'an answer', :turn, CAST(:calls AS jsonb), :at)"
                ),
                {
                    "id": f"{session_id}-assistant",
                    "sid": session_id,
                    "turn": turn_id,
                    "calls": json.dumps([{"interrupted": True, "reason": "idle_ttl"}] if interrupted else []),
                    "at": at + answered_after,
                },
            )
    record(
        "chat.message_sent",
        actor=HUMAN,
        object_id=session_id,
        occurred_at=at,
        source_ref=("chat_message", f"{session_id}-user"),
        attrs={"turn_id": turn_id},
    )


def _answer_ended(turn_id):
    from src.repositories import product_events_repo

    rows = product_events_repo().export_rows(since=SINCE, until=datetime.now(UTC) + timedelta(days=1))
    return [r for r in rows if r["event"] == "chat.answer_ended" and r["attrs"].get("turn_id") == turn_id]


def test_unfinished_turns_are_recorded_once_and_a_late_answer_replaces_them(seeded, monkeypatch):
    from app import switches
    from app.chat.manager import ChatManager
    from src.product_events.emit import record

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: True if name == "product_events_unfinished_turns" else real(name, *a, **k),
    )
    minutes = lambda n: NOW - timedelta(minutes=n)
    _ask(seeded, "s3", "t3", minutes(40))
    _ask(seeded, "s4", "t4", minutes(10))
    _ask(seeded, "s5", "t5", minutes(45), answered_after=timedelta(seconds=30))
    _ask(seeded, "s6", "t6", minutes(50), answered_after=timedelta(seconds=30), interrupted=True)
    _ask(seeded, "s7", "t7", minutes(50), answered_after=timedelta(seconds=30))
    record(
        "chat.answer_ended",
        actor=HUMAN,
        object_id="s7",
        occurred_at=minutes(49),
        source_ref=("chat_turn", "t7"),
        attrs={"outcome": "completed", "turn_id": "t7"},
    )

    assert unfinished_turns.run(now=NOW) == {"written": 3}
    outcomes = {t: [r["attrs"]["outcome"] for r in _answer_ended(t)] for t in ("t3", "t4", "t5", "t6", "t7")}
    assert outcomes == {
        "t3": ["not_answered"],
        "t4": [],
        "t5": ["completed"],
        "t6": ["not_answered"],
        "t7": ["completed"],
    }
    (row,) = _answer_ended("t3")
    assert row["ok"] is False and row["error_type"] == "not_answered"
    assert unfinished_turns.run(now=NOW) == {"written": 0}

    manager = ChatManager.__new__(ChatManager)
    manager._push = SimpleNamespace(answer_completed=lambda *args: None)
    manager._record_answer_ended(
        SimpleNamespace(
            chat_id="s3",
            user_email=HUMAN,
            participant_emails=[],
            surface="web",
            turn_outcome="completed",
            turn_last_assistant=None,
            turn_sender_email=None,
            turn_opened_at=None,
            turn_first_token_ms=1234,
            turn_error_kind=None,
        ),
        "t3",
    )
    (replaced,) = _answer_ended("t3")
    assert replaced["ok"] is True and replaced["attrs"]["outcome"] == "completed"
    assert replaced["attrs"]["first_token_ms"] == 1234
